"""Groups final boards into comps and builds a guide for each one.

How boards become comps:
  1. Each board gets a key: (its strongest active trait, its main carry). The carry is the
     unit holding the most items, tie-broken by star level and cost.
  2. Keys with enough games become comps. Rare keys are merged into the most similar comp
     (cosine similarity of unit frequencies) when they are close enough, otherwise dropped.
  3. Comps that end up near-identical (same units, different key) are merged together.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable

from ..storage import Board
from .stats import PlacementStats, cosine, tier_for

MERGE_SMALL_THRESHOLD = 0.6
MERGE_COMPS_THRESHOLD = 0.85


def board_units(board: Board, static: dict[str, Any]) -> list[dict[str, Any]]:
    """The board's real champions (drops summons and unknown units)."""
    return [u for u in board.units if u["id"] in static["champions"]]


def completed_items(items: list[str], static: dict[str, Any]) -> list[str]:
    known = static["items"]
    return [i for i in items if i in known and known[i]["kind"] != "component"]


def main_carry(board: Board, static: dict[str, Any]) -> str | None:
    units = board_units(board, static)
    if not units:
        return None
    champs = static["champions"]
    best = max(units, key=lambda u: (len(completed_items(u["items"], static)), u["star"],
                                     champs[u["id"]]["cost"]))
    return best["id"]


def main_trait(board: Board, static: dict[str, Any], carry: str | None = None) -> str | None:
    """The trait the comp is built around: the carry's strongest active trait if it has one
    (so an Ahri comp with a Bruiser frontline is a Mage comp), else the board's strongest."""
    # Unique traits (a single breakpoint at 1 unit) don't define a comp.
    candidates = [t for t in board.traits if not (t["tiers"] == 1 and t["units"] <= 1)]
    if not candidates:
        return None
    carry_traits = set(static["champions"].get(carry, {}).get("traits", [])) if carry else set()
    # Riot reports trait ids; Community Dragon lists champion traits by display name.
    names = {tid: static["traits"].get(tid, {}).get("name") for tid in (t["id"] for t in candidates)}
    own = [t for t in candidates if t["id"] in carry_traits or names[t["id"]] in carry_traits]
    best = max(own or candidates, key=lambda t: (t["style"], t["units"], t["tier"]))
    return best["id"]


def unit_vector(boards: Iterable[Board], static: dict[str, Any]) -> dict[str, float]:
    counts: Counter = Counter()
    n = 0
    for b in boards:
        n += 1
        counts.update({u["id"] for u in board_units(b, static)})
    return {k: v / n for k, v in counts.items()} if n else {}


@dataclass
class Cluster:
    key: tuple[str | None, str | None]
    boards: list[Board] = field(default_factory=list)
    _vector: dict[str, float] | None = None

    def vector(self, static) -> dict[str, float]:
        if self._vector is None:
            self._vector = unit_vector(self.boards, static)
        return self._vector

    def absorb(self, other: "Cluster") -> None:
        self.boards.extend(other.boards)
        self._vector = None


def cluster_boards(boards: list[Board], static: dict[str, Any], min_games: int) -> list[Cluster]:
    groups: dict[tuple, Cluster] = {}
    for b in boards:
        carry = main_carry(b, static)
        key = (main_trait(b, static, carry), carry)
        groups.setdefault(key, Cluster(key)).boards.append(b)

    ordered = sorted(groups.values(), key=lambda c: len(c.boards), reverse=True)
    seeds = [c for c in ordered if len(c.boards) >= min_games]
    small = [c for c in ordered if len(c.boards) < min_games]

    # Fold near-duplicate seeds into bigger ones first.
    merged: list[Cluster] = []
    for c in seeds:
        target = max(merged, key=lambda m: cosine(m.vector(static), c.vector(static)), default=None)
        if target and cosine(target.vector(static), c.vector(static)) >= MERGE_COMPS_THRESHOLD:
            target.absorb(c)
        else:
            merged.append(c)

    # Then give rare variants to their closest comp, if any is close enough.
    for c in small:
        if not merged:
            break
        target = max(merged, key=lambda m: cosine(m.vector(static), c.vector(static)))
        if cosine(target.vector(static), c.vector(static)) >= MERGE_SMALL_THRESHOLD:
            target.absorb(c)

    return [c for c in merged if len(c.boards) >= min_games]


# ----------------------------------------------------------------- comp guide

def _play_style(carry: str | None, cluster: Cluster, static: dict[str, Any]) -> dict[str, str]:
    """A rough leveling plan. Match data only has final boards, so this is a heuristic
    from the carry's cost and how often it ends 3-star; it is labelled as such."""
    if not carry:
        return {"style": "standard", "plan": "Level 8 at 4-1/4-2 and roll for upgrades.", "source": "heuristic"}
    cost = static["champions"][carry]["cost"]
    stars = [u["star"] for b in cluster.boards for u in b.units if u["id"] == carry]
    three_star_rate = sum(s >= 3 for s in stars) / len(stars) if stars else 0
    if cost == 1 and three_star_rate >= 0.4:
        return {"style": "reroll-1", "plan": "Slow roll at level 5 above 50 gold for 3-star carry.", "source": "heuristic"}
    if cost == 2 and three_star_rate >= 0.4:
        return {"style": "reroll-2", "plan": "Slow roll at level 6 above 50 gold for 3-star carry.", "source": "heuristic"}
    if cost == 3 and three_star_rate >= 0.3:
        return {"style": "reroll-3", "plan": "Slow roll at level 7 above 50 gold for 3-star carry.", "source": "heuristic"}
    if cost >= 5:
        return {"style": "fast-9", "plan": "Level 8 at 4-1, level 9 at 5-1, roll for 5-costs.", "source": "heuristic"}
    return {"style": "fast-8", "plan": "Level 8 at 4-1/4-2, roll down for 2-star 4-cost carry.", "source": "heuristic"}


def build_comp(cluster: Cluster, static: dict[str, Any], total_boards: int,
               prior_weight: float) -> dict[str, Any]:
    champs, traits, items = static["champions"], static["traits"], static["items"]
    boards = cluster.boards
    n = len(boards)

    overall = PlacementStats()
    unit_presence: Counter = Counter()
    unit_stars: dict[str, list[int]] = defaultdict(list)
    unit_place: dict[str, PlacementStats] = defaultdict(PlacementStats)
    unit_item_counts: dict[str, Counter] = defaultdict(Counter)
    unit_item_place: dict[tuple, PlacementStats] = defaultdict(PlacementStats)
    unit_builds: dict[str, Counter] = defaultdict(Counter)
    build_place: dict[tuple, PlacementStats] = defaultdict(PlacementStats)
    carry_counts: Counter = Counter()   # boards where the unit holds 3 completed items
    holder_counts: Counter = Counter()  # boards where it holds exactly 2 (usually a tank)
    trait_levels: dict[str, Counter] = defaultdict(Counter)
    levels: Counter = Counter()
    augment_place: dict[str, PlacementStats] = defaultdict(PlacementStats)
    board_sizes: Counter = Counter()

    for b in boards:
        overall.add(b.placement)
        levels[b.level] += 1
        units = board_units(b, static)
        board_sizes[len(units)] += 1
        for u in units:
            uid = u["id"]
            unit_presence[uid] += 1
            unit_stars[uid].append(u["star"])
            unit_place[uid].add(b.placement)
            done = completed_items(u["items"], static)
            if len(done) >= 3:
                carry_counts[uid] += 1
            elif len(done) == 2:
                holder_counts[uid] += 1
            for it in done:
                unit_item_counts[uid][it] += 1
                unit_item_place[(uid, it)].add(b.placement)
            if len(done) == 3:
                build = tuple(sorted(done))
                unit_builds[uid][build] += 1
                build_place[(uid, build)].add(b.placement)
        for t in b.traits:
            trait_levels[t["id"]][t["units"]] += 1
        for a in b.augments:
            augment_place[a].add(b.placement)

    def unit_entry(uid: str) -> dict[str, Any]:
        stars = unit_stars[uid]
        top_items = [
            {"item": it, "name": items[it]["name"], "count": c, "frequency": round(c / unit_presence[uid], 3),
             **{k: v for k, v in unit_item_place[(uid, it)].summary(prior_weight).items()
                if k in ("avg_placement", "score")}}
            for it, c in unit_item_counts[uid].most_common(6)
        ]
        builds = sorted(
            ({"items": list(bld), "names": [items[i]["name"] for i in bld], "count": c,
              **{k: v for k, v in build_place[(uid, bld)].summary(prior_weight).items()
                 if k in ("avg_placement", "score")}}
             for bld, c in unit_builds[uid].most_common(10) if c >= 3),
            key=lambda x: x["score"],
        )[:3]
        return {
            "unit": uid,
            "name": champs[uid]["name"],
            "cost": champs[uid]["cost"],
            "frequency": round(unit_presence[uid] / n, 3),
            "avg_star": round(sum(stars) / len(stars), 2),
            "three_star_rate": round(sum(s >= 3 for s in stars) / len(stars), 3),
            "avg_placement": round(unit_place[uid].avg, 3),
            "is_carry": carry_counts[uid] / n >= 0.4,
            "is_item_holder": (carry_counts[uid] + holder_counts[uid]) / n >= 0.4,
            "items": top_items,
            "best_builds": builds,
        }

    by_freq = sorted(unit_presence, key=lambda u: (-unit_presence[u], champs[u]["cost"]))
    core = [u for u in by_freq if unit_presence[u] / n >= 0.75]
    flex = [u for u in by_freq if 0.25 <= unit_presence[u] / n < 0.75]
    final_size = board_sizes.most_common(1)[0][0] if board_sizes else len(core)
    final_board = (core + flex)[:max(final_size, len(core))]
    carries = sorted((u for u in by_freq if carry_counts[u] / n >= 0.4),
                     key=lambda u: (-carry_counts[u], -champs[u]["cost"]))
    holders = [u for u in by_freq if u not in carries
               and (carry_counts[u] + holder_counts[u]) / n >= 0.4]

    key_trait, key_carry = cluster.key
    primary_carry = carries[0] if carries else key_carry
    name_parts = []
    if key_trait and key_trait in traits:
        name_parts.append(traits[key_trait]["name"])
    if primary_carry and primary_carry in champs:
        name_parts.append(champs[primary_carry]["name"])
    if len(carries) > 1 and carries[1] in champs:
        name_parts[-1] += f" & {champs[carries[1]]['name']}"

    active_traits = []
    for tid, lvls in trait_levels.items():
        freq = sum(lvls.values()) / n
        if freq < 0.5 or tid not in traits:
            continue
        units_common = lvls.most_common(1)[0][0]
        active_traits.append({"trait": tid, "name": traits[tid]["name"], "units": units_common,
                              "frequency": round(freq, 3)})
    active_traits.sort(key=lambda t: (-t["units"], -t["frequency"]))

    summary = overall.summary(prior_weight, total_boards)
    level_avg = sum(l * c for l, c in levels.items()) / n
    return {
        "id": "-".join(p for p in (key_trait, primary_carry) if p) or "misc",
        "name": " ".join(name_parts) or "Unnamed comp",
        "tier": tier_for(summary["score"]),
        **summary,
        "carries": [unit_entry(u) for u in carries],
        "item_holders": [unit_entry(u) for u in holders],
        "core_units": [unit_entry(u) for u in core],
        "flex_units": [unit_entry(u) for u in flex],
        "final_board": final_board,
        "traits": active_traits,
        "final_level": {"average": round(level_avg, 2), "most_common": levels.most_common(1)[0][0]},
        "play_style": _play_style(primary_carry, cluster, static),
        # Out-of-game only: Riot/Overwolf rules forbid showing augment placement stats in-game.
        "augments_out_of_game_only": [
            {"augment": a, "name": static["augments"].get(a, {}).get("name", a),
             "frequency": round(s.n / n, 3), **{k: v for k, v in s.summary(prior_weight).items()
                                                if k in ("avg_placement", "score")}}
            for a, s in sorted(augment_place.items(), key=lambda kv: -kv[1].n)[:15]
        ],
        # Safe to show in-game: just which augments are commonly taken, no outcome stats.
        "common_augments": [a for a, _ in sorted(augment_place.items(), key=lambda kv: -kv[1].n)[:10]],
    }


def build_comps(boards: list[Board], static: dict[str, Any], min_games: int,
                prior_weight: float) -> list[dict[str, Any]]:
    clusters = cluster_boards(boards, static, min_games)
    total = len(boards)
    comps = [build_comp(c, static, total, prior_weight) for c in clusters]
    # Keep ids unique even if two clusters ended up with the same key name.
    seen: Counter = Counter()
    for c in comps:
        seen[c["id"]] += 1
        if seen[c["id"]] > 1:
            c["id"] += f"-{seen[c['id']]}"
    comps.sort(key=lambda c: c["score"])
    return comps
