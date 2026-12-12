"""Team planner maths: active traits for a set of units, and a level-by-level buy order.

Riot's match data only holds final boards, so the level plan is a heuristic: it keeps the comp's
most important units (carries, then core, then flex) and only adds a unit at a level where its
cost actually shows up in the shop often enough. It is labelled as a heuristic in the UI.
"""

from __future__ import annotations

from typing import Any

# Approximate shop odds (% per cost 1..5) by player level. Riot tweaks these every few sets;
# they only decide when a unit becomes realistic to buy, so small changes don't matter.
SHOP_ODDS: dict[int, tuple[int, int, int, int, int]] = {
    1: (100, 0, 0, 0, 0), 2: (100, 0, 0, 0, 0), 3: (75, 25, 0, 0, 0), 4: (55, 30, 15, 0, 0),
    5: (45, 33, 20, 2, 0), 6: (30, 40, 25, 5, 0), 7: (19, 30, 40, 10, 1), 8: (18, 25, 32, 22, 3),
    9: (15, 20, 25, 30, 10), 10: (5, 10, 20, 40, 25),
}
# A unit counts as buyable at a level once its cost reaches this shop chance.
BUYABLE_ODDS = {1: 1, 2: 1, 3: 15, 4: 10, 5: 10}

# Community Dragon's trait styles.
STYLE_NAMES = {1: "bronze", 2: "bronze", 3: "silver", 4: "unique", 5: "gold", 6: "prismatic"}

# Where each leveling style usually spends its gold.
STAGE_HINTS = {
    "reroll-1": {5: "Slow roll above 50 gold until the carry is 3-star."},
    "reroll-2": {6: "Slow roll above 50 gold until the carry is 3-star."},
    "reroll-3": {7: "Slow roll above 50 gold until the carry is 3-star."},
    "fast-8": {8: "Roll down at 4-1/4-2 for the 2-star 4-cost carry."},
    "fast-9": {8: "Stabilise here at 4-1, then push level 9 at 5-1.", 9: "Roll for 5-costs and capped units."},
    "standard": {8: "Level 8 at 4-1/4-2 and roll for upgrades."},
}
STAGE_TIMING = {4: "2-1", 5: "2-5", 6: "3-2", 7: "3-5", 8: "4-1", 9: "5-1", 10: "5-5+"}


def first_buyable_level(cost: int) -> int:
    threshold = BUYABLE_ODDS.get(cost, 10)
    for level in sorted(SHOP_ODDS):
        if SHOP_ODDS[level][min(max(cost, 1), 5) - 1] >= threshold:
            return level
    return 10


def _trait_key(static: dict[str, Any]) -> dict[str, str]:
    """Champion traits are display names in Community Dragon; map name and id to the trait id."""
    out = {}
    for api, t in static["traits"].items():
        out[api] = api
        out.setdefault(t["name"], api)
    return out


def active_traits(units: list[str], static: dict[str, Any],
                  emblems: list[str] | None = None) -> list[dict[str, Any]]:
    """Trait counts for a board (each champion counted once), plus any emblem traits.

    Each entry has the current count, the active breakpoint (or None) and the next one.
    """
    champs, traits = static["champions"], static["traits"]
    key = _trait_key(static)
    counts: dict[str, int] = {}
    for uid in dict.fromkeys(units):  # duplicates (two copies of a unit) count once
        for t in champs.get(uid, {}).get("traits", []):
            tid = key.get(t)
            if tid:
                counts[tid] = counts.get(tid, 0) + 1
    for e in emblems or []:
        tid = key.get(e)
        if tid:
            counts[tid] = counts.get(tid, 0) + 1

    out = []
    for tid, n in counts.items():
        bps = traits[tid]["breakpoints"]
        active = None
        for bp in bps:
            if n >= bp["min"]:
                active = bp
        nxt = next((bp["min"] for bp in bps if bp["min"] > n), None)
        out.append({
            "trait": tid, "name": traits[tid]["name"], "icon": traits[tid].get("icon"), "count": n,
            "active": active["min"] if active else None,
            "style": STYLE_NAMES.get(active["style"], "bronze") if active else "inactive",
            "next": nxt, "breakpoints": [bp["min"] for bp in bps],
        })
    rank = {"prismatic": 0, "gold": 1, "unique": 2, "silver": 3, "bronze": 4, "inactive": 5}
    out.sort(key=lambda t: (rank[t["style"]], -t["count"], t["name"]))
    return out


def level_plan(units: list[str], static: dict[str, Any], priority: list[str] | None = None,
               style: str = "standard", levels: tuple[int, ...] = (4, 5, 6, 7, 8, 9)) -> list[dict[str, Any]]:
    """Which of the comp's units to field at each level.

    units: the final board. priority: the same units, most important first (carries, core,
    flex); defaults to the board order. Units that are not buyable yet at a level are left
    for later and their slots are reported as open (play your strongest early units there).
    """
    champs = static["champions"]
    order = [u for u in dict.fromkeys(priority or []) if u in units] + \
            [u for u in dict.fromkeys(units) if u not in (priority or [])]
    order = [u for u in order if u in champs]
    hints = STAGE_HINTS.get(style, STAGE_HINTS["standard"])
    reroll_level = next(iter(hints)) if style.startswith("reroll") else None
    plan, previous = [], []
    for level in levels:
        buyable = [u for u in order if first_buyable_level(champs[u]["cost"]) <= level]
        board = buyable[:level]
        plan.append({
            "level": level,
            "stage": STAGE_TIMING.get(level),
            "units": board,
            "new": [u for u in board if u not in previous],
            "out": [u for u in previous if u not in board],  # benched or sold for a stronger unit
            "open_slots": max(0, level - len(board)),
            "traits": active_traits(board, static),
            "hint": hints.get(level),
            "roll_here": level == reroll_level,
        })
        previous = board
    return plan


def comp_priority(comp: dict[str, Any]) -> list[str]:
    """Most important units first, for a meta comp from meta.json."""
    seen: list[str] = []
    for group in ("carries", "item_holders", "core_units", "flex_units"):
        for u in comp.get(group, []):
            if u["unit"] not in seen:
                seen.append(u["unit"])
    return seen


def plan_for(units: list[str], static: dict[str, Any], priority: list[str] | None = None,
             style: str = "standard", emblems: list[str] | None = None) -> dict[str, Any]:
    return {
        "traits": active_traits(units, static, emblems),
        "levels": level_plan(units, static, priority, style),
        "style": style,
        "source": "heuristic: shop odds by level and how often each unit appears in the comp",
    }
