"""League of Legends names and item data from Riot's Data Dragon, cached per patch on disk."""

from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path
from typing import Any

DDRAGON = "https://ddragon.leagueoflegends.com"
_lock = threading.Lock()


def patch_of(game_version: str | None) -> str | None:
    """'16.24.712.4321' -> '16.24'."""
    parts = (game_version or "").split(".")
    return ".".join(parts[:2]) if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit() else None


def pick_version(game_version: str | None, versions: list[str]) -> str | None:
    """The Data Dragon version for a game's patch, or the newest one."""
    p = patch_of(game_version)
    if p:
        for v in versions:
            if v == p or v.startswith(p + "."):
                return v
    return versions[0] if versions else None


def _get_json(url: str, timeout: float = 20) -> Any:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read())


def compact(items: dict[str, Any], champions: dict[str, Any], version: str) -> dict[str, Any]:
    out_items = {}
    for iid, it in items.items():
        gold = (it.get("gold") or {}).get("total", 0)
        tags = it.get("tags") or []
        boots = "Boots" in tags and "1001" in (it.get("from") or [])
        legendary = gold >= 2200 and not it.get("into") and bool(it.get("from"))
        out_items[iid] = {"name": it.get("name", iid), "gold": gold, "completed": legendary or boots,
                          "boots": boots, "control_ward": iid == "2055"}
    champs = {c["id"]: c["name"] for c in champions.values()}
    return {"version": version, "items": out_items, "champions": champs}


class RiftStatic:
    """Item and champion names for League games. Downloads once per patch, then reads the cache."""

    def __init__(self, cache_dir: Path, fetch=_get_json):
        self.cache_dir = cache_dir
        self.fetch = fetch
        self._mem: dict[str, dict[str, Any]] = {}
        self._versions: list[str] | None = None

    def versions(self) -> list[str]:
        if self._versions is None:
            try:
                self._versions = self.fetch(f"{DDRAGON}/api/versions.json")
            except (OSError, ValueError):
                self._versions = []
        return self._versions

    def for_game(self, game_version: str | None) -> dict[str, Any]:
        """Static data for a game's patch; an empty table (names fall back to ids) when offline."""
        p = patch_of(game_version) or "latest"
        if p in self._mem:
            return self._mem[p]
        with _lock:
            path = self.cache_dir / f"lol_{p}.json"
            if path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
            else:
                version = pick_version(game_version, self.versions())
                data = {"version": version, "items": {}, "champions": {}}
                if version:
                    try:
                        base = f"{DDRAGON}/cdn/{version}/data/en_US"
                        data = compact(self.fetch(f"{base}/item.json")["data"],
                                       self.fetch(f"{base}/champion.json")["data"], version)
                        self.cache_dir.mkdir(parents=True, exist_ok=True)
                        path.write_text(json.dumps(data), encoding="utf-8")
                    except (OSError, ValueError, KeyError):
                        pass
            self._mem[p] = data
            return data
