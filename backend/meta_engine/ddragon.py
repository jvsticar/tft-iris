"""Riot's Data Dragon: the official TFT data feed, used when Community Dragon hasn't published a set.

Data Dragon is published by Riot with every patch, so it has a new set on launch day. It is thinner
than Community Dragon: champion names, costs and icons; trait names; items; augments with text.
It does NOT say which traits each champion has, the trait breakpoints, or item recipes.
Recipes are matched by item name to earlier sets; traits and breakpoints are worked out from real
ranked games (see analysis/infer.py) once games are crawled.
"""

from __future__ import annotations

import json
import re
import urllib.request
from typing import Any, Callable

BASE = "https://ddragon.leagueoflegends.com"
FILES = ("tft-champion", "tft-trait", "tft-item", "tft-augments")

Fetch = Callable[[str], Any]


def _fetch_json(url: str) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "tft-meta-engine"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def download(fetch: Fetch = _fetch_json, version: str | None = None) -> dict[str, Any]:
    version = version or fetch(f"{BASE}/api/versions.json")[0]
    out = {"version": version}
    for f in FILES:
        out[f] = fetch(f"{BASE}/cdn/{version}/data/en_US/{f}.json")["data"]
    return out


def _numbers(api: str) -> list[int]:
    return [int(n) for n in re.findall(r"(?<![0-9])(\d{1,2})(?![0-9])", api)]


def newest_set(dd: dict[str, Any]) -> int | None:
    """The set the champion list belongs to (ids look like DA_Jinx19 or DA_19_Ahri)."""
    counts: dict[int, int] = {}
    for api in dd["tft-champion"]:
        for n in _numbers(api):
            counts[n] = counts.get(n, 0) + 1
    return max(counts, key=lambda n: (counts[n], n)) if counts else None


def _of_set(api: str, number: int) -> bool:
    return number in _numbers(api)


def catalog_entry(dd: dict[str, Any]) -> dict[str, Any] | None:
    n = newest_set(dd)
    if n is None:
        return None
    champs = sorted((c for a, c in dd["tft-champion"].items() if _of_set(a, n) and 1 <= c.get("cost", 0) <= 5),
                    key=lambda c: -c["cost"])
    traits = [t["name"] for a, t in dd["tft-trait"].items() if _of_set(a, n) and "Unique" not in a]
    return {"mutator": f"TFTSet{n}", "number": n, "champions": [c["name"] for c in champs[:6]],
            "traits": traits[:6], "source": "ddragon"}


def _img(version: str, group: str, name: str | None) -> str | None:
    return f"{BASE}/cdn/{version}/img/{group}/{name}" if name else None


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def build_static(dd: dict[str, Any], cdragon_items: dict[str, Any] | None = None,
                 previous: dict[str, Any] | None = None) -> dict[str, Any]:
    """Same shape as static_data.build_static. cdragon_items: an earlier set's static 'items'
    (for recipes by name). previous: an earlier Data Dragon static for this set, whose inferred
    champion traits and breakpoints are kept."""
    n = newest_set(dd)
    if n is None:
        raise ValueError("Data Dragon has no champions.")
    v = dd["version"]
    mutator = f"TFTSet{n}"
    keep = previous if previous and previous.get("set") == mutator else None

    champions = {}
    for api, c in dd["tft-champion"].items():
        cost = c.get("cost") or 0
        if not _of_set(api, n) or not 1 <= cost <= 7:
            continue
        old = (keep or {}).get("champions", {}).get(api, {})
        img = c.get("image") or {}
        champions[api] = {"name": c["name"], "cost": cost, "traits": old.get("traits", []),
                          "role": None, "range": None,
                          "icon": _img(v, "tft-champion", img.get("icon") or img.get("full")),
                          "ability": {"name": None, "desc": None}}

    traits = {}
    for api, t in dd["tft-trait"].items():
        if not _of_set(api, n):
            continue
        old = (keep or {}).get("traits", {}).get(api, {})
        traits[api] = {"name": t["name"], "desc": old.get("desc"),
                       "icon": _img(v, "tft-trait", (t.get("image") or {}).get("full")),
                       "breakpoints": old.get("breakpoints", [])}

    # Item kinds and recipes by name from Community Dragon's earlier sets.
    by_name: dict[str, dict[str, Any]] = {}
    for api, it in (cdragon_items or {}).items():
        if it["kind"] in ("component", "completed", "radiant", "artifact") and "Corrupted" not in api:
            by_name.setdefault(_norm(it["name"]), {**it, "api": api})
    dd_by_name = {_norm(it["name"]): api for api, it in dd["tft-item"].items()}
    items = {}
    for api, it in dd["tft-item"].items():
        name = it["name"]
        ref = by_name.get(_norm(name))
        if "Component" in api:
            kind = "component"
        elif "Emblem" in api or name.endswith("Emblem"):
            kind = "emblem"
        elif "Radiant" in api or name.startswith("Radiant "):
            kind = "radiant"
        elif "Artifact" in api:
            kind = "artifact"
        elif ref:
            kind = ref["kind"]
        else:
            kind = "other"
        composition = []
        if ref and kind == "completed":
            names = [(cdragon_items or {}).get(c, {}).get("name", "") for c in ref.get("composition", [])]
            composition = [dd_by_name.get(_norm(x)) for x in names]
            composition = composition if all(composition) else []
        items[api] = {"name": name, "kind": kind, "composition": composition, "desc": it.get("description"),
                      "icon": _img(v, "tft-item", (it.get("image") or {}).get("full"))}

    augments = {}
    for api, a in dd["tft-augments"].items():
        augments[api] = {"name": a["name"], "desc": a.get("description"),
                         "icon": _img(v, "tft-augment", (a.get("image") or {}).get("full")),
                         "associated_traits": []}

    inferred = bool(keep and keep.get("traits_inferred"))
    return {"set": mutator, "set_number": n, "champions": champions, "traits": traits, "items": items,
            "augments": augments, "source": "ddragon", "version": v, "traits_inferred": inferred}
