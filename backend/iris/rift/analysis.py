"""The Summoner's Rift post-game review, computed from Riot's match and match timeline.

The timeline holds every player's position, gold, XP and CS once a minute, plus every event
(kills with positions, objectives, buildings, wards, item purchases). Anything that depends on a
position between those snapshots is an estimate and is labelled so. When IRIS recorded the game
on your PC, the recording (your gold and whether you were dead, every few seconds) sharpens the
gold-related findings.

Five graded sections: deaths, laning, map & objectives, vision, economy & build.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from .mapzones import (
    BARON_PIT,
    DRAGON_PIT,
    LANE_OF_POSITION,
    TIMELINE_LANE,
    describe,
    dist,
    side_of,
    zone,
)

QUEUES = {400: "Draft Pick", 420: "Ranked Solo/Duo", 430: "Blind Pick", 440: "Ranked Flex", 490: "Quickplay",
          480: "Swiftplay", 700: "Clash", 450: "ARAM", 1700: "Arena", 900: "URF", 0: "Custom"}
ROLE_NAMES = {"TOP": "Top", "JUNGLE": "Jungle", "MIDDLE": "Mid", "BOTTOM": "Bot", "UTILITY": "Support"}
SUMMONERS_RIFT = 11

# Rough reference points for high-elo solo queue, used only to say "high" or "low". They are not
# from a data set; the review says so.
CS10_TARGET = {"TOP": 75, "MIDDLE": 80, "BOTTOM": 80, "JUNGLE": 60}
VISION_PER_MIN = {"UTILITY": 2.3, "JUNGLE": 1.4, "TOP": 0.8, "MIDDLE": 0.9, "BOTTOM": 0.8}
KP_RANGE = {"TOP": (0.35, 0.55), "JUNGLE": (0.5, 0.7), "MIDDLE": (0.45, 0.65), "BOTTOM": (0.45, 0.65),
            "UTILITY": (0.5, 0.7)}
# Base death timer (seconds) by champion level; real timers also grow late in the game.
DEATH_TIMER = [10, 10, 12, 12, 14, 16, 20, 25, 28, 32.5, 35, 37.5, 40, 42.5, 45, 47.5, 50, 52.5]
MONSTERS = {"DRAGON": "Dragon", "BARON_NASHOR": "Baron", "RIFTHERALD": "Rift Herald", "HORDE": "Void Grub",
            "ATAKHAN": "Atakhan"}
DRAGON_KINDS = {"FIRE_DRAGON": "Infernal Drake", "WATER_DRAGON": "Ocean Drake", "EARTH_DRAGON": "Mountain Drake",
                "AIR_DRAGON": "Cloud Drake", "HEXTECH_DRAGON": "Hextech Drake", "CHEMTECH_DRAGON": "Chemtech Drake",
                "ELDER_DRAGON": "Elder Dragon"}
LANING_END = 14 * 60_000
NEAR = 3500          # map units: "near" an objective
RICH = 1300          # gold: enough for a component or two; dying or idling with it is a lost back
IDLE_RICH = 1500


def mmss(ms: float) -> str:
    s = int(ms // 1000)
    return f"{s // 60}:{s % 60:02d}"


def _pt(kind: str, code: str, text: str, **extra: Any) -> dict[str, Any]:
    return {"kind": kind, "code": code, "text": text, **extra}


def _grade(points: list[dict[str, Any]]) -> str:
    good = sum(p["kind"] == "good" for p in points)
    bad = sum(p["kind"] == "bad" for p in points)
    if not good and not bad:
        return "neutral"
    if bad >= good + 2 or (bad and not good):
        return "bad"
    if good >= bad + 2 or (good and not bad):
        return "good"
    return "mixed"


class Game:
    """Indexes one match + timeline around the reviewed player."""

    def __init__(self, match: dict[str, Any], timeline: dict[str, Any] | None, puuid: str,
                 static: dict[str, Any] | None = None, recording: dict[str, Any] | None = None):
        self.match, self.info = match, match["info"]
        self.static = static or {}
        self.parts = self.info["participants"]
        me = next((p for p in self.parts if p.get("puuid") == puuid), None)
        if me is None:
            raise ValueError("That player isn't in this game.")
        self.me = me
        self.pid = me["participantId"]
        self.team = me["teamId"]
        self.role = me.get("teamPosition") or me.get("individualPosition") or ""
        self.by_pid = {p["participantId"]: p for p in self.parts}
        self.allies = [p["participantId"] for p in self.parts if p["teamId"] == self.team and p is not me]
        self.enemies = [p["participantId"] for p in self.parts if p["teamId"] != self.team]
        self.opp = next((p for p in self.parts if p["teamId"] != self.team and self.role
                         and p.get("teamPosition") == self.role), None)
        self.duration_ms = (self.info.get("gameDuration") or 0) * 1000
        if self.duration_ms > 10 ** 7:   # very old games reported milliseconds
            self.duration_ms //= 1000
        tl = (timeline or {}).get("info") or {}
        self.frames = tl.get("frames") or []
        self.events = sorted((e for f in self.frames for e in f.get("events") or []), key=lambda e: e.get("timestamp", 0))
        if self.frames and not self.duration_ms:
            self.duration_ms = self.frames[-1].get("timestamp", 0)
        self.rec = recording or {}
        self.snaps = sorted((s for s in self.rec.get("snapshots") or [] if s.get("game_time") is not None),
                            key=lambda s: s["game_time"])
        self.has_timeline = bool(self.frames)

    # --- names

    def champ(self, pid: int | None) -> str:
        p = self.by_pid.get(pid or -1)
        if not p:
            return "a minion or tower"
        cid = p.get("championName") or ""
        return self.static.get("champions", {}).get(cid, cid)

    def item_name(self, iid: int | str) -> str:
        it = self.static.get("items", {}).get(str(iid))
        return it["name"] if it else f"item {iid}"

    # --- per-minute frames

    def pframe(self, minute: int, pid: int | None = None) -> dict[str, Any] | None:
        if not self.frames:
            return None
        f = self.frames[max(0, min(minute, len(self.frames) - 1))]
        return (f.get("participantFrames") or {}).get(str(pid or self.pid))

    def position(self, t: float, pid: int | None = None) -> tuple[float, float] | None:
        """Estimated position at time t (linear between the minute snapshots)."""
        if not self.frames:
            return None
        m = t / 60_000
        a, b = int(m), min(int(m) + 1, len(self.frames) - 1)
        pa, pb = self.pframe(a, pid), self.pframe(b, pid)
        if not pa or not pa.get("position"):
            return None
        if not pb or not pb.get("position") or a == b:
            return pa["position"]["x"], pa["position"]["y"]
        k = m - a
        return (pa["position"]["x"] * (1 - k) + pb["position"]["x"] * k,
                pa["position"]["y"] * (1 - k) + pb["position"]["y"] * k)

    def gold_held(self, t: float) -> tuple[int | None, str]:
        """Unspent gold just before time t: from the recording when there is one (a few seconds
        apart), else from the last minute snapshot."""
        if self.snaps:
            before = [s for s in self.snaps if s["game_time"] * 1000 <= t and s.get("gold") is not None]
            if before and t - before[-1]["game_time"] * 1000 <= 20_000:
                return int(before[-1]["gold"]), "recorded"
        f = self.pframe(int(t // 60_000))
        return (f.get("currentGold") if f else None), "minute snapshot"

    def level_at(self, t: float, pid: int | None = None) -> int:
        f = self.pframe(int(t // 60_000), pid)
        return (f or {}).get("level") or 1

    # --- deaths

    def my_deaths(self) -> list[dict[str, Any]]:
        return [e for e in self.events if e.get("type") == "CHAMPION_KILL" and e.get("victimId") == self.pid]

    def dead_windows(self) -> list[tuple[float, float]]:
        """When the player was dead. From the recording if possible, else estimated from death times
        and levels, scaled so the total matches Riot's 'time spent dead'."""
        rec = [(s["game_time"] * 1000, bool(s.get("dead"))) for s in self.snaps if "dead" in s]
        if rec and any(d for _, d in rec):
            out, start = [], None
            for t, dead in rec:
                if dead and start is None:
                    start = t
                elif not dead and start is not None:
                    out.append((start, t))
                    start = None
            if start is not None:
                out.append((start, rec[-1][0]))
            return out
        deaths = self.my_deaths()
        if not deaths:
            return []
        raw = []
        for e in deaths:
            t = e["timestamp"]
            base = DEATH_TIMER[min(17, self.level_at(t) - 1)]
            minutes = t / 60_000
            raw.append(base * (1 + max(0.0, minutes - 15) * 0.02))
        total = self.me.get("totalTimeSpentDead") or sum(raw)
        k = total / sum(raw) if sum(raw) else 1
        return [(e["timestamp"], e["timestamp"] + r * k * 1000) for e, r in zip(deaths, raw)]

    def dead_at(self, t: float, grace: float = 0) -> bool:
        """Dead at t (grace: or just respawned, still on the way back from the fountain)."""
        return any(a <= t <= b + grace for a, b in self.dead_windows())


# ------------------------------------------------------------------ sections

def objective_events(g: Game) -> list[dict[str, Any]]:
    out = []
    for e in g.events:
        if e.get("type") != "ELITE_MONSTER_KILL":
            continue
        t = e["timestamp"]
        kind = e.get("monsterType", "")
        name = DRAGON_KINDS.get(e.get("monsterSubType", ""), MONSTERS.get(kind, kind.title()))
        team = e.get("killerTeamId") or (g.by_pid.get(e.get("killerId") or -1) or {}).get("teamId")
        pos = e.get("position")
        where = (pos["x"], pos["y"]) if pos else (DRAGON_PIT if kind == "DRAGON" else BARON_PIT)
        me = g.position(t)
        d = dist(me, where) if me else None
        involved = g.pid == e.get("killerId") or g.pid in (e.get("assistingParticipantIds") or [])
        status = ("involved" if involved else "dead" if g.dead_at(t, grace=15_000) else
                  "near" if d is not None and d <= NEAR else "far" if d is not None else "unknown")
        out.append({"t": t, "time": mmss(t), "name": name, "kind": kind, "ours": team == g.team,
                    "you": status, "distance": round(d) if d is not None else None})
    return out


def deaths_section(g: Game) -> dict[str, Any]:
    objectives = objective_events(g)
    windows = g.dead_windows()
    deaths = []
    for i, e in enumerate(g.my_deaths()):
        t = e["timestamp"]
        pos = e.get("position") or {}
        x, y = pos.get("x"), pos.get("y")
        z = zone(x, y) if x is not None else None
        enemies = 1 + len([p for p in e.get("assistingParticipantIds") or [] if p in g.enemies])
        allies_near = None
        if x is not None and g.frames:
            near = 0
            for a in g.allies:
                ap = g.position(t, a)
                if ap and dist(ap, (x, y)) <= 2500:
                    near += 1
            allies_near = near
        respawn = windows[i][1] if i < len(windows) else t + 30_000
        lost = [o for o in objectives if not o["ours"] and t <= o["t"] <= respawn + 15_000]
        lost += [{"t": b["timestamp"], "time": mmss(b["timestamp"]),
                  "name": ("Inhibitor" if b.get("buildingType") == "INHIBITOR_BUILDING" else "Tower")
                  + (f" ({TIMELINE_LANE.get(b.get('laneType'), '').title()})" if b.get("laneType") else "")}
                 for b in g.events if b.get("type") == "BUILDING_KILL" and b.get("teamId") == g.team
                 and t <= b["timestamp"] <= respawn + 15_000]
        gold, gold_src = g.gold_held(t)
        tags = []
        if enemies >= 3 or (allies_near is not None and enemies >= allies_near + 3):
            tags.append("outnumbered")
        if enemies == 1:
            tags.append("solo")
        if z == f"jungle_{'red' if g.team == 100 else 'blue'}":
            tags.append("enemy_jungle")
        if allies_near == 0 and enemies >= 2:
            tags.append("isolated")
        if lost:
            tags.append("objective_lost")
        if gold is not None and gold >= RICH:
            tags.append("holding_gold")
        if (e.get("shutdownBounty") or 0) > 0:
            tags.append("shutdown")
        if t >= 25 * 60_000:
            tags.append("late")
        cost = 1 + 0.5 * (t >= 25 * 60_000) + len(lost) + 0.5 * ((e.get("shutdownBounty") or 0) > 0)
        deaths.append({"t": t, "time": mmss(t), "x": x, "y": y, "zone": z,
                       "where": describe(z, g.team) if z else None, "killer": g.champ(e.get("killerId")),
                       "enemies": enemies, "allies_near": allies_near, "gold_held": gold, "gold_source": gold_src,
                       "shutdown": e.get("shutdownBounty") or 0, "dead_for": round((respawn - t) / 1000),
                       "lost": [{"time": o["time"], "name": o["name"]} for o in sorted(lost, key=lambda o: o["t"])],
                       "tags": tags, "cost": cost})
    kills = [{"t": e["timestamp"], "time": mmss(e["timestamp"]), "x": (e.get("position") or {}).get("x"),
              "y": (e.get("position") or {}).get("y"), "victim": g.champ(e.get("victimId")),
              "assist": e.get("killerId") != g.pid}
             for e in g.events if e.get("type") == "CHAMPION_KILL"
             and (e.get("killerId") == g.pid or g.pid in (e.get("assistingParticipantIds") or []))]

    pts = []
    n = len(deaths)
    minutes = g.duration_ms / 60_000 if g.duration_ms else 0
    tagc = Counter(tag for d in deaths for tag in d["tags"])
    if n == 0:
        pts.append(_pt("good", "no_deaths", "You didn't die once."))
    elif minutes and n / minutes <= 0.15:
        pts.append(_pt("good", "few_deaths", f"Only {n} deaths in {minutes:.0f} minutes."))
    if tagc["objective_lost"]:
        lost_names = [o["name"] for d in deaths for o in d["lost"]]
        pts.append(_pt("bad", "death_before_objective",
                       f"{tagc['objective_lost']} of your deaths handed the enemy an objective while you were dead "
                       f"({', '.join(lost_names[:5])}{'…' if len(lost_names) > 5 else ''})."))
    if tagc["enemy_jungle"] >= 2:
        pts.append(_pt("bad", "dies_in_enemy_jungle", f"{tagc['enemy_jungle']} deaths in the enemy jungle."))
    if tagc["isolated"] >= 2:
        pts.append(_pt("bad", "caught_alone",
                       f"{tagc['isolated']} deaths with no teammate within ~2500 units (estimated from the minute "
                       "snapshots): caught alone."))
    if tagc["holding_gold"] >= 2:
        pts.append(_pt("bad", "died_with_gold",
                       f"{tagc['holding_gold']} deaths while holding {RICH}+ gold: a back you never got to spend."))
    if tagc["shutdown"]:
        total = sum(d["shutdown"] for d in deaths)
        pts.append(_pt("bad", "gave_shutdown", f"Gave up {total} gold in shutdown bounties."))
    late = [d for d in deaths if "late" in d["tags"]]
    if len(late) >= 2:
        pts.append(_pt("bad", "late_deaths", f"{len(late)} deaths after 25:00, when timers are long "
                                            f"({', '.join(d['time'] for d in late[:4])})."))
    early = [d for d in deaths if d["t"] < LANING_END]
    if len(early) >= 3:
        pts.append(_pt("bad", "early_deaths", f"{len(early)} deaths before 14:00."))
    dead_s = g.me.get("totalTimeSpentDead")
    if dead_s and minutes and dead_s / 60 / minutes >= 0.12:
        pts.append(_pt("bad", "time_dead", f"Dead for {dead_s // 60}:{dead_s % 60:02d} "
                                           f"({dead_s / 60 / minutes:.0%} of the game)."))
    worst = sorted(deaths, key=lambda d: -d["cost"])[:3]
    return {"key": "deaths", "title": "Deaths", "grade": _grade(pts), "points": pts, "deaths": deaths,
            "kills": kills, "worst": [d["t"] for d in worst if d["cost"] > 1]}


def laning_section(g: Game) -> dict[str, Any]:
    pts: list[dict[str, Any]] = []
    role = g.role
    out: dict[str, Any] = {"key": "laning", "title": "Laning", "role": ROLE_NAMES.get(role, role or "?")}
    if not g.has_timeline:
        out.update(grade="neutral", points=[_pt("info", "no_timeline", "No timeline for this game.")])
        return out

    def cs(f: dict[str, Any] | None) -> int:
        return ((f or {}).get("minionsKilled") or 0) + ((f or {}).get("jungleMinionsKilled") or 0)

    me10, me15 = g.pframe(10), g.pframe(15)
    out["at"] = {}
    for m, f in ((10, me10), (15, me15)):
        if f and len(g.frames) > m:
            row = {"cs": cs(f), "gold": f.get("totalGold"), "xp": f.get("xp"), "level": f.get("level")}
            if g.opp:
                o = g.pframe(m, g.opp["participantId"])
                row["opp"] = {"cs": cs(o), "gold": (o or {}).get("totalGold"), "xp": (o or {}).get("xp"),
                              "level": (o or {}).get("level")}
            out["at"][str(m)] = row
    if g.opp:
        out["opponent"] = {"champion": g.champ(g.opp["participantId"]), "name": g.opp.get("riotIdGameName")}
        series = []
        for m in range(1, len(g.frames)):
            a, b = g.pframe(m), g.pframe(m, g.opp["participantId"])
            if a and b:
                series.append({"min": m, "gold": (a.get("totalGold") or 0) - (b.get("totalGold") or 0),
                               "cs": cs(a) - cs(b), "xp": (a.get("xp") or 0) - (b.get("xp") or 0)})
        out["diff"] = series
    at10, at15 = out["at"].get("10"), out["at"].get("15")
    if at10 and role in CS10_TARGET:
        target = CS10_TARGET[role]
        what = "jungle camps and minions" if role == "JUNGLE" else "minions"
        if at10["cs"] >= target:
            pts.append(_pt("good", "cs10", f"{at10['cs']} CS at 10:00 ({what}); about {target} is a strong pace."))
        elif at10["cs"] < target - 15:
            pts.append(_pt("bad", "cs10", f"{at10['cs']} CS at 10:00; high-elo {ROLE_NAMES[role].lower()}s are "
                                          f"usually near {target}."))
    if at10 and at10.get("opp") and role != "UTILITY":
        d = at10["cs"] - at10["opp"]["cs"]
        if d >= 12:
            pts.append(_pt("good", "cs_lead", f"+{d} CS on {out['opponent']['champion']} at 10:00."))
        elif d <= -12:
            pts.append(_pt("bad", "cs_deficit", f"{d} CS against {out['opponent']['champion']} at 10:00."))
    if at15 and at15.get("opp") and at15["gold"] is not None and at15["opp"]["gold"] is not None:
        d = at15["gold"] - at15["opp"]["gold"]
        lvl = (at15.get("level") or 0) - (at15["opp"].get("level") or 0)
        if d >= 800:
            pts.append(_pt("good", "gold_lead", f"+{d} gold on {out['opponent']['champion']} at 15:00"
                                                + (f", {lvl:+d} level{'s' if abs(lvl) > 1 else ''}" if lvl else "") + "."))
        elif d <= -800:
            pts.append(_pt("bad", "gold_deficit", f"{d} gold against {out['opponent']['champion']} at 15:00"
                                                  + (f", {lvl:+d} level{'s' if abs(lvl) > 1 else ''}" if lvl else "") + "."))
    early_deaths = [e for e in g.my_deaths() if e["timestamp"] < LANING_END]
    early_kills = [e for e in g.events if e.get("type") == "CHAMPION_KILL" and e["timestamp"] < LANING_END
                   and (e.get("killerId") == g.pid or g.pid in (e.get("assistingParticipantIds") or []))]
    out["early"] = {"kills_or_assists": len(early_kills), "deaths": len(early_deaths)}
    if g.opp:
        oid = g.opp["participantId"]
        solo_lost = sum(1 for e in early_deaths if e.get("killerId") == oid and not e.get("assistingParticipantIds"))
        solo_won = sum(1 for e in early_kills if e.get("killerId") == g.pid and e.get("victimId") == oid
                       and not e.get("assistingParticipantIds"))
        out["early"].update(solo_kills=solo_won, solo_deaths=solo_lost)
        if solo_lost >= 2:
            pts.append(_pt("bad", "lost_1v1s", f"{out['opponent']['champion']} solo-killed you {solo_lost} times "
                                               "before 14:00."))
        if solo_won >= 2:
            pts.append(_pt("good", "won_1v1s", f"Solo-killed {out['opponent']['champion']} {solo_won} times in lane."))
    if role == "JUNGLE":
        if len(early_kills) >= 5:
            pts.append(_pt("good", "early_pressure", f"Involved in {len(early_kills)} kills before 14:00."))
        elif len(early_kills) <= 1:
            pts.append(_pt("bad", "no_early_pressure", f"Only {len(early_kills)} kill involvement before 14:00."))
    lane = LANE_OF_POSITION.get(role)
    if lane:
        plates = [e for e in g.events if e.get("type") == "TURRET_PLATE_DESTROYED"
                  and TIMELINE_LANE.get(e.get("laneType")) == lane]
        taken = sum(1 for e in plates if e.get("teamId") != g.team)
        lost = sum(1 for e in plates if e.get("teamId") == g.team)
        out["plates"] = {"taken": taken, "lost": lost}
        if taken - lost >= 3:
            pts.append(_pt("good", "plates", f"Your lane took {taken} tower plates and lost {lost}."))
        elif lost - taken >= 3:
            pts.append(_pt("bad", "plates", f"Your lane lost {lost} tower plates and took {taken}."))
        if role != "JUNGLE":
            away = 0
            for m in range(3, min(14, len(g.frames))):
                f = g.pframe(m)
                if f and f.get("position"):
                    z = zone(f["position"]["x"], f["position"]["y"])
                    if z != lane and not z.startswith("base"):
                        away += 1
            out["minutes_away_from_lane"] = away
            if away >= 5:
                pts.append(_pt("info", "roaming", f"Away from your lane in {away} of the minute snapshots between "
                                                  "3:00 and 14:00 (roams, river or jungle)."))
    out.update(grade=_grade(pts), points=pts)
    return out


def map_section(g: Game) -> dict[str, Any]:
    pts: list[dict[str, Any]] = []
    objectives = objective_events(g)
    ours = [o for o in objectives if o["ours"]]
    theirs = [o for o in objectives if not o["ours"]]
    present = [o for o in ours if o["you"] in ("involved", "near")]
    far_for_enemy = [o for o in theirs if o["you"] == "far"]
    big = ("Baron", "Elder Dragon", "Atakhan")
    if ours:
        there = f"you were there for {len(present)}" if present else "you were at none of them"
        txt = f"Your team took {len(ours)} of {len(objectives)} epic monsters; {there}."
        pts.append(_pt("good" if len(present) >= max(1, len(ours) * 0.6) else "info", "objectives_present", txt))
    if len(far_for_enemy) >= 2:
        pts.append(_pt("bad", "far_from_objectives",
                       f"The enemy took {len(far_for_enemy)} objectives while you were alive and far away "
                       f"({', '.join(o['time'] + ' ' + o['name'] for o in far_for_enemy[:4])})."))
    for o in theirs:
        if o["name"] in big and o["you"] == "far":
            pts.append(_pt("bad", "missed_big_objective", f"Enemy {o['name']} at {o['time']} while you were "
                                                          f"~{o['distance']} units away."))
    kp = (g.me.get("challenges") or {}).get("killParticipation")
    if kp is None:
        team_kills = sum(p.get("kills", 0) for p in g.parts if p["teamId"] == g.team)
        kp = (g.me.get("kills", 0) + g.me.get("assists", 0)) / team_kills if team_kills else None
    lo, hi = KP_RANGE.get(g.role, (0.45, 0.65))
    if kp is not None:
        if kp >= hi:
            pts.append(_pt("good", "kill_participation", f"{kp:.0%} kill participation."))
        elif kp < lo:
            pts.append(_pt("bad", "kill_participation", f"{kp:.0%} kill participation (low for your role)."))
    towers_lost = [e for e in g.events if e.get("type") == "BUILDING_KILL" and e.get("teamId") == g.team]
    towers_won = [e for e in g.events if e.get("type") == "BUILDING_KILL" and e.get("teamId") != g.team]
    phases = {"early (0-14)": (0, 14), "mid (14-25)": (14, 25), "late (25+)": (25, 999)}
    presence = {}
    for name, (a, b) in phases.items():
        c: Counter = Counter()
        for m in range(a, min(b, len(g.frames))):
            f = g.pframe(m)
            if f and f.get("position") and not g.dead_at(m * 60_000):
                c[describe(zone(f["position"]["x"], f["position"]["y"]), g.team)] += 1
        if c:
            total = sum(c.values())
            presence[name] = [{"where": k, "share": round(v / total, 2)} for k, v in c.most_common()]
    side_mid = [(m, z) for m in range(14, len(g.frames)) for f in [g.pframe(m)] if f and f.get("position")
                for z in [zone(f["position"]["x"], f["position"]["y"])]]
    if g.role in ("BOTTOM", "MIDDLE", "UTILITY", "JUNGLE"):
        alone_side = sum(1 for m, z in side_mid if z in ("top", "bot")
                         and side_of(*_xy(g.pframe(m))) != g.team and z != LANE_OF_POSITION.get(g.role))
        if alone_side >= 4:
            pts.append(_pt("info", "side_lane_time", f"Spent {alone_side} minute snapshots after 14:00 in the enemy "
                                                     "half of a side lane that isn't yours."))
    return {"key": "map", "title": "Map & objectives", "grade": _grade(pts), "points": pts,
            "objectives": objectives, "presence": presence, "kill_participation": kp,
            "towers": {"taken": len(towers_won), "lost": len(towers_lost)}}


def _xy(f: dict[str, Any] | None) -> tuple[float, float]:
    p = (f or {}).get("position") or {"x": 0, "y": 0}
    return p["x"], p["y"]


def vision_section(g: Game) -> dict[str, Any]:
    pts: list[dict[str, Any]] = []
    minutes = max(1.0, g.duration_ms / 60_000)
    vs = g.me.get("visionScore") or 0
    per_min = vs / minutes
    target = VISION_PER_MIN.get(g.role, 0.9)
    bought = g.me.get("visionWardsBoughtInGame") or 0
    wards = [e for e in g.events if e.get("type") == "WARD_PLACED" and e.get("creatorId") == g.pid
             and e.get("wardType") not in ("UNDEFINED", "TEEMO_MUSHROOM")]
    by_phase = {"0-14": 0, "14-25": 0, "25+": 0}
    for e in wards:
        m = e["timestamp"] / 60_000
        by_phase["0-14" if m < 14 else "14-25" if m < 25 else "25+"] += 1
    opp_vs = g.opp.get("visionScore") if g.opp else None
    if per_min >= target * 1.15:
        pts.append(_pt("good", "vision_score", f"Vision score {vs} ({per_min:.1f}/min), high for your role."))
    elif per_min < target * 0.7:
        pts.append(_pt("bad", "vision_score", f"Vision score {vs} ({per_min:.1f}/min); around {target}/min is normal "
                                              "for your role at high elo."))
    if minutes >= 20 and bought == 0:
        pts.append(_pt("bad", "no_control_wards", f"No Control Wards bought in {minutes:.0f} minutes."))
    elif bought >= (5 if g.role == "UTILITY" else 3):
        pts.append(_pt("good", "control_wards", f"Bought {bought} Control Wards."))
    if opp_vs is not None and vs - opp_vs >= 15:
        pts.append(_pt("good", "vision_vs_opponent", f"{vs - opp_vs} more vision score than your lane opponent."))
    elif opp_vs is not None and opp_vs - vs >= 15:
        pts.append(_pt("bad", "vision_vs_opponent", f"{opp_vs - vs} less vision score than your lane opponent."))
    if minutes >= 25 and by_phase["14-25"] + by_phase["25+"] <= 3 and g.role != "UTILITY" and wards:
        late = by_phase["14-25"] + by_phase["25+"]
        head = f"Only {late} ward{'s' if late != 1 else ''}" if late else "No wards"
        pts.append(_pt("bad", "stopped_warding", f"{head} placed after 14:00, when objectives decide the game."))
    return {"key": "vision", "title": "Vision", "grade": _grade(pts), "points": pts,
            "vision_score": vs, "per_min": round(per_min, 2), "wards_placed": g.me.get("wardsPlaced"),
            "wards_killed": g.me.get("wardsKilled"), "control_wards_bought": bought, "wards_by_phase": by_phase}


def economy_section(g: Game) -> dict[str, Any]:
    pts: list[dict[str, Any]] = []
    minutes = max(1.0, g.duration_ms / 60_000)
    items = g.static.get("items", {})
    bought: list[dict[str, Any]] = []
    for e in g.events:
        if e.get("participantId") != g.pid:
            continue
        if e.get("type") == "ITEM_PURCHASED":
            it = items.get(str(e.get("itemId")))
            if it and it.get("completed"):
                bought.append({"t": e["timestamp"], "time": mmss(e["timestamp"]), "id": e.get("itemId"),
                               "name": it["name"], "boots": it.get("boots", False)})
        elif e.get("type") == "ITEM_UNDO" and bought and bought[-1]["id"] == e.get("beforeId"):
            bought.pop()
    legendary = [b for b in bought if not b["boots"]]
    out: dict[str, Any] = {"key": "economy", "title": "Economy & build", "completed_items": bought}
    if legendary and g.role != "UTILITY":
        first = legendary[0]
        if first["t"] <= 12 * 60_000:
            pts.append(_pt("good", "first_item", f"First completed item ({first['name']}) at {first['time']}."))
        elif first["t"] >= 16 * 60_000:
            pts.append(_pt("bad", "first_item", f"First completed item ({first['name']}) only at {first['time']}."))
    # Sitting on gold: snapshots (recorded every few seconds, or the minute frames) with 1500+ gold while alive.
    idle = []
    if g.snaps:
        samples = [(s["game_time"] * 1000, s.get("gold")) for s in g.snaps if s.get("gold") is not None and not s.get("dead")]
        step = 60_000 if len(samples) < 2 else max(1000, min(60_000, (samples[-1][0] - samples[0][0]) / max(1, len(samples) - 1)))
    else:
        samples = [(m * 60_000, (g.pframe(m) or {}).get("currentGold")) for m in range(2, len(g.frames))]
        samples = [(t, v) for t, v in samples if v is not None and not g.dead_at(t)]
        step = 60_000
    full_build = legendary[5]["t"] if len(legendary) >= 6 else float("inf")
    run = []
    for t, v in samples:
        if v >= IDLE_RICH and t < full_build:
            run.append(t)
        else:
            if run and run[-1] - run[0] + step >= 90_000:
                idle.append((run[0], run[-1] + step))
            run = []
    if run and run[-1] - run[0] + step >= 90_000:
        idle.append((run[0], run[-1] + step))
    out["idle_gold"] = [{"from": mmss(a), "to": mmss(b), "seconds": round((b - a) / 1000)} for a, b in idle]
    if idle:
        total = sum(b - a for a, b in idle) / 1000
        pts.append(_pt("bad", "sat_on_gold", f"Walked around with {IDLE_RICH}+ unspent gold for about "
                                             f"{total / 60:.1f} min ({', '.join(f'{mmss(a)}-{mmss(b)}' for a, b in idle[:3])})."))
    team = [p for p in g.parts if p["teamId"] == g.team]
    dmg = g.me.get("totalDamageDealtToChampions") or 0
    team_dmg = sum(p.get("totalDamageDealtToChampions") or 0 for p in team) or 1
    gold = g.me.get("goldEarned") or 0
    team_gold = sum(p.get("goldEarned") or 0 for p in team) or 1
    share_dmg, share_gold = dmg / team_dmg, gold / team_gold
    out.update(gold_per_min=round(gold / minutes), damage_share=round(share_dmg, 3), gold_share=round(share_gold, 3),
               cs_per_min=round(((g.me.get("totalMinionsKilled") or 0) + (g.me.get("neutralMinionsKilled") or 0)) / minutes, 1),
               final_items=[g.item_name(g.me.get(f"item{i}")) for i in range(7) if g.me.get(f"item{i}")])
    if g.role != "UTILITY" and share_gold:
        eff = share_dmg / share_gold
        out["damage_per_gold_vs_team"] = round(eff, 2)
        if g.role not in ("JUNGLE",) and share_dmg >= 0.3:
            pts.append(_pt("good", "damage_share", f"{share_dmg:.0%} of your team's damage to champions."))
        elif g.role in ("MIDDLE", "BOTTOM") and share_dmg < 0.2:
            pts.append(_pt("bad", "damage_share", f"Only {share_dmg:.0%} of your team's damage as a "
                                                  f"{ROLE_NAMES[g.role].lower()} laner."))
    if g.role in CS10_TARGET and g.role != "JUNGLE":
        cspm = out["cs_per_min"]
        if cspm >= 8.5:
            pts.append(_pt("good", "cs_per_min", f"{cspm} CS per minute over the game."))
        elif cspm < 6.5:
            pts.append(_pt("bad", "cs_per_min", f"{cspm} CS per minute over the game; farming between fights is "
                                                "where most of a laner's gold comes from."))
    out.update(grade=_grade(pts), points=pts)
    return out


# ------------------------------------------------------------------ the review

def review_rift_game(match: dict[str, Any], timeline: dict[str, Any] | None, puuid: str,
                     static: dict[str, Any] | None = None, recording: dict[str, Any] | None = None) -> dict[str, Any]:
    g = Game(match, timeline, puuid, static, recording)
    info, me = g.info, g.me
    minutes = max(1.0, g.duration_ms / 60_000)
    sections = [deaths_section(g), laning_section(g), map_section(g), vision_section(g), economy_section(g)]
    cs = (me.get("totalMinionsKilled") or 0) + (me.get("neutralMinionsKilled") or 0)

    def player(p: dict[str, Any]) -> dict[str, Any]:
        return {"you": p is me, "team": p["teamId"], "champion": p.get("championName"),
                "champion_name": g.champ(p["participantId"]), "name": p.get("riotIdGameName") or p.get("summonerName"),
                "role": ROLE_NAMES.get(p.get("teamPosition") or "", ""), "kills": p.get("kills", 0),
                "deaths": p.get("deaths", 0), "assists": p.get("assists", 0),
                "cs": (p.get("totalMinionsKilled") or 0) + (p.get("neutralMinionsKilled") or 0),
                "gold": p.get("goldEarned"), "damage": p.get("totalDamageDealtToChampions"),
                "vision": p.get("visionScore"), "level": p.get("champLevel"),
                "items": [p.get(f"item{i}") for i in range(7) if p.get(f"item{i}")]}

    mistakes = []
    for d in sorted(sections[0]["deaths"], key=lambda d: -d["cost"])[:3]:
        if d["cost"] > 1:
            who = f"{d['enemies']} enem{'y' if d['enemies'] == 1 else 'ies'}"
            mistakes.append(f"Death at {d['time']} in {d['where']} ({who}) cost "
                            + ", ".join(o["name"] for o in d["lost"]) if d["lost"] else
                            f"Death at {d['time']} in {d['where']} ({who}: {', '.join(d['tags'])})")
    return {
        "game": "lol", "match_id": match["metadata"]["matchId"], "queue": QUEUES.get(info.get("queueId"), "Custom"),
        "queue_id": info.get("queueId"), "map_id": info.get("mapId"),
        "game_datetime": info.get("gameStartTimestamp") or info.get("gameCreation"),
        "duration": mmss(g.duration_ms), "duration_s": round(g.duration_ms / 1000),
        "patch": ".".join((info.get("gameVersion") or "").split(".")[:2]),
        "ddragon": g.static.get("version"),
        "win": bool(me.get("win")), "champion": me.get("championName"), "champion_name": g.champ(g.pid),
        "role": ROLE_NAMES.get(g.role, g.role or "?"),
        "kills": me.get("kills", 0), "deaths": me.get("deaths", 0), "assists": me.get("assists", 0),
        "cs": cs, "cs_per_min": round(cs / minutes, 1), "gold": me.get("goldEarned"),
        "damage": me.get("totalDamageDealtToChampions"), "vision": me.get("visionScore"),
        "level": me.get("champLevel"), "time_dead_s": me.get("totalTimeSpentDead"),
        "items": [me.get(f"item{i}") for i in range(7) if me.get(f"item{i}")],
        "sections": sections, "costliest": mistakes,
        "findings": [p for s in sections for p in s["points"]],
        "teams": [player(p) for p in sorted(g.parts, key=lambda p: (p["teamId"] != g.team, p["participantId"]))],
        "recorded": bool(g.snaps),
        "data_note": ("From Riot's match timeline: positions and gold are sampled once a minute, so anything "
                      "between snapshots (who was near a death, distance to an objective) is an estimate."
                      + (" Your gold and death timers come from IRIS's recording of this game." if g.snaps else "")
                      + " Benchmarks (CS at 10, vision per minute, kill participation) are rough high-elo "
                        "reference points, not a data set."),
    }


def rift_trends(reviews: list[dict[str, Any]]) -> dict[str, Any]:
    if not reviews:
        return {"games": 0}
    n = len(reviews)
    issues: Counter = Counter()
    tags: Counter = Counter()
    deaths = 0
    for r in reviews:
        issues.update({p["code"] for p in r["findings"] if p["kind"] == "bad"})
        for d in r["sections"][0]["deaths"]:
            tags.update(d["tags"])
            deaths += 1
    champs: dict[str, dict[str, Any]] = {}
    for r in reviews:
        c = champs.setdefault(r["champion_name"], {"champion": r["champion_name"], "id": r["champion"], "games": 0, "wins": 0})
        c["games"] += 1
        c["wins"] += r["win"]
    return {
        "games": n, "wins": sum(r["win"] for r in reviews), "win_rate": round(sum(r["win"] for r in reviews) / n, 3),
        "kda": round(sum(r["kills"] + r["assists"] for r in reviews) / max(1, sum(r["deaths"] for r in reviews)), 2),
        "deaths_per_game": round(deaths / n, 1),
        "cs_per_min": round(sum(r["cs_per_min"] for r in reviews) / n, 1),
        "vision_per_min": round(sum(r["sections"][3]["per_min"] for r in reviews) / n, 2),
        "recent": [{"win": r["win"], "champion": r["champion"]} for r in reviews[:10]],
        "recurring_issues": [{"issue": k, "games": v} for k, v in issues.most_common() if v >= 2][:6],
        "death_patterns": [{"tag": k, "share": round(v / deaths, 2)} for k, v in tags.most_common(5)] if deaths else [],
        "champions": sorted(champs.values(), key=lambda c: -c["games"])[:8],
    }
