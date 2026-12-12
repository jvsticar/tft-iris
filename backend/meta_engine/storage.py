"""SQLite storage for crawled matches. One row per final board (8 per match)."""

from __future__ import annotations

import json
import re
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS players (
    puuid TEXT PRIMARY KEY,
    tier TEXT,
    league_points INTEGER,
    last_crawled REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS matches (
    match_id TEXT PRIMARY KEY,
    game_datetime INTEGER,
    patch TEXT,
    set_number INTEGER,
    set_core_name TEXT,
    queue_id INTEGER
);
CREATE TABLE IF NOT EXISTS boards (
    match_id TEXT,
    puuid TEXT,
    placement INTEGER,
    level INTEGER,
    last_round INTEGER,
    gold_left INTEGER,
    augments TEXT,
    traits TEXT,
    units TEXT,
    PRIMARY KEY (match_id, puuid)
);
CREATE TABLE IF NOT EXISTS skipped_matches (
    match_id TEXT PRIMARY KEY,
    reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_matches_patch ON matches(patch);
"""

_PATCH = re.compile(r"Version (\d+)\.(\d+)")
_ANY_PATCH = re.compile(r"(\d+)\.(\d+)")
UNKNOWN_PATCH = "unknown"


_RANKS = ["challenger", "grandmaster", "master"] + [f"{t} {d}" for t in ("diamond", "emerald", "platinum")
                                                   for d in ("I", "II", "III", "IV")]
# Highest rank first; anything unknown last.
RANK_SQL = "CASE tier " + " ".join(f"WHEN '{r}' THEN {i}" for i, r in enumerate(_RANKS)) + f" ELSE {len(_RANKS)} END"


def parse_patch(game_version: str | None) -> str:
    """'Linux Version 16.24.733.4524 (...)' -> '16.24'. Never None: unreadable versions are 'unknown'."""
    m = _PATCH.search(game_version or "") or _ANY_PATCH.search(game_version or "")
    return f"{int(m.group(1))}.{int(m.group(2))}" if m else UNKNOWN_PATCH


def patch_key(patch: str | None) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in (patch or "").split("."))
    except ValueError:
        return (-1,)  # unknown sorts oldest


@dataclass
class Board:
    match_id: str
    puuid: str
    placement: int
    level: int
    last_round: int
    gold_left: int
    augments: list[str]
    traits: list[dict[str, Any]]
    units: list[dict[str, Any]]  # {"id", "star", "items"}
    # Every trait on the board including inactive ones (stored since the Data Dragon fallback;
    # older rows only have active traits). Used to work out champion traits for new sets.
    all_traits: list[dict[str, Any]] = field(default_factory=list)


class Store:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.executescript(SCHEMA)
        self.db.execute("UPDATE matches SET patch=? WHERE patch IS NULL", (UNKNOWN_PATCH,))
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    # ---- players

    def upsert_player(self, puuid: str, tier: str, lp: int | None) -> None:
        self.db.execute(
            "INSERT INTO players(puuid, tier, league_points) VALUES (?,?,?) "
            "ON CONFLICT(puuid) DO UPDATE SET tier=excluded.tier, league_points=excluded.league_points",
            (puuid, tier, lp),
        )

    def players_to_crawl(self, refresh_hours: float, limit: int | None = None) -> list[str]:
        cutoff = time.time() - refresh_hours * 3600
        sql = f"SELECT puuid FROM players WHERE last_crawled < ? ORDER BY last_crawled ASC, {RANK_SQL}, league_points DESC"
        rows = self.db.execute(sql + (" LIMIT ?" if limit else ""), (cutoff, limit) if limit else (cutoff,))
        return [r[0] for r in rows]

    def mark_crawled(self, puuid: str) -> None:
        self.db.execute("UPDATE players SET last_crawled=? WHERE puuid=?", (time.time(), puuid))

    # ---- matches

    def known_match(self, match_id: str) -> bool:
        q = "SELECT 1 FROM matches WHERE match_id=? UNION SELECT 1 FROM skipped_matches WHERE match_id=?"
        return self.db.execute(q, (match_id, match_id)).fetchone() is not None

    def skip_match(self, match_id: str, reason: str) -> None:
        self.db.execute("INSERT OR IGNORE INTO skipped_matches VALUES (?,?)", (match_id, reason))

    def add_match(self, match: dict[str, Any]) -> None:
        info = match["info"]
        match_id = match["metadata"]["match_id"]
        self.db.execute(
            "INSERT OR REPLACE INTO matches VALUES (?,?,?,?,?,?)",
            (match_id, info.get("game_datetime"), parse_patch(info.get("game_version")),
             info.get("tft_set_number"), info.get("tft_set_core_name"), info.get("queue_id")),
        )
        for p in info["participants"]:
            units = [
                {"id": u["character_id"], "star": u.get("tier", 1), "items": u.get("itemNames", [])}
                for u in p.get("units", [])
            ]
            traits = [
                {"id": t["name"], "units": t.get("num_units", 0), "style": t.get("style", 0),
                 "tier": t.get("tier_current", 0), "tiers": t.get("tier_total", 0)}
                for t in p.get("traits", [])
            ]
            self.db.execute(
                "INSERT OR REPLACE INTO boards VALUES (?,?,?,?,?,?,?,?,?)",
                (match_id, p["puuid"], p["placement"], p.get("level"), p.get("last_round"),
                 p.get("gold_left"), json.dumps(p.get("augments", [])), json.dumps(traits), json.dumps(units)),
            )

    def commit(self) -> None:
        self.db.commit()

    # ---- reads

    def patch_counts(self, set_core_name: str | None = None) -> list[tuple[str, int]]:
        sql = "SELECT patch, COUNT(*) FROM matches"
        args: tuple = ()
        if set_core_name:
            sql += " WHERE set_core_name=?"
            args = (set_core_name,)
        sql += " GROUP BY patch ORDER BY patch"
        rows = self.db.execute(sql, args).fetchall()
        return sorted(rows, key=lambda r: patch_key(r[0]))

    def latest_set(self) -> str | None:
        row = self.db.execute(
            "SELECT set_core_name FROM matches ORDER BY game_datetime DESC LIMIT 1"
        ).fetchone()
        return row[0] if row else None

    def boards(self, patches: list[str] | None = None, set_core_name: str | None = None) -> Iterator[Board]:
        sql = ("SELECT b.match_id, b.puuid, b.placement, b.level, b.last_round, b.gold_left, "
               "b.augments, b.traits, b.units FROM boards b JOIN matches m USING(match_id) WHERE 1=1")
        args: list[Any] = []
        if patches:
            sql += f" AND m.patch IN ({','.join('?' * len(patches))})"
            args += patches
        if set_core_name:
            sql += " AND m.set_core_name=?"
            args.append(set_core_name)
        for r in self.db.execute(sql, args):
            traits = json.loads(r[7])
            yield Board(r[0], r[1], r[2], r[3] or 0, r[4] or 0, r[5] or 0,
                        json.loads(r[6]), [t for t in traits if t.get("tier", 0) > 0], json.loads(r[8]), traits)

    def counts(self) -> dict[str, int]:
        return {t: self.db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("players", "matches", "boards", "skipped_matches")}
