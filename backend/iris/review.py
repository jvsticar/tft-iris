"""Post-game review in three parts: augment selections, the line you played, and economy.

Riot's match data is the final state of each board (units, items, traits, level, augments in pick
order, placement, gold left), compared here against the stats explorer built from high-rank games.
If IRIS's recorder captured the game, its level/gold timeline adds the economy detail Riot doesn't
publish. Each section gets a grade and a list of good/bad points; IRIS can write them up as prose.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from meta_engine.analysis.comps import completed_items, main_carry
from meta_engine.analysis.explorer import AUGMENT_STAGES, closest_comp, comp_vector, stage_of_round
from meta_engine.storage import Board, parse_patch

from .econ import analyse_econ, augment_choices, augment_points, econ_points
from .games import QUEUES

COMP_MATCH = 0.5          # cosine similarity needed to call a board "playing" a line
GOOD_AUG, BAD_AUG = 4.25, 4.75
MIN_GAMES = 8             # fewer games than this and a stat isn't used for a verdict
SECTIONS = ("augments", "line", "economy")

stage_label = stage_of_round
__all__ = ["review_game", "trends", "stage_label", "closest_comp", "comp_vector"]


def _board(p: dict[str, Any], match_id: str) -> Board:
    units = [{"id": u["character_id"], "star": u.get("tier", 1), "items": u.get("itemNames", [])}
             for u in p.get("units", [])]
    traits = [{"id": t["name"], "units": t.get("num_units", 0), "style": t.get("style", 0),
               "tier": t.get("tier_current", 0), "tiers": t.get("tier_total", 0)}
              for t in p.get("traits", []) if t.get("tier_current", 0) > 0]
    return Board(match_id, p["puuid"], p["placement"], p.get("level") or 0, p.get("last_round") or 0,
                 p.get("gold_left") or 0, p.get("augments", []), traits, units)


def _name(static: dict[str, Any], kind: str, api: str) -> str:
    return static.get(kind, {}).get(api, {}).get("name", api)


def _f(x: float) -> str:
    return f"{x:.2f}"


class _Section:
    def __init__(self, key: str, title: str):
        self.key, self.title = key, title
        self.points: list[dict[str, Any]] = []
        self.facts: dict[str, Any] = {}

    def add(self, kind: str, code: str, text: str) -> None:
        self.points.append({"kind": kind, "code": code, "text": text, "area": self.key})

    def out(self) -> dict[str, Any]:
        good = sum(p["kind"] == "good" for p in self.points)
        bad = sum(p["kind"] == "bad" for p in self.points)
        grade = "good" if good and not bad else "bad" if bad > good else "mixed" if bad else "neutral"
        return {"key": self.key, "title": self.title, "grade": grade, "points": self.points, **self.facts}


def review_game(match: dict[str, Any], puuid: str, static: dict[str, Any], meta: dict[str, Any] | None,
                recording: list[dict[str, Any]] | None = None, in_game: bool = False,
                vision: dict[str, Any] | None = None) -> dict[str, Any]:
    info = match["info"]
    mid = match["metadata"]["match_id"]
    parts = info["participants"]
    me_raw = next((p for p in parts if p["puuid"] == puuid), None)
    if me_raw is None:
        raise ValueError("You're not in this game.")
    champs = static["champions"]
    same_set = info.get("tft_set_core_name") == static.get("set")
    meta = meta if same_set else None
    comps = (meta or {}).get("comps", [])
    ex = (meta or {}).get("explorer") or {}

    me = _board(me_raw, mid)
    my_units = [u for u in me.units if u["id"] in champs]
    carry = main_carry(me, static)
    vectors = [comp_vector(c) for c in comps]
    comp, sim = closest_comp([u["id"] for u in my_units], comps, vectors) if comps else (None, 0.0)
    played = comp if comp and sim >= COMP_MATCH else None

    aug_sec = _Section("augments", "Augment selections")
    line_sec = _Section("line", "Line selection")
    eco_sec = _Section("economy", "Economy management")

    # ---------------------------------------------------------------- lobby
    lobby, contest = [], []
    for p in sorted(parts, key=lambda x: x["placement"]):
        b = _board(p, mid)
        units = [u["id"] for u in b.units if u["id"] in champs]
        c, s = closest_comp(units, comps, vectors) if comps else (None, 0.0)
        p_carry = main_carry(b, static)
        lobby.append({"placement": p["placement"], "you": p["puuid"] == puuid,
                      "name": p.get("riotIdGameName") or ("You" if p["puuid"] == puuid else None),
                      "comp": c["name"] if c and s >= COMP_MATCH else None,
                      "carry": _name(static, "champions", p_carry) if p_carry else None,
                      "level": p.get("level"), "gold_left": p.get("gold_left"), "units": units,
                      "eliminated_at": stage_of_round(p.get("last_round"))})
        if played and p["puuid"] != puuid and c is played and s >= COMP_MATCH:
            contest.append(p["placement"])

    # ------------------------------------------------------------- augments
    aug_stats = ex.get("augments", {})
    aug_out = []
    for i, a in enumerate(me.augments):
        stage = AUGMENT_STAGES[i] if i < len(AUGMENT_STAGES) else None
        entry: dict[str, Any] = {"augment": a, "name": _name(static, "augments", a), "stage": stage,
                                 "icon": static.get("augments", {}).get(a, {}).get("icon")}
        st = aug_stats.get(a)
        if not in_game and st:
            entry["overall"] = {k: st[k] for k in ("games", "avg_placement", "top4_rate")}
            at = (st.get("stages") or {}).get(stage or "")
            ref = at if at and at["games"] >= MIN_GAMES else (st if st["games"] >= MIN_GAMES else None)
            where = f" when taken at {stage}" if ref is at else ""
            if at:
                entry["at_stage"] = at
            lines = st.get("best_lines") or []
            in_line = next((x for x in lines if played and x["comp"] == played["id"]), None)
            if in_line:
                entry["in_line"] = {k: in_line[k] for k in ("games", "avg_placement")}
            if ref:
                if ref["avg_placement"] <= GOOD_AUG:
                    aug_sec.add("good", "strong_augment", f"{stage or 'Pick'}: {entry['name']} is a strong pick "
                                f"({_f(ref['avg_placement'])} avg{where}).")
                elif ref["avg_placement"] >= BAD_AUG:
                    aug_sec.add("bad", "weak_augment", f"{stage or 'Pick'}: {entry['name']} is one of the weaker "
                                f"augments ({_f(ref['avg_placement'])} avg{where}).")
                else:
                    aug_sec.add("info", "ok_augment", f"{stage or 'Pick'}: {entry['name']} is about average "
                                f"({_f(ref['avg_placement'])} avg{where}).")
            if played and in_line and in_line["games"] >= MIN_GAMES and ref:
                if in_line["avg_placement"] <= ref["avg_placement"] - 0.25:
                    aug_sec.add("good", "augment_fits_line", f"{entry['name']} works well with {played['name']} "
                                f"({_f(in_line['avg_placement'])} avg together).")
                elif in_line["avg_placement"] >= ref["avg_placement"] + 0.25:
                    aug_sec.add("bad", "augment_misfit", f"{entry['name']} underperforms in {played['name']} "
                                f"({_f(in_line['avg_placement'])} avg together vs {_f(ref['avg_placement'])} overall).")
            best = next((x for x in lines if x["games"] >= MIN_GAMES), None)
            if best and played and best["comp"] != played["id"] and (
                    not in_line or best["avg_placement"] <= in_line["avg_placement"] - 0.4):
                entry["best_line"] = {k: best[k] for k in ("name", "games", "avg_placement")}
        aug_out.append(entry)
    offers = (vision or {}).get("augment_offers") or []
    if offers and not in_game and aug_stats:
        names = {a: _name(static, "augments", a) for o in offers for slot in o.get("slots", []) for a in slot}
        names.update({a: _name(static, "augments", a) for a in me.augments})
        choices = augment_choices(offers, me.augments, aug_stats, names, played["id"] if played else None, MIN_GAMES)
        aug_sec.facts["choices"] = choices
        if any("verdict" in c for c in choices):   # the comparison with the offered cards says it better
            aug_sec.points = [p for p in aug_sec.points
                              if p["code"] not in ("strong_augment", "weak_augment", "ok_augment")]
        for kind, code, text in augment_points(choices):
            aug_sec.add(kind, code, text)
    if in_game:
        aug_sec.add("info", "hidden", "Augment stats are hidden while a game is running (Riot's rules).")
    elif not me.augments:
        aug_sec.add("info", "no_augments", "No augments recorded for this game.")
    elif not aug_stats:
        aug_sec.add("info", "no_data", "No augment stats yet: update the data in Settings.")
    aug_sec.facts["augments"] = aug_out

    # ----------------------------------------------------------------- line
    lines = ex.get("lines", {})
    if played:
        line_stats = lines.get(played["id"]) or {"avg_placement": played["avg_placement"], "games": played["games"]}
        line_sec.facts["line"] = {"id": played["id"], "name": played["name"], "tier": played.get("tier"),
                                  "avg_placement": line_stats["avg_placement"], "games": line_stats["games"],
                                  "similarity": round(sim, 2), "contested_by": len(contest)}
        avg = line_stats["avg_placement"]
        verdict = ("good" if avg <= 4.25 else "bad" if avg >= 4.75 else "info")
        line_sec.add(verdict, "line_strength", f"Played {played['name']}: {_f(avg)} avg over {line_stats['games']} "
                     f"high-rank games ({played.get('tier', '?')} tier).")
        if contest:
            line_sec.add("bad" if len(contest) >= 2 else "info", "contested",
                         f"Contested by {len(contest)} other player{'s' if len(contest) > 1 else ''} "
                         f"(they placed {', '.join(map(str, sorted(contest)))}).")
        else:
            line_sec.add("good", "uncontested", "Nobody else in the lobby played this line.")
        # Lines that did better with the augments you had.
        if not in_game and me.augments:
            score: dict[str, list[float]] = defaultdict(list)
            names = {}
            for a in me.augments:
                for x in (aug_stats.get(a) or {}).get("best_lines", []):
                    if x["games"] >= MIN_GAMES:
                        score[x["comp"]].append(x["avg_placement"])
                        names[x["comp"]] = x["name"]
            ranked = sorted(((sum(v) / len(v), c) for c, v in score.items() if len(v) >= min(2, len(me.augments))))
            mine = next((s for s, c in ranked if c == played["id"]), None)
            if ranked and ranked[0][1] != played["id"] and (mine is None or ranked[0][0] <= mine - 0.35):
                line_sec.add("bad" if mine is not None and ranked[0][0] <= mine - 0.6 else "info", "better_line",
                             f"With your augments, {names[ranked[0][1]]} did better ({_f(ranked[0][0])} avg"
                             + (f" vs {_f(mine)} for your line)." if mine is not None else ")."))
            elif mine is not None and ranked and ranked[0][1] == played["id"]:
                line_sec.add("good", "best_line_for_augments", "Your line was the best one in the data for "
                             "the augments you had.")
    elif comps:
        closest = f" (closest: {comp['name']}, {round(sim * 100)}% similar)" if comp else ""
        line_sec.add("info", "off_meta", f"Your board didn't match a known line{closest}.")
    else:
        line_sec.add("info", "no_data", "No line data yet: update the data in Settings.")

    # Carry and board execution, judged against the explorer's best-in-slot builds.
    unit_items = (meta or {}).get("unit_items", {})
    carry_out = None
    if carry:
        cu = next(u for u in my_units if u["id"] == carry)
        done = completed_items(cu["items"], static)
        carry_out = {"unit": carry, "name": champs[carry]["name"], "star": cu["star"],
                     "items": [_name(static, "items", i) for i in cu["items"]]}
        if len(done) < 3:
            line_sec.add("bad", "carry_items", f"Main carry {champs[carry]['name']} had only {len(done)} completed "
                         f"item{'s' if len(done) != 1 else ''}.")
        builds = (unit_items.get(carry) or {}).get("best_builds") or []
        bis = builds[0] if builds else None
        if bis and len(done) == 3:
            if sorted(done) == sorted(bis["items"]):
                line_sec.add("good", "carry_bis", f"{champs[carry]['name']} had the best-in-slot build.")
            else:
                line_sec.add("info", "carry_best_build", f"Best {champs[carry]['name']} build in the data: "
                             + ", ".join(bis["names"]) + f" ({_f(bis['avg_placement'])} avg).")
        star_stats = ((ex.get("units") or {}).get(carry) or {}).get("stars", {})
        three = star_stats.get("3")
        if cu["star"] < 3 and three and three["games"] >= MIN_GAMES and champs[carry]["cost"] <= 3 \
                and three["avg_placement"] <= 3.5:
            line_sec.add("info", "carry_stars", f"{champs[carry]['name']} at 3★ averages "
                         f"{_f(three['avg_placement'])}; yours was {cu['star']}★.")
    if len(my_units) < me.level:
        line_sec.add("bad", "board_not_full", f"Board had {len(my_units)} units at level {me.level}.")
    comps_left = [i for u in my_units for i in u["items"]
                  if static["items"].get(i, {}).get("kind") == "component"]
    if comps_left:
        line_sec.add("bad", "unbuilt_components", f"{len(comps_left)} item component{'s' if len(comps_left) > 1 else ''} "
                     "left unbuilt on the board.")

    # -------------------------------------------------------------- economy
    eco = ex.get("economy") or {}
    out_stage = stage_of_round(me.last_round)
    eco_sec.facts.update(level=me.level, gold_left=me.gold_left, eliminated_at=out_stage if me.placement > 1 else None)
    if me.placement >= 5 and me.gold_left >= 10:
        eco_sec.add("bad", "gold_unspent", f"Went out with {me.gold_left} gold unspent: that gold could have "
                    "been levels or rerolls.")
    elif me.placement >= 5:
        eco_sec.add("good", "gold_spent", "Spent your gold before going out.")
    base = (eco.get("level_when_out_by_stage") or {}).get((out_stage or "").split("-")[0]) if me.placement > 1 else None
    if base and base["games"] >= MIN_GAMES and base["avg_level"]:
        diff = me.level - base["avg_level"]
        if diff <= -0.6:
            eco_sec.add("bad", "level_behind_stage", f"Level {me.level} at stage {out_stage}; high-rank players "
                        f"going out in stage {out_stage.split('-')[0]} average {base['avg_level']:.1f}.")
        elif diff >= 0.4:
            eco_sec.add("good", "level_ahead_stage", f"Level {me.level} by stage {out_stage}, ahead of the "
                        f"{base['avg_level']:.1f} average.")
    if me.placement <= 4 and eco.get("top4_avg_level") and me.level < eco["top4_avg_level"] - 0.7:
        eco_sec.add("info", "under_leveled", f"Top 4 at level {me.level}; top-4 boards average "
                    f"{eco['top4_avg_level']:.1f}.")
    outlasted_by = [p["level"] for p in lobby if not p["you"] and p["placement"] < me.placement and p["level"]]
    if me.placement >= 5 and outlasted_by and me.level < min(outlasted_by):
        eco_sec.add("bad", "level_behind_lobby", f"Everyone who outlasted you reached level {min(outlasted_by)}+; "
                    f"you were {me.level}.")

    econ = analyse_econ((vision or {}).get("samples") or [])
    if econ:
        eco_sec.facts["econ"] = econ
        for kind, code, text in econ_points(econ):
            eco_sec.add(kind, code, text)
    timeline = None
    if recording:
        timeline = [{"t": int(s.get("game_time", 0)), "level": s.get("level"), "gold": s.get("gold"),
                     "health": s.get("health")}
                    for s in recording if s.get("level") is not None or s.get("gold") is not None] or None
    if timeline and not econ:   # the screen reader's per-round view supersedes the coarse timeline
        reached: dict[int, int] = {}
        for s in timeline:
            if s["level"] and s["level"] not in reached:
                reached[s["level"]] = s["t"]
        eco_sec.facts["level_times"] = {str(k): v for k, v in sorted(reached.items())}
        for lv in (6, 7, 8, 9):
            if lv in reached:
                m, sec = divmod(reached[lv], 60)
                eco_sec.add("info", f"reached_{lv}", f"Hit level {lv} at {m}:{sec:02d} game time.")
        golds = [s for s in timeline if s["gold"] is not None]
        mid_game = [s for s in golds if 600 <= s["t"] <= 1200]   # roughly stages 3-4
        if len(mid_game) >= 4:
            at_50 = sum(s["gold"] >= 50 for s in mid_game) / len(mid_game)
            broke = sum(s["gold"] < 10 for s in mid_game) / len(mid_game)
            eco_sec.facts["interest_rate"] = round(at_50, 2)
            if at_50 >= 0.5:
                eco_sec.add("good", "held_interest", f"Sat on 50+ gold {round(at_50 * 100)}% of the mid game: "
                            "full interest.")
            elif broke >= 0.5:
                eco_sec.add("info", "low_gold_mid", f"Under 10 gold {round(broke * 100)}% of the mid game: "
                            "a roll-heavy line, or rolling without a plan.")
        peak = max((s["gold"] for s in golds), default=0)
        if peak >= 80:
            eco_sec.add("bad", "hoarded", f"Peaked at {int(peak)} gold: past 50 extra gold earns no interest.")
    elif not econ:
        eco_sec.add("info", "no_timeline", "No gold/round readings for this game (IRIS reads them from your "
                    "screen when it's running and screen reading is on).")

    sections = [s.out() for s in (aug_sec, line_sec, eco_sec)]
    findings = [p for s in sections for p in s["points"]]
    if me.placement == 1:
        findings.append({"kind": "good", "code": "win", "text": "First place.", "area": "result"})
    elif me.placement <= 4:
        findings.append({"kind": "good", "code": "top4", "text": f"Top 4 ({me.placement}).", "area": "result"})

    return {
        "match_id": mid,
        "queue": QUEUES.get(info.get("queue_id"), f"Queue {info.get('queue_id')}"),
        "game_datetime": info.get("game_datetime"),
        "game_length": info.get("game_length"),
        "patch": parse_patch(info.get("game_version")),
        "set": info.get("tft_set_core_name"),
        "placement": me.placement,
        "level": me.level,
        "eliminated_at": out_stage if me.placement > 1 else None,
        "gold_left": me.gold_left,
        "damage_to_players": me_raw.get("total_damage_to_players"),
        "board": [{"unit": u["id"], "name": champs[u["id"]]["name"], "cost": champs[u["id"]]["cost"],
                   "star": u["star"], "items": u["items"], "item_names": [_name(static, "items", i) for i in u["items"]]}
                  for u in my_units],
        "traits": [{"trait": t["id"], "name": _name(static, "traits", t["id"]), "units": t["units"], "style": t["style"]}
                   for t in sorted(me.traits, key=lambda t: (-t["style"], -t["units"]))],
        "carry": carry_out,
        "comp": line_sec.facts.get("line"),
        "augments": aug_out,
        "sections": sections,
        "findings": findings,
        "lobby": lobby,
        "timeline": timeline,
        "data_note": ("Riot's match data is end-of-game only (final board, augments in pick order). "
                      + ("Gold, rounds and augment offers were read from your screen during the game; "
                         "single readings can be off." if econ or offers else
                         "Turn on screen reading in Settings to review your gold and the augments you were offered.")),
        "watched": bool(econ or offers),
        "augment_stats_hidden": in_game,
        "meta_available": bool(comps),
    }


def trends(reviews: list[dict[str, Any]]) -> dict[str, Any]:
    """Patterns across several reviewed games."""
    if not reviews:
        return {"games": 0}
    n = len(reviews)
    places = [r["placement"] for r in reviews]
    by_comp: dict[str, list[int]] = defaultdict(list)
    for r in reviews:
        by_comp[(r.get("comp") or {}).get("name") or "Off-meta"].append(r["placement"])
    issues: dict[str, int] = defaultdict(int)
    for r in reviews:
        for code in {f["code"] for f in r["findings"] if f["kind"] == "bad"}:
            issues[code] += 1
    grades: dict[str, dict[str, int]] = {k: defaultdict(int) for k in SECTIONS}
    for r in reviews:
        for s in r.get("sections", []):
            grades[s["key"]][s["grade"]] += 1
    return {
        "games": n,
        "avg_placement": round(sum(places) / n, 2),
        "top4_rate": round(sum(p <= 4 for p in places) / n, 3),
        "wins": sum(p == 1 for p in places),
        "comps": sorted(({"comp": c, "games": len(p), "avg_placement": round(sum(p) / len(p), 2)}
                         for c, p in by_comp.items()), key=lambda x: -x["games"]),
        "recurring_issues": sorted(({"issue": k, "games": v} for k, v in issues.items() if v >= 2),
                                   key=lambda x: -x["games"]),
        "section_grades": {k: dict(v) for k, v in grades.items()},
        "recent_placements": places,
    }
