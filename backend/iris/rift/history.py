"""Your League games (match + timeline), what IRIS recorded during them, and the written reviews."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from meta_engine.config import Settings
from meta_engine.riot_client import RiotAuthError, RiotClient

from .analysis import QUEUES, SUMMONERS_RIFT

SCHEMA = """
CREATE TABLE IF NOT EXISTS lol_games (
    match_id TEXT PRIMARY KEY,
    puuid TEXT,
    game_start INTEGER,
    queue_id INTEGER,
    map_id INTEGER,
    champion TEXT,
    win INTEGER,
    raw TEXT,
    timeline TEXT
);
CREATE TABLE IF NOT EXISTS lol_recordings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at REAL,
    ended_at REAL,
    riot_id TEXT,
    match_id TEXT,
    body TEXT
);
CREATE TABLE IF NOT EXISTS lol_writeups (
    match_id TEXT PRIMARY KEY,
    created_at REAL,
    text TEXT
);
"""


class RiftHistory:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    def has(self, match_id: str) -> bool:
        with self._lock:
            return self.db.execute("SELECT 1 FROM lol_games WHERE match_id=?", (match_id,)).fetchone() is not None

    def add(self, match: dict[str, Any], timeline: dict[str, Any] | None, puuid: str) -> None:
        info = match["info"]
        me = next((p for p in info["participants"] if p.get("puuid") == puuid), {})
        with self._lock:
            self.db.execute("INSERT OR REPLACE INTO lol_games VALUES (?,?,?,?,?,?,?,?,?)",
                            (match["metadata"]["matchId"], puuid,
                             info.get("gameStartTimestamp") or info.get("gameCreation"), info.get("queueId"),
                             info.get("mapId"), me.get("championName"), int(bool(me.get("win"))),
                             json.dumps(match), json.dumps(timeline) if timeline else None))
            self.db.commit()

    def add_skipped(self, match_id: str, puuid: str, map_id: int | None, queue_id: int | None) -> None:
        """A game that isn't reviewed (another map or mode), remembered so it isn't downloaded again."""
        with self._lock:
            self.db.execute("INSERT OR IGNORE INTO lol_games (match_id, puuid, map_id, queue_id) VALUES (?,?,?,?)",
                            (match_id, puuid, map_id, queue_id))
            self.db.commit()

    def list(self, puuid: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        sql = ("SELECT match_id, game_start, queue_id, champion, win FROM lol_games "
               f"WHERE map_id={SUMMONERS_RIFT} AND raw IS NOT NULL")
        args: tuple = ()
        if puuid:
            sql += " AND puuid=?"
            args = (puuid,)
        sql += " ORDER BY game_start DESC LIMIT ?"
        with self._lock:
            rows = self.db.execute(sql, args + (limit,)).fetchall()
        return [{"match_id": r[0], "game_datetime": r[1], "queue_id": r[2], "queue": QUEUES.get(r[2], f"Queue {r[2]}"),
                 "champion": r[3], "win": bool(r[4])} for r in rows]

    def get(self, match_id: str) -> tuple[dict[str, Any], dict[str, Any] | None, str] | None:
        with self._lock:
            row = self.db.execute("SELECT raw, timeline, puuid FROM lol_games WHERE match_id=? AND raw IS NOT NULL",
                                  (match_id,)).fetchone()
        return (json.loads(row[0]), json.loads(row[1]) if row[1] else None, row[2]) if row else None

    def latest_id(self, puuid: str | None = None) -> str | None:
        games = self.list(puuid, 1)
        return games[0]["match_id"] if games else None

    def save_writeup(self, match_id: str, text: str) -> None:
        with self._lock:
            self.db.execute("INSERT OR REPLACE INTO lol_writeups VALUES (?,?,?)", (match_id, time.time(), text))
            self.db.commit()

    def writeup(self, match_id: str) -> str | None:
        with self._lock:
            row = self.db.execute("SELECT text FROM lol_writeups WHERE match_id=?", (match_id,)).fetchone()
        return row[0] if row else None

    # --- recordings

    def save_recording(self, started_at: float, ended_at: float, riot_id: str | None, body: dict[str, Any]) -> int:
        with self._lock:
            cur = self.db.execute("INSERT INTO lol_recordings (started_at, ended_at, riot_id, match_id, body) "
                                  "VALUES (?,?,?,NULL,?)", (started_at, ended_at, riot_id, json.dumps(body)))
            self.db.commit()
            return int(cur.lastrowid)

    def recording_for(self, match: dict[str, Any]) -> dict[str, Any] | None:
        info = match["info"]
        start = (info.get("gameStartTimestamp") or info.get("gameCreation") or 0) / 1000
        end = (info.get("gameEndTimestamp") or 0) / 1000 or start + (info.get("gameDuration") or 0)
        mid = match["metadata"]["matchId"]
        with self._lock:
            rows = self.db.execute("SELECT id, started_at, ended_at, body, match_id FROM lol_recordings "
                                   "ORDER BY started_at DESC LIMIT 50").fetchall()
        for rid, s, e, body, linked in rows:
            if linked == mid:
                return json.loads(body)
            if linked is None and start and abs(s - start) < 600 and abs(e - end) < 900:
                with self._lock:
                    self.db.execute("UPDATE lol_recordings SET match_id=? WHERE id=?", (mid, rid))
                    self.db.commit()
                return json.loads(body)
        return None


class RiftSync:
    """Downloads the player's recent Summoner's Rift games (match + timeline)."""

    def __init__(self, history: RiftHistory, settings_fn: Callable[[], Settings],
                 puuid_fn: Callable[[RiotClient], str],
                 client_factory: Callable[[Settings], RiotClient] = RiotClient):
        self.history = history
        self.settings_fn = settings_fn
        self.puuid_fn = puuid_fn
        self.client_factory = client_factory
        self._lock = threading.Lock()
        self.status: dict[str, Any] = {"running": False, "error": None, "last_sync": None, "new": 0}

    def sync(self, count: int = 15) -> dict[str, Any]:
        if not self._lock.acquire(blocking=False):
            return {"started": False, **self.status}
        self.status.update(running=True, error=None)
        try:
            settings = self.settings_fn()
            if not settings.api_key:
                raise RiotAuthError("Add your Riot API key in Settings to download your games.")
            client = self.client_factory(settings)
            puuid = self.puuid_fn(client)
            new = 0
            for mid in client.lol_match_ids(puuid, count=count):
                if self.history.has(mid):
                    continue
                match = client.lol_match(mid)
                if not match:
                    continue
                info = match.get("info") or {}
                if info.get("mapId") != SUMMONERS_RIFT:
                    self.history.add_skipped(mid, puuid, info.get("mapId"), info.get("queueId"))
                    continue
                self.history.add(match, client.lol_timeline(mid), puuid)
                new += 1
            self.status.update(last_sync=time.time(), new=new)
            return {"started": True, **self.status}
        except Exception as e:
            self.status["error"] = str(e)
            raise
        finally:
            self.status["running"] = False
            self._lock.release()

    def sync_quietly(self, count: int = 15) -> None:
        try:
            self.sync(count)
        except Exception as e:  # noqa: BLE001 - background job; error kept in status
            self.status["error"] = str(e)
