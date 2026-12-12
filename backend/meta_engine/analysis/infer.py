"""Works out which traits each champion has, and each trait's breakpoints, from ranked games.

Used for sets that only Data Dragon has published, which lists champions and traits but not
which champion has which trait. Every board in Riot's match data lists its units and its trait
counts (inactive traits included), so:
  - a trait that is on the board every time a champion is, is probably that champion's trait;
  - candidates that over-count a trait on some boards (a unit always played next to another
    one) are removed until the counts add up;
  - a trait's breakpoints are the smallest unit counts seen at each of its tiers.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Iterable

from ..storage import Board

PRESENCE = 0.95


def infer(boards: Iterable[Board], static: dict[str, Any], min_games: int = 15) -> dict[str, Any]:
    champs = static["champions"]
    obs: list[tuple[set[str], dict[str, int]]] = []
    unit_n: Counter = Counter()
    co: dict[str, Counter] = defaultdict(Counter)
    tiers: dict[str, list[tuple[int, int, int]]] = defaultdict(list)  # trait -> (units, tier, style)
    for b in boards:
        traits = b.all_traits or b.traits
        counts = {t["id"]: t["units"] for t in traits if t.get("units", 0) > 0}
        units = {u["id"] for u in b.units if u["id"] in champs}
        obs.append((units, counts))
        for u in units:
            unit_n[u] += 1
            co[u].update(counts.keys())
        for t in traits:
            tiers[t["id"]].append((t.get("units", 0), t.get("tier", 0), t.get("style", 0)))

    assign = {u: {t for t, c in co[u].items() if c / n >= PRESENCE} for u, n in unit_n.items() if n >= min_games}

    # Remove candidates that make a trait count higher than the board reports.
    for _ in range(200):
        blame: Counter = Counter()
        for units, counts in obs:
            predicted: Counter = Counter()
            for u in units:
                predicted.update(assign.get(u, ()))
            for t, p in predicted.items():
                if p > counts.get(t, 0):
                    for u in units:
                        if t in assign.get(u, ()):
                            blame[(u, t)] += 1
        if not blame:
            break
        (u, t), hits = max(blame.items(), key=lambda kv: kv[1] / unit_n[kv[0][0]])
        if hits / unit_n[u] < 0.01:
            break
        assign[u].discard(t)

    breakpoints = {}
    for t, rows in tiers.items():
        by_tier: dict[int, list[tuple[int, int]]] = defaultdict(list)
        for units, tier, style in rows:
            if tier > 0:
                by_tier[tier].append((units, style))
        if not by_tier:
            continue
        levels = sorted(by_tier)
        mins = [min(u for u, _ in by_tier[k]) for k in levels]
        styles = [Counter(s for _, s in by_tier[k]).most_common(1)[0][0] for k in levels]
        breakpoints[t] = [{"min": m, "max": (mins[i + 1] - 1 if i + 1 < len(mins) else 25000), "style": s}
                          for i, (m, s) in enumerate(zip(mins, styles))]

    return {"champion_traits": {u: sorted(ts) for u, ts in assign.items()}, "breakpoints": breakpoints,
            "games": len(obs) // 8, "champions_covered": len(assign), "champions_total": len(champs)}


def apply(static: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    """Write inferred traits into static data (champion traits as display names, like Community Dragon)."""
    traits = static["traits"]
    for t in {t for ts in result["champion_traits"].values() for t in ts} | set(result["breakpoints"]):
        traits.setdefault(t, {"name": t, "desc": None, "icon": None, "breakpoints": []})
    for t, bps in result["breakpoints"].items():
        traits[t]["breakpoints"] = bps
    for u, ts in result["champion_traits"].items():
        static["champions"][u]["traits"] = [traits[t]["name"] for t in ts]
    static["traits_inferred"] = True
    static["inferred_from_games"] = result["games"]
    return static
