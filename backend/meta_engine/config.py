"""Settings for the meta engine, read from environment variables with sane defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# Riot routes TFT league/summoner calls to a *platform* host (na1, euw1, ...)
# and match calls to a *regional* host (americas, europe, asia, sea).
PLATFORM_TO_REGION = {
    "na1": "americas", "br1": "americas", "la1": "americas", "la2": "americas",
    "euw1": "europe", "eun1": "europe", "tr1": "europe", "ru": "europe", "me1": "europe",
    "kr": "asia", "jp1": "asia",
    "oc1": "sea", "ph2": "sea", "sg2": "sea", "th2": "sea", "tw2": "sea", "vn2": "sea",
}

RANKED_TFT_QUEUE_ID = 1100
APEX_TIERS = ("challenger", "grandmaster", "master")
LADDER_TIERS = ("diamond", "emerald", "platinum")  # below Master, highest first
MIN_RANKS = ("master",) + LADDER_TIERS
DIVISIONS = ("I", "II", "III", "IV")


def default_data_dir() -> Path:
    """Where crawled games and generated data live. Shared by the CLI and the IRIS app.

    Windows: %LOCALAPPDATA%\\IRIS\\data. Elsewhere: ~/.local/share/iris/data.
    Override with TFT_DATA_DIR.
    """
    if os.environ.get("TFT_DATA_DIR"):
        return Path(os.environ["TFT_DATA_DIR"])
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "IRIS" / "data"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "iris" / "data"


@dataclass
class Settings:
    api_key: str | None = field(default_factory=lambda: os.environ.get("RIOT_API_KEY"))
    platform: str = field(default_factory=lambda: os.environ.get("TFT_PLATFORM", "na1").lower())
    data_dir: Path = field(default_factory=lambda: default_data_dir())
    cdragon_channel: str = "latest"
    # Which set to build data for (e.g. "TFTSet18"). None: the newest standard set in the game
    # files, corrected to whatever ranked games are being played once matches are crawled.
    game_set: str | None = field(default_factory=lambda: os.environ.get("TFT_SET") or None)

    # Crawl scope
    tiers: tuple[str, ...] = APEX_TIERS
    matches_per_player: int = 30
    lookback_days: int = 14
    max_players: int | None = None
    # Re-check a player's match list at most this often.
    player_refresh_hours: float = 6.0

    # Riot development/personal key limits: 20 requests / 1 s and 100 / 2 min, per routing host.
    rate_limits: tuple[tuple[int, float], ...] = ((20, 1.0), (100, 120.0))

    # Analysis
    min_comp_games: int = 30
    # With few games (start of a set) a comp needs fewer games to show: games/150, at least this.
    min_comp_games_floor: int = 8
    # Lowest rank whose games are used: master, diamond, emerald or platinum. Higher ranks are
    # always fetched first; below Master each division (I-IV) adds up to pages_per_division x ~200 players.
    min_rank: str = field(default_factory=lambda: os.environ.get("TFT_MIN_RANK", "platinum").lower())
    pages_per_division: int = 2
    # Stop fetching after this many new games so an update finishes (~25 min on a personal key);
    # the next update carries on with the players not reached yet.
    max_new_matches: int = 1200
    prior_weight: float = 30.0  # games of "average" (4.5) placement mixed into every estimate

    @property
    def region(self) -> str:
        try:
            return PLATFORM_TO_REGION[self.platform]
        except KeyError:
            raise ValueError(
                f"Unknown platform '{self.platform}'. Use one of: {', '.join(PLATFORM_TO_REGION)}"
            ) from None

    @property
    def db_path(self) -> Path:
        return self.data_dir / "matches.sqlite"

    @property
    def static_path(self) -> Path:
        return self.data_dir / "static.json"

    @property
    def sets_path(self) -> Path:
        return self.data_dir / "sets.json"

    @property
    def meta_path(self) -> Path:
        return self.data_dir / "meta.json"
