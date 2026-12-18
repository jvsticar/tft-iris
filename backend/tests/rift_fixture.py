"""A made-up Summoner's Rift game in Riot's match-v5 + timeline format, for tests and UI previews.

Participant 3 (Ahri, mid, blue side) is "me". Story: even lane, dies in the enemy jungle at 12:30
holding 1600 gold and the enemy takes Dragon; dies again at 27:00 before Baron; sits on gold.
"""

from __future__ import annotations

import math

CHAMPS = [("Garen", "TOP"), ("LeeSin", "JUNGLE"), ("Ahri", "MIDDLE"), ("Jinx", "BOTTOM"), ("Thresh", "UTILITY"),
          ("Darius", "TOP"), ("Vi", "JUNGLE"), ("Zed", "MIDDLE"), ("Caitlyn", "BOTTOM"), ("Lulu", "UTILITY")]
LANE_POS = {"TOP": (1500, 11000), "JUNGLE": (4000, 8000), "MIDDLE": (6500, 6500), "BOTTOM": (11000, 1500),
            "UTILITY": (11000, 1800)}
ME = 3
MINUTES = 32


def _pos(pid: int, minute: int) -> dict[str, int]:
    champ, role = CHAMPS[pid - 1]
    x, y = LANE_POS[role]
    if pid > 5:   # red side mirrors
        x, y = 14800 - y if role in ("TOP", "BOTTOM", "UTILITY") else x + 1600, 14800 - x if role in ("TOP", "BOTTOM", "UTILITY") else y + 1600
    if pid == ME and minute in (12, 13):
        x, y = 10500, 7500      # wandering in the red jungle
    if pid == ME and minute >= 14:
        x, y = 13500, 9000      # side-laning bot on the enemy half late
    return {"x": int(x + 100 * math.sin(minute)), "y": int(y)}


def make_game(match_id: str = "NA1_9000000001", puuid: str = "me-puuid") -> tuple[dict, dict]:
    parts = []
    for i, (champ, role) in enumerate(CHAMPS, start=1):
        me = i == ME
        parts.append({
            "participantId": i, "puuid": puuid if me else f"p{i}", "teamId": 100 if i <= 5 else 200,
            "teamPosition": role, "championName": champ, "riotIdGameName": "Me" if me else f"Player{i}",
            "kills": 6 if me else 4, "deaths": 2 if me else 5, "assists": 8 if me else 6,
            "totalMinionsKilled": 230 if me else 150, "neutralMinionsKilled": 12 if me else 10,
            "goldEarned": 13500 if me else 11000, "totalDamageDealtToChampions": 28000 if me else 15000,
            "visionScore": 18 if me else 25, "wardsPlaced": 9, "wardsKilled": 2,
            "visionWardsBoughtInGame": 0 if me else 2, "win": i <= 5, "champLevel": 16,
            "totalTimeSpentDead": 70 if me else 120,
            "item0": 3089, "item1": 3020, "item2": 1058, "item3": 0, "item4": 0, "item5": 0, "item6": 3340,
            "challenges": {"killParticipation": 0.56 if me else 0.4},
        })
    match = {"metadata": {"matchId": match_id, "participants": [p["puuid"] for p in parts]},
             "info": {"gameCreation": 1797000000000, "gameStartTimestamp": 1797000000000,
                      "gameEndTimestamp": 1797000000000 + MINUTES * 60_000, "gameDuration": MINUTES * 60,
                      "queueId": 420, "mapId": 11, "gameVersion": "16.24.712.1234", "participants": parts,
                      "teams": [{"teamId": 100, "win": True}, {"teamId": 200, "win": False}]}}
    frames = []
    for m in range(MINUTES + 1):
        pf = {}
        for i in range(1, 11):
            cs_rate = 8.0 if i == ME else 7.0
            gold = 500 + int(m * (420 if i == ME else 380))
            pf[str(i)] = {"participantId": i, "position": _pos(i, m), "level": min(18, 1 + m // 2),
                          "minionsKilled": int(m * cs_rate) if CHAMPS[i - 1][1] not in ("JUNGLE", "UTILITY") else m,
                          "jungleMinionsKilled": int(m * 5.5) if CHAMPS[i - 1][1] == "JUNGLE" else 0,
                          "totalGold": gold, "xp": m * 600,
                          "currentGold": 1600 if (i == ME and m in (12, 18, 19, 20)) else 300}
        frames.append({"timestamp": m * 60_000, "participantFrames": pf, "events": []})

    def ev(t: int, **e) -> None:
        frames[t // 60_000]["events"].append({"timestamp": t, **e})

    ev(5 * 60_000, type="WARD_PLACED", creatorId=ME, wardType="YELLOW_TRINKET")
    ev(8 * 60_000, type="CHAMPION_KILL", killerId=ME, victimId=8, assistingParticipantIds=[], position={"x": 7000, "y": 7000},
       bounty=300, shutdownBounty=0)
    ev(9 * 60_000, type="ITEM_PURCHASED", participantId=ME, itemId=3020)
    ev(11 * 60_000, type="ITEM_PURCHASED", participantId=ME, itemId=6655)
    ev(12 * 60_000 + 30_000, type="CHAMPION_KILL", killerId=7, victimId=ME, assistingParticipantIds=[8, 9],
       position={"x": 10500, "y": 7600}, bounty=300, shutdownBounty=150)
    ev(12 * 60_000 + 50_000, type="ELITE_MONSTER_KILL", killerId=7, killerTeamId=200, monsterType="DRAGON",
       monsterSubType="FIRE_DRAGON", position={"x": 9866, "y": 4414})
    ev(10 * 60_000, type="TURRET_PLATE_DESTROYED", teamId=200, laneType="MID_LANE", position={"x": 8955, "y": 8510})
    ev(19 * 60_000, type="ELITE_MONSTER_KILL", killerId=2, killerTeamId=100, monsterType="DRAGON",
       monsterSubType="WATER_DRAGON", position={"x": 9866, "y": 4414})
    ev(27 * 60_000, type="CHAMPION_KILL", killerId=6, victimId=ME, assistingParticipantIds=[],
       position={"x": 13400, "y": 9100}, bounty=300, shutdownBounty=0)
    ev(27 * 60_000 + 20_000, type="ELITE_MONSTER_KILL", killerId=7, killerTeamId=200, monsterType="BARON_NASHOR",
       position={"x": 5007, "y": 10471})
    ev(27 * 60_000 + 40_000, type="BUILDING_KILL", teamId=100, buildingType="TOWER_BUILDING", laneType="BOT_LANE",
       killerId=9, position={"x": 13866, "y": 4505})
    ev(29 * 60_000, type="ITEM_PURCHASED", participantId=ME, itemId=3089)
    return match, {"metadata": {"matchId": match_id}, "info": {"frames": frames}}


STATIC = {"version": "16.24.1",
          "champions": {c: c.replace("LeeSin", "Lee Sin") for c, _ in CHAMPS},
          "items": {"3020": {"name": "Sorcerer's Shoes", "gold": 1100, "completed": True, "boots": True},
                    "6655": {"name": "Luden's Companion", "gold": 2850, "completed": True, "boots": False},
                    "3089": {"name": "Rabadon's Deathcap", "gold": 3600, "completed": True, "boots": False},
                    "1058": {"name": "Needlessly Large Rod", "gold": 1200, "completed": False, "boots": False},
                    "3340": {"name": "Stealth Ward", "gold": 0, "completed": False, "boots": False}}}
