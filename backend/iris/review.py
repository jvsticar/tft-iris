"""Post-game review: compares one of your games to the meta and to the rest of the lobby.

Riot's match data is the final state of each board (units, items, traits, level, augments,
placement, gold left), so the review is about decisions visible at the end: comp choice and
contest, items on the carry, star levels, level, unspent gold, augments, near-miss traits.
If the recorder captured the game, the level/gold timeline is added. Everything here is facts
and comparisons; IRIS turns them into coaching.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from meta_engine.analysis.comps import completed_items, main_carry
from meta_engine.analysis.stats import cosine
from meta_engine.storage import Board, parse_patch

from .games import QUEUES

COMP_MATCH = 0.5      # cosine similarity needed to call a board "playing" a meta comp


def stage_label(last_round: int | None) -> str | None:
    """Riot's round counter -> stage-round (stage 1 has 4 rounds, later stages 7). Approximate."""
    if not last_round:
        return None
    if last_round <= 4:
        return f"1-{last_round}"
    return f"{(last_round - 5) // 7 + 2}-{(last_round - 5) % 7 + 1}"


def _board(p: dict[str, Any], match_id: str) -> Board:
    units = [{"id": u["character_id"], "star": u.get("tier", 1), "items": u.get("itemNames", [])}
             for u in p.get("units", [])]
    traits = [{"id": t["name"], "units": t.get("num_units", 0), "style": t.get("style", 0),
               "tier": t.get("tier_current", 0), "tiers": t.get("tier_total", 0)}
              for t in p.get("traits", []) if t.get("tier_current", 0) > 0]
    return Board(match_id, p["puuid"], p["placement"], p.get("level") or 0, p.get("last_round") or 0,
                 p.get("gold_left") or 0, p.get("augments", []), traits, units)


def comp_vector(comp: dict[str, Any]) -> dict[str, float]:
    vec = {}
    for g in ("core_units", "flex_units", "carries", "item_holders"):
        for u in comp.get(g, []):
            vec[u["unit"]] = max(vec.get(u["unit"], 0), u.get("frequency", 0.5))
    for u in comp.get("final_board", []):
        vec.setdefault(u, 0.5)
    return vec


def closest_comp(unit_ids: list[str], comps: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, float]:
    mine = {u: 1.0 for u in unit_ids}
    best, score = None, 0.0
    for c in comps:
        s = cosine(mine, comp_vector(c))
        if s > score:
            best, score = c, s
    return best, score


def augment_overall(meta: dict[str, Any] | None) -> dict[str, dict[str, float]]:
    """Each augment's games-weighted average placement across all comps."""
    acc: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for c in (meta or {}).get("comps", []):
        for a in c.get("augments_out_of_game_only", []):
            games = a.get("frequency", 0) * c.get("games", 0)
            acc[a["augment"]][0] += a["avg_placement"] * games
            acc[a["augment"]][1] += games
    return {k: {"avg_placement": round(s / n, 2), "games": int(n)} for k, (s, n) in acc.items() if n}


def _name(static: dict[str, Any], kind: str, api: str) -> str:
    return static.get(kind, {}).get(api, {}).get("name", api)


def review_game(match: dict[str, Any], puuid: str, static: dict[str, Any], meta: dict[str, Any] | None,
                recording: list[dict[str, Any]] | None = None, in_game: bool = False) -> dict[str, Any]:
    info = match["info"]
    mid = match["metadata"]["match_id"]
    parts = info["participants"]
    me_raw = next((p for p in parts if p["puuid"] == puuid), None)
    if me_raw is None:
        raise ValueError("You're not in this game.")
    champs, items = static["champions"], static["items"]
    comps = (meta or {}).get("comps", [])
    same_set = info.get("tft_set_core_name") == static.get("set")

    me = _board(me_raw, mid)
    my_units = [u for u in me.units if u["id"] in champs]
    carry = main_carry(me, static)
    comp, sim = closest_comp([u["id"] for u in my_units], comps) if same_set else (None, 0.0)
    played = comp if comp and sim >= COMP_MATCH else None

    findings: list[dict[str, Any]] = []

    def add(kind: str, code: str, text: str, area: str) -> None:
        findings.append({"kind": kind, "code": code, "area": area, "text": text})

    # ---------------------------------------------------------------- lobby
    lobby = []
    contest = []
    for p in sorted(parts, key=lambda x: x["placement"]):
        b = _board(p, mid)
        units = [u["id"] for u in b.units if u["id"] in champs]
        c, s = closest_comp(units, comps) if same_set else (None, 0.0)
        c_name = c["name"] if c and s >= COMP_MATCH else None
        p_carry = main_carry(b, static)
        name = p.get("riotIdGameName") or ("You" if p["puuid"] == puuid else None)
        lobby.append({"placement": p["placement"], "you": p["puuid"] == puuid, "name": name,
                      "comp": c_name, "carry": _name(static, "champions", p_carry) if p_carry else None,
                      "level": p.get("level"), "units": units})
        if played and p["puuid"] != puuid and c is played and s >= COMP_MATCH:
            contest.append(p["placement"])

    # --------------------------------------------------------- comp & contest
    if played:
        add("info", "comp", f"Played {played['name']} ({played['tier']} tier, {played['avg_placement']:.2f} avg "
                            f"over {played['games']} high-rank games).", "comp")
        if contest:
            add("bad" if len(contest) >= 2 else "info", "contested",
                f"{len(contest)} other player{'s' if len(contest) > 1 else ''} played it too "
                f"(placed {', '.join(map(str, sorted(contest)))}).", "comp")
        if played["tier"] in ("C", "D"):
            add("bad", "weak_comp", f"{played['name']} is {played['tier']} tier this patch.", "comp")
        board_ids = {u["id"] for u in my_units}
        missing = [u for u in played.get("core_units", []) if u["unit"] not in board_ids]
        if missing:
            add("bad" if len(missing) >= 2 else "info", "missing_core",
                "Missing core units: " + ", ".join(u["name"] for u in missing) + ".", "board")
    elif comps and same_set:
        closest = f" (closest: {comp['name']}, {round(sim * 100)}% similar)" if comp else ""
        add("info", "off_meta", f"Board doesn't match a meta comp{closest}.", "comp")

    # ------------------------------------------------------------- carry
    unit_stats = {}
    if played:
        unit_stats = {u["unit"]: u for g in ("carries", "item_holders", "core_units", "flex_units")
                      for u in played.get(g, [])}
    carry_out = None
    if carry:
        cu = next(u for u in my_units if u["id"] == carry)
        done = completed_items(cu["items"], static)
        carry_out = {"unit": carry, "name": champs[carry]["name"], "star": cu["star"],
                     "items": [_name(static, "items", i) for i in cu["items"]]}
        st = unit_stats.get(carry)
        if len(done) < 3:
            add("bad", "carry_items", f"Main carry {champs[carry]['name']} ended with {len(done)} completed "
                                      f"item{'s' if len(done) != 1 else ''}.", "items")
        if st:
            typical = {i["item"] for i in st.get("items", [])}
            odd = [i for i in done if i not in typical]
            if odd and typical:
                add("info", "carry_odd_items", f"{champs[carry]['name']} had "
                    + ", ".join(_name(static, "items", i) for i in odd)
                    + "; the comp's usual items are " + ", ".join(i["name"] for i in st["items"][:4]) + ".", "items")
            builds = st.get("best_builds") or []
            if builds and sorted(done) != sorted(builds[0]["items"]):
                add("info", "carry_best_build", f"Best {champs[carry]['name']} build in the data: "
                    + ", ".join(builds[0]["names"]) + f" ({builds[0]['avg_placement']:.2f} avg).", "items")
            if st.get("three_star_rate", 0) >= 0.4 and cu["star"] < 3:
                add("bad", "carry_stars", f"{champs[carry]['name']} stayed {cu['star']}-star; it's 3-starred in "
                                          f"{round(st['three_star_rate'] * 100)}% of games in this comp.", "board")
            elif cu["star"] < round(st.get("avg_star", 2)) and cu["star"] < 2:
                add("bad", "carry_stars", f"{champs[carry]['name']} was only {cu['star']}-star.", "board")

    # ------------------------------------------------------- board & econ
    if len(my_units) < me.level:
        add("bad", "board_not_full", f"Board had {len(my_units)} units at level {me.level}.", "board")
    comps_left = [i for u in my_units for i in u["items"] if items.get(i, {}).get("kind") == "component"]
    if comps_left:
        add("bad", "unbuilt_components", f"{len(comps_left)} component{'s' if len(comps_left) > 1 else ''} "
            "still unbuilt on the board.", "items")
    if me.placement >= 5 and me.gold_left >= 10:
        add("bad", "gold_unspent", f"Eliminated with {me.gold_left} gold unspent.", "econ")
    if played and me.placement <= 4 and played.get("final_level"):
        typical = played["final_level"]["average"]
        if me.level < typical - 0.5:
            add("bad", "under_leveled", f"Finished level {me.level}; this comp averages {typical:.1f} at the end.", "econ")
    lobby_level = [p["level"] for p in lobby if not p["you"] and p["placement"] < me.placement and p["level"]]
    if me.placement >= 5 and lobby_level and me.level < min(lobby_level):
        add("info", "level_behind", f"Level {me.level} when eliminated; everyone who outlasted you reached "
                                    f"at least {min(lobby_level)}.", "econ")

    near = []
    for t in me_raw.get("traits", []):
        tid = t.get("name")
        bps = [b["min"] for b in static["traits"].get(tid, {}).get("breakpoints", [])]
        n = t.get("num_units", 0)
        nxt = next((b for b in bps if b > n), None)
        if nxt and nxt - n == 1 and n >= 2:
            near.append(f"{_name(static, 'traits', tid)} {n}/{nxt}")
    if near:
        add("info", "near_breakpoint", "One unit short of a breakpoint: " + ", ".join(near) + ".", "board")

    # ------------------------------------------------------------ augments
    overall = augment_overall(meta) if not in_game else {}
    in_comp = {a["augment"]: a for a in (played or {}).get("augments_out_of_game_only", [])} if not in_game else {}
    aug_out = []
    for a in me.augments:
        entry = {"augment": a, "name": _name(static, "augments", a)}
        if not in_game:
            if a in in_comp:
                entry["in_comp"] = {"avg_placement": in_comp[a]["avg_placement"], "frequency": in_comp[a]["frequency"]}
            if a in overall:
                entry["overall"] = overall[a]
            ref = entry.get("in_comp") or entry.get("overall")
            if ref and ref["avg_placement"] >= 4.7:
                add("bad", "weak_augment", f"{entry['name']} averages {ref['avg_placement']:.2f}"
                    + (" in this comp." if "in_comp" in entry else " overall."), "augments")
            elif ref and ref["avg_placement"] <= 4.1:
                add("good", "strong_augment", f"{entry['name']} is a strong pick ({ref['avg_placement']:.2f} avg"
                    + (" in this comp)." if "in_comp" in entry else ")."), "augments")
        aug_out.append(entry)

    # ------------------------------------------------------------- result
    if me.placement == 1:
        add("good", "win", "First place.", "result")
    elif me.placement <= 4:
        add("good", "top4", f"Top 4 ({me.placement}).", "result")

    timeline = None
    if recording:
        timeline = [{"t": int(s.get("game_time", 0)), "level": s.get("level"), "gold": s.get("gold"),
                     "health": s.get("health")}
                    for s in recording if s.get("level") is not None or s.get("gold") is not None]
        timeline = timeline or None
        if timeline:
            reached = {}
            for s in timeline:
                if s["level"] and s["level"] not in reached:
                    reached[s["level"]] = s["t"]
            for lv in (6, 7, 8, 9):
                if lv in reached:
                    m, sec = divmod(reached[lv], 60)
                    add("info", f"reached_{lv}", f"Hit level {lv} at {m}:{sec:02d} game time.", "econ")

    return {
        "match_id": mid,
        "queue": QUEUES.get(info.get("queue_id"), f"Queue {info.get('queue_id')}"),
        "game_datetime": info.get("game_datetime"),
        "game_length": info.get("game_length"),
        "patch": parse_patch(info.get("game_version")),
        "set": info.get("tft_set_core_name"),
        "placement": me.placement,
        "level": me.level,
        "eliminated_at": stage_label(me.last_round),
        "gold_left": me.gold_left,
        "damage_to_players": me_raw.get("total_damage_to_players"),
        "board": [{"unit": u["id"], "name": champs[u["id"]]["name"], "cost": champs[u["id"]]["cost"],
                   "star": u["star"], "items": u["items"], "item_names": [_name(static, "items", i) for i in u["items"]]}
                  for u in my_units],
        "traits": [{"trait": t["id"], "name": _name(static, "traits", t["id"]), "units": t["units"], "style": t["style"]}
                   for t in sorted(me.traits, key=lambda t: (-t["style"], -t["units"]))],
        "carry": carry_out,
        "comp": ({"id": played["id"], "name": played["name"], "tier": played["tier"],
                  "avg_placement": played["avg_placement"], "similarity": round(sim, 2), "contested_by": len(contest)}
                 if played else None),
        "augments": aug_out,
        "findings": findings,
        "lobby": lobby,
        "timeline": timeline,
        "data_note": ("Riot's match data is end-of-game only: it shows the final board, not when you rolled, "
                      "leveled or what you passed on. " + ("Timeline from IRIS's recorder." if timeline else "")).strip(),
        "augment_stats_hidden": in_game,
        "meta_available": bool(comps) and same_set,
    }


def trends(reviews: list[dict[str, Any]]) -> dict[str, Any]:
    """Patterns across several reviewed games."""
    if not reviews:
        return {"games": 0}
    n = len(reviews)
    places = [r["placement"] for r in reviews]
    by_comp: dict[str, list[int]] = defaultdict(list)
    for r in reviews:
        by_comp[(r["comp"] or {}).get("name") or "Off-meta"].append(r["placement"])
    issues: dict[str, int] = defaultdict(int)
    for r in reviews:
        for code in {f["code"] for f in r["findings"] if f["kind"] == "bad"}:
            issues[code] += 1
    return {
        "games": n,
        "avg_placement": round(sum(places) / n, 2),
        "top4_rate": round(sum(p <= 4 for p in places) / n, 3),
        "wins": sum(p == 1 for p in places),
        "comps": sorted(({"comp": c, "games": len(p), "avg_placement": round(sum(p) / len(p), 2)}
                         for c, p in by_comp.items()), key=lambda x: -x["games"]),
        "recurring_issues": sorted(({"issue": k, "games": v} for k, v in issues.items() if v >= 2),
                                   key=lambda x: -x["games"]),
        "recent_placements": places,
    }
