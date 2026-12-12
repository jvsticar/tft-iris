"""User settings for the IRIS app: API keys and server, saved in the user's own app-data folder.

Windows: %LOCALAPPDATA%\\IRIS\\settings.json (only readable by your Windows account).
The keys never leave your PC except in requests to the service they belong to.
"""

from __future__ import annotations

import json
import re
import os
import threading
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from meta_engine.config import MIN_RANKS, PLATFORM_TO_REGION, Settings, default_data_dir

SERVERS = {
    "na1": "North America", "euw1": "Europe West", "eun1": "Europe Nordic & East", "kr": "Korea",
    "jp1": "Japan", "oc1": "Oceania", "br1": "Brazil", "la1": "Latin America North",
    "la2": "Latin America South", "tr1": "Turkey", "ru": "Russia", "me1": "Middle East",
    "sg2": "Singapore, Malaysia & Indonesia", "ph2": "Philippines", "th2": "Thailand",
    "tw2": "Taiwan, Hong Kong & Macao", "vn2": "Vietnam",
}
assert set(SERVERS) <= set(PLATFORM_TO_REGION)


@dataclass
class AppConfig:
    anthropic_api_key: str = ""
    riot_api_key: str = ""
    platform: str = "na1"
    auto_update: bool = True
    riot_id: str = ""            # Name#TAG, for the post-game coach
    auto_detect: bool = True     # switch In-game mode on/off by itself
    auto_overlay: bool = True    # show the overlay when a game starts
    voice: bool = False          # read IRIS's replies aloud
    voice_name: str = ""
    overlay_opacity: float = 0.92
    game_set: str = ""           # "" = automatic, else e.g. "TFTSet18"
    screen_reading: bool = True  # read gold, round and augment offers from the screen for reviews
    min_rank: str = "platinum"   # lowest rank whose games build the tier list


def _mask(key: str) -> str:
    return f"{key[:6]}…{key[-4:]}" if len(key) > 12 else ("set" if key else "")


class ConfigStore:
    def __init__(self, path: Path | None = None):
        self.path = path or default_data_dir().parent / "settings.json"
        self._lock = threading.Lock()
        self.config = self._load()

    def _load(self) -> AppConfig:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return AppConfig()
        known = {f.name for f in fields(AppConfig)}
        return AppConfig(**{k: v for k, v in raw.items() if k in known})

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(asdict(self.config), indent=1), encoding="utf-8")
            if os.name != "nt":
                tmp.chmod(0o600)
            tmp.replace(self.path)

    def update(self, changes: dict) -> list[str]:
        """Apply changes from the settings screen. Returns the names of fields that changed."""
        changed = []
        for key in ("anthropic_api_key", "riot_api_key"):
            if key in changes and isinstance(changes[key], str):
                value = changes[key].strip()
                if value != getattr(self.config, key):
                    setattr(self.config, key, value)
                    changed.append(key)
        if "platform" in changes:
            if changes["platform"] not in SERVERS:
                raise ValueError("Unknown server")
            if changes["platform"] != self.config.platform:
                self.config.platform = changes["platform"]
                changed.append("platform")
        for key in ("auto_update", "auto_detect", "auto_overlay", "voice", "screen_reading"):
            if key in changes and bool(changes[key]) != getattr(self.config, key):
                setattr(self.config, key, bool(changes[key]))
                changed.append(key)
        if "game_set" in changes and isinstance(changes["game_set"], str):
            value = changes["game_set"].strip()
            if value and not re.fullmatch(r"TFTSet\d+", value):
                raise ValueError("Unknown set")
            if value != self.config.game_set:
                self.config.game_set = value
                changed.append("game_set")
        if "min_rank" in changes and isinstance(changes["min_rank"], str):
            value = changes["min_rank"].strip().lower()
            if value not in MIN_RANKS:
                raise ValueError("Unknown rank")
            if value != self.config.min_rank:
                self.config.min_rank = value
                changed.append("min_rank")
        for key, limit in (("riot_id", 40), ("voice_name", 120)):
            if key in changes and isinstance(changes[key], str):
                value = changes[key].strip()[:limit]
                if key == "riot_id" and value and "#" not in value:
                    raise ValueError("Riot ID must look like Name#TAG")
                if value != getattr(self.config, key):
                    setattr(self.config, key, value)
                    changed.append(key)
        if "overlay_opacity" in changes:
            try:
                value = min(1.0, max(0.4, float(changes["overlay_opacity"])))
            except (TypeError, ValueError):
                raise ValueError("overlay_opacity must be a number") from None
            if value != self.config.overlay_opacity:
                self.config.overlay_opacity = value
                changed.append("overlay_opacity")
        if changed:
            self.save()
        return changed

    def public(self) -> dict:
        """What the settings screen may see: keys masked, never in full."""
        c = self.config
        return {
            "anthropic_api_key": _mask(c.anthropic_api_key),
            "anthropic_from_env": not c.anthropic_api_key and bool(os.environ.get("ANTHROPIC_API_KEY")),
            "riot_api_key": _mask(c.riot_api_key),
            "platform": c.platform,
            "auto_update": c.auto_update,
            "riot_id": c.riot_id, "auto_detect": c.auto_detect, "auto_overlay": c.auto_overlay,
            "voice": c.voice, "voice_name": c.voice_name,
            "overlay_opacity": c.overlay_opacity, "game_set": c.game_set,
            "min_rank": c.min_rank, "screen_reading": c.screen_reading,
            "servers": SERVERS,
        }

    def meta_settings(self, base: Settings | None = None) -> Settings:
        s = base or Settings()
        s.api_key = self.config.riot_api_key or s.api_key
        s.platform = self.config.platform
        s.game_set = self.config.game_set or s.game_set
        s.min_rank = self.config.min_rank if self.config.min_rank in MIN_RANKS else s.min_rank
        return s
