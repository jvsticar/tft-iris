"""Stats explorer: per-unit, item, augment and trait tables (in the style of stat sites), plus the
baselines the post-game review compares a game against.

Everything comes from final boards: average placement, top-4 and win rates, how often something is
played. Augment pick order on a board is the order they were taken, so the first augment is the 2-1
pick, the second 3-2 and the third 4-2.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from ..storage import Board
from .stats import PlacementStats, cosine

AUGMENT_STAGES = ("2-1", "3-2", "4-2")
MIN_ROW_GAMES = 3        # rows with fewer games are left out of the tables
MIN_LINK_GAMES = 5       # e.g. an augment's best lines, an item's best holders


def stage_of_round(last_round: int | None) -> str | None:
    """Riot's round counter -> stage-round (stage 1 has 4 rounds, later stages 7). Approximate."""
    if not last_round:
        return None
    if last_round <= 4:
        return f"1-{last_round}"
    return f"{(last_round - 5) // 7 + 2}-{(last_round - 5) % 7 + 1}"


def _row(s: PlacementStats, prior: float, total: int | None = None) -> dict[str, Any]:
    return s.summary(prior, total)


def comp_vector(comp: dict[str, Any]) -> dict[str, float]:
    vec: dict[str, float] = {}
    for g in ("core_units", "flex_units", "carries", "item_holders"):
        for u in comp.get(g, []):
            vec[u["unit"]] = max(vec.get(u["unit"], 0), u.get("frequency", 0.5))
    for u in comp.get("final_board", []):
        vec.setdefault(u, 0.5)
    return vec


def closest_comp(unit_ids: list[str], comps: list[dict[str, Any]],
                 vectors: list[dict[str, float]] | None = None) -> tuple[dict[str, Any] | None, float]:
    mine = {u: 1.0 for u in unit_ids}
    vectors = vectors or [comp_vector(c) for c in comps]
    best, score = None, 0.0
    for c, v in zip(comps, vectors):
        s = cosine(mine, v)
        if s > score:
            best, score = c, s
    return best, score


def build_explorer(boards: list[Board], static: dict[str, Any], comps: list[dict[str, Any]],
                   prior: float, comp_match: float = 0.5) -> dict[str, Any]:
    champs, items, traits = static["champions"], static["items"], static["traits"]
    n_boards = len(boards)

    unit = defaultdict(PlacementStats)
    unit_star: dict[tuple, PlacementStats] = defaultdict(PlacementStats)
    unit_boards = defaultdict(int)
    item = defaultdict(PlacementStats)
    item_boards = defaultdict(int)
    item_holder: dict[tuple, PlacementStats] = defaultdict(PlacementStats)
    aug = defaultdict(PlacementStats)
    aug_stage: dict[tuple, PlacementStats] = defaultdict(PlacementStats)
    aug_comp: dict[tuple, PlacementStats] = defaultdict(PlacementStats)
    trait = defaultdict(PlacementStats)
    trait_units: dict[tuple, int] = {}
    level = defaultdict(PlacementStats)
    out_stage_level: dict[str, list[int]] = defaultdict(list)
    top4_levels: list[int] = []
    gold_left_out: list[int] = []
    comp_of_board: dict[str, PlacementStats] = defaultdict(PlacementStats)

    vectors = [comp_vector(c) for c in comps]
    for b in boards:
        p = b.placement
        ids = [u["id"] for u in b.units if u["id"] in champs]
        seen_units, seen_items = set(), set()
        for u in b.units:
            uid = u["id"]
            if uid not in champs:
                continue
            if uid not in seen_units:
                unit[uid].add(p)
                seen_units.add(uid)
            unit_star[(uid, u.get("star", 1))].add(p)
            for it in u.get("items", []):
                if it in items and items[it]["kind"] != "component":
                    item[it].add(p)
                    item_holder[(it, uid)].add(p)
                    seen_items.add(it)
        for uid in seen_units:
            unit_boards[uid] += 1
        for it in seen_items:
            item_boards[it] += 1

        comp, sim = closest_comp(ids, comps, vectors) if comps else (None, 0.0)
        cid = comp["id"] if comp and sim >= comp_match else None
        if cid:
            comp_of_board[cid].add(p)
        for i, a in enumerate(b.augments):
            aug[a].add(p)
            if i < len(AUGMENT_STAGES):
                aug_stage[(a, AUGMENT_STAGES[i])].add(p)
            if cid:
                aug_comp[(a, cid)].add(p)
        for t in b.traits:
            key = (t["id"], t.get("tier", 0))
            trait[key].add(p)
            trait_units[key] = min(trait_units.get(key, 99), t.get("units", 0))

        level[b.level].add(p)
        st = stage_of_round(b.last_round)
        if p >= 2 and st:
            out_stage_level[st.split("-")[0]].append(b.level)
        if p <= 4:
            top4_levels.append(b.level)
        if p >= 5:
            gold_left_out.append(b.gold_left)

    comp_names = {c["id"]: c["name"] for c in comps}

    units_out = {}
    for uid, s in unit.items():
        if s.n < MIN_ROW_GAMES:
            continue
        c = champs[uid]
        units_out[uid] = {"unit": uid, "name": c["name"], "cost": c["cost"], "icon": c.get("icon"),
                          **_row(s, prior, n_boards),
                          "stars": {str(k[1]): {"games": v.n, "avg_placement": round(v.avg, 3)}
                                    for k, v in unit_star.items() if k[0] == uid and v.n >= MIN_ROW_GAMES}}

    items_out = {}
    for it, s in item.items():
        if s.n < MIN_ROW_GAMES:
            continue
        holders = sorted(({"unit": u, "name": champs[u]["name"], **_row(v, prior)}
                          for (i2, u), v in item_holder.items() if i2 == it and v.n >= MIN_LINK_GAMES),
                         key=lambda x: x["score"])[:8]
        items_out[it] = {"item": it, "name": items[it]["name"], "kind": items[it]["kind"],
                         "icon": items[it].get("icon"), **_row(s, prior),
                         "play_rate": round(item_boards[it] / n_boards, 4) if n_boards else 0.0,
                         "best_holders": holders}

    augs_out = {}
    for a, s in aug.items():
        if s.n < MIN_ROW_GAMES:
            continue
        meta = static.get("augments", {}).get(a, {})
        augs_out[a] = {
            "augment": a, "name": meta.get("name", a), "icon": meta.get("icon"), **_row(s, prior, n_boards),
            "stages": {st: {"games": v.n, "avg_placement": round(v.avg, 3)}
                       for (a2, st), v in aug_stage.items() if a2 == a and v.n >= MIN_ROW_GAMES},
            "best_lines": sorted(({"comp": c, "name": comp_names.get(c, c), **_row(v, prior)}
                                  for (a2, c), v in aug_comp.items() if a2 == a and v.n >= MIN_LINK_GAMES),
                                 key=lambda x: x["score"])[:6],
        }

    traits_out = []
    for (tid, tier), s in trait.items():
        if s.n < MIN_ROW_GAMES or tid not in traits:
            continue
        traits_out.append({"trait": tid, "name": traits[tid]["name"], "icon": traits[tid].get("icon"),
                           "tier": tier, "units": trait_units[(tid, tier)], **_row(s, prior, n_boards)})
    traits_out.sort(key=lambda x: (x["name"], x["units"]))

    def mean(xs: list[int]) -> float | None:
        return round(sum(xs) / len(xs), 2) if xs else None

    return {
        "units": units_out,
        "items": items_out,
        "augments": augs_out,
        "traits": traits_out,
        "lines": {cid: {"name": comp_names[cid], **_row(s, prior, n_boards)} for cid, s in comp_of_board.items()},
        "economy": {
            "by_final_level": {str(k): {"games": v.n, "avg_placement": round(v.avg, 3)}
                               for k, v in sorted(level.items()) if v.n >= MIN_ROW_GAMES},
            "level_when_out_by_stage": {k: {"games": len(v), "avg_level": mean(v)}
                                        for k, v in sorted(out_stage_level.items()) if len(v) >= MIN_ROW_GAMES},
            "top4_avg_level": mean(top4_levels),
            "eliminated_avg_gold_left": mean(gold_left_out),
        },
        "augment_stages": list(AUGMENT_STAGES),
    }
