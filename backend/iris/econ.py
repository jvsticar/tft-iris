"""Turns the screen reader's samples into economy facts and augment-choice facts for the review.

Gold comes from reading the screen, so single readings can be wrong; one-off spikes are smoothed
out before anything is concluded. Everything here describes a finished game.
"""

from __future__ import annotations

from typing import Any

INTEREST_CAP = 50
# A standard high-elo leveling curve (round each level is usually reached by). Lines like reroll
# deliberately stay lower; the review says "standard curve", not "mistake", when you're behind it.
STANDARD_LEVELS = {5: "2-1", 6: "2-5", 7: "3-5", 8: "4-2", 9: "5-1"}


def round_key(r: str | None) -> tuple[int, int]:
    if not r:
        return (0, 0)
    a, b = r.split("-")
    return (int(a), int(b))


def clean_gold(samples: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Samples with a readable gold value, one-off misreads removed."""
    rows = [s for s in samples if isinstance(s.get("gold"), int)]
    out = []
    for i, s in enumerate(rows):
        prev = rows[i - 1]["gold"] if i else None
        nxt = rows[i + 1]["gold"] if i + 1 < len(rows) else None
        g = s["gold"]
        if prev is not None and nxt is not None and abs(prev - nxt) <= 3 and abs(g - prev) > 12:
            continue  # a spike that the neighbours disagree with
        out.append(s)
    return out


def rounds(samples: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per round: gold at the start and end, lowest point, gold spent, level and health."""
    rows = clean_gold(samples)
    by: dict[str, list[dict[str, Any]]] = {}
    order: list[str] = []
    for s in rows:
        r = s.get("round")
        if not r:
            continue
        if r not in by:
            by[r] = []
            order.append(r)
        by[r].append(s)
    out = []
    for r in sorted(order, key=round_key):
        ss = by[r]
        golds = [s["gold"] for s in ss]
        spent = sum(max(0, a - b) for a, b in zip(golds, golds[1:]))
        levels = [s["level"] for s in ss if s.get("level")]
        hp = [s["health"] for s in ss if s.get("health") is not None]
        out.append({"round": r, "start": golds[0], "end": golds[-1], "low": min(golds), "high": max(golds),
                    "spent": spent, "level": levels[-1] if levels else None,
                    "health": hp[-1] if hp else None})
    return out


def analyse_econ(samples: list[dict[str, Any]]) -> dict[str, Any] | None:
    rs = rounds(samples or [])
    if len(rs) < 3:
        return None
    level_at: dict[int, str] = {}
    last_level = None
    for r in rs:
        if r["level"] and r["level"] != last_level:
            for lv in range((last_level or r["level"] - 1) + 1, r["level"] + 1):
                level_at.setdefault(lv, r["round"])
            last_level = r["level"]
    interest = [min(5, r["end"] // 10) for r in rs if round_key(r["round"]) >= (2, 1)]
    first_50 = next((r["round"] for r in rs if r["high"] >= INTEREST_CAP), None)
    rolldowns = [{"round": r["round"], "from": r["high"], "to": r["low"], "spent": r["spent"], "level": r["level"]}
                 for r in rs if r["spent"] >= 20 and r["high"] - r["low"] >= 20]
    hoard = [r["round"] for r in rs if r["start"] >= 70]
    prev_hp = None
    bleed_rich = []   # rounds where you lost health while holding 50+ gold
    for r in rs:
        if prev_hp is not None and r["health"] is not None and r["health"] < prev_hp and r["start"] >= INTEREST_CAP:
            bleed_rich.append({"round": r["round"], "lost": round(prev_hp - r["health"]), "gold": r["start"]})
        if r["health"] is not None:
            prev_hp = r["health"]
    return {
        "rounds": rs,
        "level_at": {str(k): v for k, v in sorted(level_at.items())},
        "interest_earned": sum(interest),
        "interest_possible": 5 * len(interest),
        "first_50": first_50,
        "rolldowns": rolldowns,
        "hoard_rounds": hoard,
        "lost_hp_while_rich": bleed_rich,
        "total_spent": sum(r["spent"] for r in rs),
    }


def econ_points(econ: dict[str, Any]) -> list[tuple[str, str, str]]:
    """(kind, code, text) review points from analyse_econ."""
    pts: list[tuple[str, str, str]] = []
    earned, possible = econ["interest_earned"], econ["interest_possible"]
    if possible:
        share = earned / possible
        kind = "good" if share >= 0.6 else "bad" if share < 0.3 else "info"
        pts.append((kind, "interest", f"Earned {earned} gold from interest out of a possible {possible} "
                    f"({round(share * 100)}%)."))
    if econ["first_50"]:
        early = round_key(econ["first_50"]) <= (3, 2)
        pts.append(("good" if early else "info", "first_50", f"First reached 50 gold at {econ['first_50']}."))
    for lv in ("6", "7", "8", "9"):
        got = econ["level_at"].get(lv)
        std = STANDARD_LEVELS.get(int(lv))
        if got and std:
            gap = (round_key(got)[0] * 7 + round_key(got)[1]) - (round_key(std)[0] * 7 + round_key(std)[1])
            note = " (ahead of the standard curve)" if gap <= -2 else f" (standard curve: {std})" if gap >= 3 else ""
            pts.append(("info", f"level_{lv}", f"Level {lv} at {got}{note}."))
    for rd in econ["rolldowns"]:
        pts.append(("info", "rolldown", f"Rolled down at {rd['round']}: {rd['from']} → {rd['to']} gold"
                    + (f" at level {rd['level']}." if rd["level"] else ".")))
    if econ["lost_hp_while_rich"]:
        lost = sum(x["lost"] for x in econ["lost_hp_while_rich"])
        rnds = ", ".join(x["round"] for x in econ["lost_hp_while_rich"][:5])
        pts.append(("bad" if lost >= 25 else "info", "bled_rich", f"Lost {lost} HP while sitting on 50+ gold "
                    f"({rnds}): that gold could have bought a stronger board."))
    if len(econ["hoard_rounds"]) >= 3:
        pts.append(("bad", "hoarded", f"Started {len(econ['hoard_rounds'])} rounds above 70 gold: past 50, "
                    "extra gold earns no interest."))
    return pts


def augment_choices(offers: list[dict[str, Any]], picked: list[str], aug_stats: dict[str, Any],
                    names: dict[str, str], line_id: str | None, min_games: int = 8) -> list[dict[str, Any]]:
    """For each augment pick: what was on offer, and how the pick compares with the alternatives."""
    stages = ("2-1", "3-2", "4-2")
    out = []
    for i, api in enumerate(picked):
        stage = stages[i] if i < len(stages) else None
        offer = offers[i] if i < len(offers) else None
        if offer:   # prefer the offer seen at the matching round, if the order slipped
            offer = next((o for o in offers if o.get("round") == stage), offer)
        seen = sorted({a for slot in (offer or {}).get("slots", []) for a in slot})
        if api not in seen and seen:
            # The pick isn't among what was read: the read is unreliable for this pick.
            seen = sorted(set(seen) | {api})

        def stat(a: str) -> dict[str, Any] | None:
            st = aug_stats.get(a) or {}
            at = (st.get("stages") or {}).get(stage or "")
            ref = at if at and at["games"] >= min_games else (st if st.get("games", 0) >= min_games else None)
            if not ref:
                return None
            line = next((x for x in st.get("best_lines", []) if x["comp"] == line_id and x["games"] >= min_games), None)
            return {"avg_placement": ref["avg_placement"], "games": ref["games"],
                    "with_line": line["avg_placement"] if line else None}

        options = [{"augment": a, "name": names.get(a, a), "picked": a == api, "stats": stat(a)} for a in seen]
        entry = {"stage": stage, "picked": api, "picked_name": names.get(api, api), "options": options,
                 "rerolled": bool(offer) and any(len(s) > 1 for s in offer.get("slots", []))}
        mine = next((o["stats"] for o in options if o["picked"]), None)
        alts = [o for o in options if not o["picked"] and o["stats"]]
        if mine and alts:
            best = min(alts, key=lambda o: o["stats"]["avg_placement"])
            diff = mine["avg_placement"] - best["stats"]["avg_placement"]
            entry["verdict"] = "better_option" if diff >= 0.3 else "best_option" if diff <= 0 else "close"
            entry["best_alternative"] = {"name": best["name"], **best["stats"]}
        out.append(entry)
    return out


def augment_points(choices: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
    pts = []
    for c in choices:
        if "verdict" not in c:
            continue
        mine = next(o for o in c["options"] if o["picked"])
        alt = c["best_alternative"]
        others = ", ".join(f"{o['name']} ({o['stats']['avg_placement']:.2f})" for o in c["options"]
                           if not o["picked"] and o["stats"])
        if c["verdict"] == "better_option":
            pts.append(("bad", "augment_choice", f"{c['stage']}: took {c['picked_name']} ({mine['stats']['avg_placement']:.2f}) "
                        f"over {alt['name']} ({alt['avg_placement']:.2f}). Options were: {others}."))
        elif c["verdict"] == "best_option":
            pts.append(("good", "augment_choice", f"{c['stage']}: {c['picked_name']} was the best of your options "
                        f"({mine['stats']['avg_placement']:.2f} vs {others})."))
        else:
            pts.append(("info", "augment_choice", f"{c['stage']}: {c['picked_name']} ({mine['stats']['avg_placement']:.2f}) "
                        f"was close to the alternatives ({others})."))
    return pts
