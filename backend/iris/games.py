"""Your own match history: the games the post-game coach reviews.

Kept apart from the meta crawl (my_games.sqlite) so your games never skew the tier list.
Also holds what the recorder captured during a game (level and gold over time), if the
game client exposed it.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable

from meta_engine.config import Settings
from meta_engine.riot_client import RiotApiError, RiotAuthError, RiotClient
from meta_engine.storage import parse_patch

QUEUES = {1100: "Ranked", 1090: "Normal", 1130: "Hyper Roll", 1160: "Double Up", 1110: "Tutorial",
          1111: "Tutorial", 1210: "Choncc's Treasure", 6000: "Set revival"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
    match_id TEXT PRIMARY KEY,
    puuid TEXT,
    game_datetime INTEGER,
    queue_id INTEGER,
    patch TEXT,
    set_core_name TEXT,
    placement INTEGER,
    raw TEXT
);
CREATE TABLE IF NOT EXISTS recordings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at REAL,
    ended_at REAL,
    riot_id TEXT,
    match_id TEXT,
    snapshots TEXT
);
CREATE TABLE IF NOT EXISTS writeups (
    match_id TEXT PRIMARY KEY,
    created_at REAL,
    text TEXT
);
"""


class AccountError(RuntimeError):
    pass


def parse_riot_id(riot_id: str) -> tuple[str, str]:
    name, sep, tag = riot_id.strip().rpartition("#")
    if not sep or not name.strip() or not tag.strip():
        raise AccountError("Enter your Riot ID as Name#TAG (for example Hide on bush#KR1).")
    return name.strip(), tag.strip()


class GameHistory:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    # ------------------------------------------------------------ games

    def has(self, match_id: str) -> bool:
        with self._lock:
            return self.db.execute("SELECT 1 FROM games WHERE match_id=?", (match_id,)).fetchone() is not None

    def add(self, match: dict[str, Any], puuid: str) -> None:
        info = match["info"]
        me = next((p for p in info["participants"] if p["puuid"] == puuid), None)
        with self._lock:
            self.db.execute(
                "INSERT OR REPLACE INTO games VALUES (?,?,?,?,?,?,?,?)",
                (match["metadata"]["match_id"], puuid, info.get("game_datetime"), info.get("queue_id"),
                 parse_patch(info.get("game_version")), info.get("tft_set_core_name"),
                 me["placement"] if me else None, json.dumps(match)))
            self.db.commit()

    def list(self, puuid: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        sql = "SELECT match_id, game_datetime, queue_id, patch, set_core_name, placement FROM games"
        args: tuple = ()
        if puuid:
            sql += " WHERE puuid=?"
            args = (puuid,)
        sql += " ORDER BY game_datetime DESC LIMIT ?"
        with self._lock:
            rows = self.db.execute(sql, args + (limit,)).fetchall()
        return [{"match_id": r[0], "game_datetime": r[1], "queue_id": r[2], "queue": QUEUES.get(r[2], f"Queue {r[2]}"),
                 "patch": r[3], "set": r[4], "placement": r[5]} for r in rows]

    def get(self, match_id: str) -> tuple[dict[str, Any], str] | None:
        with self._lock:
            row = self.db.execute("SELECT raw, puuid FROM games WHERE match_id=?", (match_id,)).fetchone()
        return (json.loads(row[0]), row[1]) if row else None

    def save_writeup(self, match_id: str, text: str) -> None:
        with self._lock:
            self.db.execute("INSERT OR REPLACE INTO writeups VALUES (?, ?, ?)", (match_id, time.time(), text))
            self.db.commit()

    def writeup(self, match_id: str) -> str | None:
        with self._lock:
            row = self.db.execute("SELECT text FROM writeups WHERE match_id=?", (match_id,)).fetchone()
        return row[0] if row else None

    def latest_id(self, puuid: str | None = None) -> str | None:
        games = self.list(puuid, limit=1)
        return games[0]["match_id"] if games else None

    # ------------------------------------------------------- recordings

    def save_recording(self, started_at: float, ended_at: float, riot_id: str | None,
                       snapshots: list[dict[str, Any]], vision: dict[str, Any] | None = None) -> int:
        # Older rows hold just the snapshot list; newer ones an object with the screen readings too.
        body = {"snapshots": snapshots, "vision": vision} if vision else snapshots
        with self._lock:
            cur = self.db.execute("INSERT INTO recordings (started_at, ended_at, riot_id, match_id, snapshots) "
                                  "VALUES (?,?,?,NULL,?)", (started_at, ended_at, riot_id, json.dumps(body)))
            self.db.commit()
            return int(cur.lastrowid)

    def recording_for(self, match: dict[str, Any]) -> list[dict[str, Any]] | None:
        """The live-client snapshots recorded during this game, if any."""
        body = self._recording(match)
        return body.get("snapshots") if isinstance(body, dict) else body

    def vision_for(self, match: dict[str, Any]) -> dict[str, Any] | None:
        """What the screen reader saw during this game (gold per round, augment offers), if anything."""
        body = self._recording(match)
        return body.get("vision") if isinstance(body, dict) else None

    def _recording(self, match: dict[str, Any]) -> Any:
        """The recording whose time window matches this game, if any."""
        info = match["info"]
        start = (info.get("game_datetime") or 0) / 1000
        length = info.get("game_length") or 0
        with self._lock:
            rows = self.db.execute("SELECT id, started_at, ended_at, snapshots, match_id FROM recordings "
                                   "ORDER BY started_at DESC LIMIT 50").fetchall()
        mid = match["metadata"]["match_id"]
        for rid, s, e, snaps, linked in rows:
            if linked == mid:
                return json.loads(snaps)
            # Riot's game_datetime has meant both game start and game end over the years; accept
            # a recording that started or ended within 15 minutes of either.
            ends = [start, start + length] if start else []
            if linked is None and any(abs(t - x) < 900 for t in (s, e) for x in ends):
                with self._lock:
                    self.db.execute("UPDATE recordings SET match_id=? WHERE id=?", (mid, rid))
                    self.db.commit()
                return json.loads(snaps)
        return None


class GameSync:
    """Downloads the player's recent games from Riot's API."""

    def __init__(self, history: GameHistory, settings_fn: Callable[[], Settings],
                 riot_id_fn: Callable[[], str], account_cache: dict[str, str] | None = None,
                 client_factory: Callable[[Settings], RiotClient] = RiotClient):
        self.history = history
        self.settings_fn = settings_fn
        self.riot_id_fn = riot_id_fn
        self.client_factory = client_factory
        self._puuids: dict[str, str] = account_cache if account_cache is not None else {}
        self._lock = threading.Lock()
        self.status: dict[str, Any] = {"running": False, "error": None, "last_sync": None, "new": 0}

    def puuid(self, client: RiotClient | None = None) -> str:
        riot_id = self.riot_id_fn()
        if not riot_id:
            raise AccountError("Add your Riot ID (Name#TAG) in Settings so IRIS can find your games.")
        settings = self.settings_fn()
        key = f"{settings.platform}:{riot_id.lower()}"
        if key not in self._puuids:
            name, tag = parse_riot_id(riot_id)
            account = (client or self.client_factory(settings)).account_by_riot_id(name, tag)
            if not account or not account.get("puuid"):
                raise AccountError(f"Riot doesn't know the Riot ID '{riot_id}'. Check the spelling and the #tag.")
            self._puuids[key] = account["puuid"]
        return self._puuids[key]

    def known_puuid(self) -> str | None:
        riot_id = self.riot_id_fn()
        if not riot_id:
            return None
        return self._puuids.get(f"{self.settings_fn().platform}:{riot_id.lower()}")

    def sync(self, count: int = 20) -> dict[str, Any]:
        """Fetch any of the player's last `count` games we don't have yet."""
        if not self._lock.acquire(blocking=False):
            return {"started": False, **self.status}
        self.status.update(running=True, error=None)
        try:
            settings = self.settings_fn()
            if not settings.api_key:
                raise AccountError("Add your Riot API key in Settings to download your games.")
            client = self.client_factory(settings)
            puuid = self.puuid(client)
            new = 0
            for mid in client.match_ids(puuid, count=count):
                if self.history.has(mid):
                    continue
                match = client.match(mid)
                if match:
                    self.history.add(match, puuid)
                    new += 1
            self.status.update(last_sync=time.time(), new=new)
            return {"started": True, **self.status}
        except (AccountError, RiotAuthError, RiotApiError, OSError) as e:
            self.status["error"] = str(e)
            raise
        finally:
            self.status["running"] = False
            self._lock.release()

    def sync_quietly(self, count: int = 20) -> None:
        try:
            self.sync(count)
        except Exception as e:  # noqa: BLE001 - background job; error is kept in status
            self.status["error"] = str(e)
