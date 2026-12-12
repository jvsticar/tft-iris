"""Item explorer: "Jinx with Guinsoo's + Sparring Gloves, what's best?"

This answers a question you type in yourself, from aggregate match data, like tactics.tools.
It never reads your live game.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable

from ..storage import Board
from .stats import PlacementStats


def _satisfies(unit_items: list[str], held: list[str], static: dict[str, Any]) -> list[str] | None:
    """If the unit's items cover everything held, return its items minus the held completed ones.

    A held completed item must be present. A held component is covered by any completed item
    built from it (each unit item covers at most one held entry). Items that a held component
    *could* have become stay in the result: with Guinsoo's + Glove held, a Guinsoo's/Last
    Whisper/Infinity Edge Jinx counts for both Last Whisper and Infinity Edge, since the glove
    could have gone into either.
    """
    items = static["items"]

    def covers(item: str, want: str) -> bool:
        if item == want:
            return True
        return items.get(want, {}).get("kind") == "component" and want in items.get(item, {}).get("composition", [])

    def search(i: int, remaining: list[str]) -> list[str] | None:
        if i == len(held):
            return remaining
        for k, it in enumerate(remaining):
            if covers(it, held[i]):
                found = search(i + 1, remaining[:k] + remaining[k + 1:])
                if found is not None:
                    return found
        return None

    # Try completed items before components so "Guinsoo's" doesn't get used up by a component.
    held = sorted(held, key=lambda h: items.get(h, {}).get("kind") == "component")
    if search(0, list(unit_items)) is None:
        return None
    rest = list(unit_items)
    for h in held:
        if items.get(h, {}).get("kind") != "component" and h in rest:
            rest.remove(h)
    return rest


def item_options(boards: Iterable[Board], static: dict[str, Any], unit: str, held: list[str],
                 prior_weight: float = 30.0, min_games: int = 10, limit: int = 10) -> dict[str, Any]:
    items = static["items"]
    base = PlacementStats()
    matching = PlacementStats()
    per_item: dict[str, PlacementStats] = defaultdict(PlacementStats)
    per_build: dict[tuple, PlacementStats] = defaultdict(PlacementStats)
    held_components = [h for h in held if items.get(h, {}).get("kind") == "component"]
    per_completion: dict[tuple, PlacementStats] = defaultdict(PlacementStats)

    for b in boards:
        for u in b.units:
            if u["id"] != unit:
                continue
            base.add(b.placement)
            done = [i for i in u["items"] if items.get(i, {}).get("kind") != "component"]
            rest = _satisfies(done, held, static)
            if rest is None:
                continue
            matching.add(b.placement)
            for it in set(rest):
                per_item[it].add(b.placement)
                for comp in held_components:
                    if comp in items.get(it, {}).get("composition", []):
                        per_completion[(comp, it)].add(b.placement)
            if len(done) == 3:
                per_build[tuple(sorted(done))].add(b.placement)

    def entry(stats: PlacementStats) -> dict[str, Any]:
        s = stats.summary(prior_weight)
        s["vs_baseline"] = round(s["avg_placement"] - matching.avg, 3) if matching.n else None
        return s

    best_items = sorted(
        ({"item": it, "name": items[it]["name"], "kind": items[it]["kind"], **entry(s)}
         for it, s in per_item.items() if s.n >= min_games and it in items),
        key=lambda x: x["score"],
    )[:limit]
    best_builds = sorted(
        ({"items": list(bld), "names": [items[i]["name"] for i in bld if i in items], **entry(s)}
         for bld, s in per_build.items() if s.n >= min_games),
        key=lambda x: x["score"],
    )[:limit]
    # "What should my Glove become?" for each held component.
    completions = {
        comp: sorted(
            ({"item": it, "name": items[it]["name"], **entry(s)}
             for (c, it), s in per_completion.items() if c == comp and s.n >= min_games),
            key=lambda x: x["score"])[:limit]
        for comp in held_components
    }
    return {
        "unit": unit,
        "unit_name": static["champions"].get(unit, {}).get("name", unit),
        "held": held,
        "held_names": [items.get(h, {}).get("name", h) for h in held],
        "unit_games": base.n,
        "unit_avg_placement": round(base.avg, 3),
        "matching_games": matching.n,
        "matching_avg_placement": round(matching.avg, 3),
        "best_items": best_items,
        "best_builds": best_builds,
        "component_completions": completions,
    }


def unit_item_tables(boards: list[Board], static: dict[str, Any], prior_weight: float,
                     min_games: int = 10) -> dict[str, Any]:
    """Precomputed per-champion item stats with nothing held, for the app to show offline.

    One pass over all boards (item_options per champion would re-scan every board each time).
    """
    items = static["items"]
    base: dict[str, PlacementStats] = defaultdict(PlacementStats)
    per_item: dict[tuple, PlacementStats] = defaultdict(PlacementStats)
    per_build: dict[tuple, PlacementStats] = defaultdict(PlacementStats)
    for b in boards:
        for u in b.units:
            uid = u["id"]
            if uid not in static["champions"]:
                continue
            base[uid].add(b.placement)
            done = [i for i in u["items"] if i in items and items[i]["kind"] != "component"]
            for it in set(done):
                per_item[(uid, it)].add(b.placement)
            if len(done) == 3:
                per_build[(uid, tuple(sorted(done)))].add(b.placement)

    def entry(uid: str, s: PlacementStats) -> dict[str, Any]:
        out = s.summary(prior_weight)
        out["vs_baseline"] = round(out["avg_placement"] - base[uid].avg, 3)
        return out

    tables: dict[str, Any] = {}
    for uid, b in base.items():
        tables[uid] = {
            "unit_games": b.n,
            "unit_avg_placement": round(b.avg, 3),
            "best_items": sorted(
                ({"item": it, "name": items[it]["name"], "kind": items[it]["kind"], **entry(uid, s)}
                 for (u, it), s in per_item.items() if u == uid and s.n >= min_games),
                key=lambda x: x["score"])[:15],
            "best_builds": sorted(
                ({"items": list(bld), "names": [items[i]["name"] for i in bld], **entry(uid, s)}
                 for (u, bld), s in per_build.items() if u == uid and s.n >= min_games),
                key=lambda x: x["score"])[:15],
        }
    return tables
