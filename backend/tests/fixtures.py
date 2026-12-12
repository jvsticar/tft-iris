"""Synthetic static data and matches shaped like the real Community Dragon / Riot API payloads."""

from __future__ import annotations

import random

COMPONENTS = {
    "TFT_Item_BFSword": "B.F. Sword", "TFT_Item_RecurveBow": "Recurve Bow",
    "TFT_Item_NeedlesslyLargeRod": "Needlessly Large Rod", "TFT_Item_SparringGloves": "Sparring Gloves",
    "TFT_Item_ChainVest": "Chain Vest", "TFT_Item_GiantsBelt": "Giant's Belt",
}
COMPLETED = {
    "TFT_Item_GuinsoosRageblade": ("Guinsoo's Rageblade", ["TFT_Item_RecurveBow", "TFT_Item_NeedlesslyLargeRod"]),
    "TFT_Item_InfinityEdge": ("Infinity Edge", ["TFT_Item_BFSword", "TFT_Item_SparringGloves"]),
    "TFT_Item_LastWhisper": ("Last Whisper", ["TFT_Item_RecurveBow", "TFT_Item_SparringGloves"]),
    "TFT_Item_ThiefsGloves": ("Thief's Gloves", ["TFT_Item_SparringGloves", "TFT_Item_SparringGloves"]),
    "TFT_Item_GiantSlayer": ("Giant Slayer", ["TFT_Item_BFSword", "TFT_Item_RecurveBow"]),
    "TFT_Item_JeweledGauntlet": ("Jeweled Gauntlet", ["TFT_Item_NeedlesslyLargeRod", "TFT_Item_SparringGloves"]),
    "TFT_Item_BrambleVest": ("Bramble Vest", ["TFT_Item_ChainVest", "TFT_Item_ChainVest"]),
    "TFT_Item_SunfireCape": ("Sunfire Cape", ["TFT_Item_ChainVest", "TFT_Item_GiantsBelt"]),
    "TFT_Item_WarmogsArmor": ("Warmog's Armor", ["TFT_Item_GiantsBelt", "TFT_Item_GiantsBelt"]),
}

# name, cost, traits
CHAMPS = {
    "TFT99_Jinx": ("Jinx", 2, ["TFT99_Gunner", "TFT99_Rebel"]),
    "TFT99_Vi": ("Vi", 1, ["TFT99_Bruiser", "TFT99_Rebel"]),
    "TFT99_Ekko": ("Ekko", 3, ["TFT99_Rebel", "TFT99_Mage"]),
    "TFT99_Garen": ("Garen", 1, ["TFT99_Bruiser"]),
    "TFT99_Lux": ("Lux", 2, ["TFT99_Mage"]),
    "TFT99_Ahri": ("Ahri", 4, ["TFT99_Mage"]),
    "TFT99_Sion": ("Sion", 3, ["TFT99_Bruiser"]),
    "TFT99_Caitlyn": ("Caitlyn", 1, ["TFT99_Gunner"]),
    "TFT99_Tristana": ("Tristana", 2, ["TFT99_Gunner"]),
    "TFT99_Braum": ("Braum", 4, ["TFT99_Bruiser"]),
    "TFT99_Kayle": ("Kayle", 5, ["TFT99_Rebel"]),
}
TRAITS = {"TFT99_Gunner": "Gunner", "TFT99_Rebel": "Rebel", "TFT99_Bruiser": "Bruiser", "TFT99_Mage": "Mage"}


def static() -> dict:
    items = {k: {"name": v, "kind": "component", "composition": [], "desc": "", "icon": None}
             for k, v in COMPONENTS.items()}
    items.update({k: {"name": n, "kind": "completed", "composition": c, "desc": "", "icon": None}
                  for k, (n, c) in COMPLETED.items()})
    items["TFT99_Item_RebelEmblemItem"] = {"name": "Rebel Emblem", "kind": "emblem", "composition": [],
                                           "desc": "", "icon": None}
    return {
        "set": "TFTSet99", "set_number": 99,
        # Like Community Dragon: champion traits are display names, not ids.
        "champions": {k: {"name": n, "cost": c, "traits": [TRAITS[x] for x in t], "role": None, "range": 1, "icon": None,
                          "ability": {}} for k, (n, c, t) in CHAMPS.items()},
        "traits": {k: {"name": v, "desc": "", "icon": None,
                       "breakpoints": [{"min": 2, "max": 3, "style": 1}, {"min": 4, "max": 25000, "style": 3}]}
                   for k, v in TRAITS.items()},
        "items": items,
        "augments": {"TFT99_Augment_Good": {"name": "Good Augment", "desc": "", "icon": None, "associated_traits": []},
                     "TFT99_Augment_Meh": {"name": "Meh Augment", "desc": "", "icon": None, "associated_traits": []}},
    }


def _unit(cid, star=2, items=()):
    return {"character_id": cid, "tier": star, "itemNames": list(items), "rarity": 0, "name": ""}


def _traits(unit_ids):
    counts = {}
    for u in unit_ids:
        for t in CHAMPS[u][2]:
            counts[t] = counts.get(t, 0) + 1
    out = []
    for t, n in counts.items():
        tier = 2 if n >= 4 else 1 if n >= 2 else 0
        out.append({"name": t, "num_units": n, "style": {0: 0, 1: 1, 2: 3}[tier],
                    "tier_current": tier, "tier_total": 2})
    return out


# Three comps with different strength. Jinx Rebels is strongest, Jinx with Guinsoo + Last Whisper best.
def jinx_rebel(rng):
    build = rng.choice([
        ["TFT_Item_GuinsoosRageblade", "TFT_Item_LastWhisper", "TFT_Item_InfinityEdge"],
        ["TFT_Item_GuinsoosRageblade", "TFT_Item_GiantSlayer", "TFT_Item_InfinityEdge"],
    ])
    units = ["TFT99_Jinx", "TFT99_Vi", "TFT99_Ekko", "TFT99_Kayle", "TFT99_Garen", "TFT99_Caitlyn",
             "TFT99_Tristana", "TFT99_Sion"]
    if rng.random() < 0.5:
        units[-1] = "TFT99_Braum"
    bonus = 0.8 if "TFT_Item_LastWhisper" in build else 0.0
    return units, {"TFT99_Jinx": build, "TFT99_Vi": ["TFT_Item_BrambleVest", "TFT_Item_WarmogsArmor"]}, 2.8 - bonus


def mage_ahri(rng):
    units = ["TFT99_Ahri", "TFT99_Lux", "TFT99_Ekko", "TFT99_Garen", "TFT99_Sion", "TFT99_Braum",
             "TFT99_Vi", "TFT99_Kayle"]
    return units, {"TFT99_Ahri": ["TFT_Item_JeweledGauntlet", "TFT_Item_GuinsoosRageblade", "TFT_Item_InfinityEdge"],
                   "TFT99_Braum": ["TFT_Item_SunfireCape", "TFT_Item_BrambleVest"]}, 4.5


def bruiser_garen(rng):
    units = ["TFT99_Garen", "TFT99_Sion", "TFT99_Braum", "TFT99_Vi", "TFT99_Caitlyn", "TFT99_Tristana",
             "TFT99_Lux", "TFT99_Jinx"]
    return units, {"TFT99_Garen": ["TFT_Item_WarmogsArmor", "TFT_Item_SunfireCape", "TFT_Item_BrambleVest"]}, 6.0


def make_match(match_id, rng, patch="99.2", queue=1100):
    comps = [jinx_rebel, mage_ahri, bruiser_garen]
    boards = []
    for i in range(8):
        units, items, strength = comps[i % 3](rng)
        boards.append((strength + rng.gauss(0, 1.2), units, items, f"p{rng.randrange(10**9)}"))
    boards.sort(key=lambda b: b[0])
    participants = []
    for place, (_, units, items, puuid) in enumerate(boards, 1):
        participants.append({
            "puuid": puuid, "placement": place, "level": 8 + (place <= 2), "last_round": 30,
            "gold_left": 3, "augments": ["TFT99_Augment_Good" if place <= 4 else "TFT99_Augment_Meh"],
            "traits": _traits(units),
            "units": [_unit(u, 3 if u == "TFT99_Jinx" and rng.random() < 0.5 else 2, items.get(u, []))
                      for u in units] + [_unit("TFT99_Summon_Turret", 1)],
        })
    return {
        "metadata": {"match_id": match_id, "participants": [p["puuid"] for p in participants]},
        "info": {"game_datetime": 1_700_000_000_000, "game_version": f"Version {patch}.123.456 (Dec 1)",
                 "queue_id": queue, "tft_set_number": 99, "tft_set_core_name": "TFTSet99",
                 "participants": participants},
    }
