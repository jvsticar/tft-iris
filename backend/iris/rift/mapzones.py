"""Where on Summoner's Rift a point is. Coordinates run 0..~14900 on both axes, blue base (team 100)
bottom-left, red base (team 200) top-right. The zones are approximate."""

from __future__ import annotations

import math

MAP_MAX = 14900
DRAGON_PIT = (9866, 4414)
BARON_PIT = (5007, 10471)   # also where Void Grubs and the Rift Herald spawn
BLUE, RED = 100, 200


def zone(x: float, y: float) -> str:
    """base_blue | base_red | top | mid | bot | river | jungle_blue | jungle_red."""
    if x < 3300 and y < 3300 and x + y < 5200:
        return "base_blue"
    if x > 11500 and y > 11500 and x + y > 24400:
        return "base_red"
    if x < 2200 or y > 12700:
        return "top"
    if y < 2200 or x > 12700:
        return "bot"
    if abs(x - y) < 1300:
        return "mid"
    if abs(x + y - MAP_MAX) < 1400:
        return "river"
    return "jungle_blue" if x + y < MAP_MAX else "jungle_red"


def side_of(x: float, y: float) -> int:
    """The team whose half of the map a point is in."""
    return BLUE if x + y < MAP_MAX else RED


def describe(z: str, team: int) -> str:
    """A zone from one team's point of view."""
    own = "blue" if team == BLUE else "red"
    if z.startswith("base_"):
        return "your base" if z.endswith(own) else "the enemy base"
    if z.startswith("jungle_"):
        return "your jungle" if z.endswith(own) else "the enemy jungle"
    return {"top": "top lane", "mid": "mid lane", "bot": "bot lane", "river": "the river"}[z]


def dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


LANE_OF_POSITION = {"TOP": "top", "MIDDLE": "mid", "BOTTOM": "bot", "UTILITY": "bot"}
TIMELINE_LANE = {"TOP_LANE": "top", "MID_LANE": "mid", "BOT_LANE": "bot"}
