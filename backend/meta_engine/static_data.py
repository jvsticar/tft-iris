"""Static game data (champions, traits, items, augments) from Community Dragon.

Community Dragon publishes the game's own data files, so it is the source of truth for
names, costs, trait breakpoints, item recipes and icons. It is refreshed every patch.
"""

from __future__ import annotations

import json
import re
import urllib.request
from pathlib import Path
from typing import Any

CDRAGON_TFT_URL = "https://raw.communitydragon.org/{channel}/cdragon/tft/en_us.json"
CDRAGON_ASSET_BASE = "https://raw.communitydragon.org/{channel}/game/"

_STANDARD_SET = re.compile(r"^TFTSet(\d+)$")

# When a short name matches several items, prefer the more common kind.
KIND_PRIORITY = {"component": 0, "completed": 1, "emblem": 2, "artifact": 3, "radiant": 4, "other": 5}


def download_raw(channel: str = "latest", timeout: float = 180) -> dict[str, Any]:
    url = CDRAGON_TFT_URL.format(channel=channel)
    req = urllib.request.Request(url, headers={"User-Agent": "tft-meta-engine"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def icon_url(path: str | None, channel: str = "latest") -> str | None:
    """Turn a game asset path (assets/...tex) into a downloadable PNG URL."""
    if not path:
        return None
    path = re.sub(r"\.(tex|dds)$", ".png", path.lower())
    return CDRAGON_ASSET_BASE.format(channel=channel) + path


def standard_sets(raw: dict[str, Any]) -> list[str]:
    """Mutators of the standard (ranked) sets, newest first, e.g. ['TFTSet17', 'TFTSet16']."""
    found = [s["mutator"] for s in raw["setData"] if _STANDARD_SET.match(s["mutator"])]
    return sorted(set(found), key=lambda m: int(_STANDARD_SET.match(m).group(1)), reverse=True)


def set_catalog(raw: dict[str, Any]) -> list[dict[str, Any]]:
    """The standard sets in the game files, newest first, with a few names to recognise them by."""
    out = []
    for mutator in standard_sets(raw):
        s = next(x for x in raw["setData"] if x["mutator"] == mutator)
        champs = [c for c in s["champions"] if c.get("traits") and c.get("cost")]
        champs.sort(key=lambda c: -c["cost"])
        out.append({"mutator": mutator, "number": s.get("number"),
                    "champions": [c["name"] for c in champs[:6]],
                    "traits": [t["name"] for t in s.get("traits", [])
                               if len(t.get("effects", [])) > 1][:6]})
    return out


def _item_kind(api_name: str, item: dict[str, Any], components: set[str]) -> str:
    tags = item.get("tags") or []
    comp = item.get("composition") or []
    if "component" in tags:
        return "component"
    if "Emblem" in api_name:
        return "emblem"
    if "Radiant" in api_name:
        return "radiant"
    if "Artifact" in api_name or "Ornn" in api_name:
        return "artifact"
    if len(comp) == 2 and all(c in components for c in comp):
        return "completed"
    return "other"


def build_static(raw: dict[str, Any], mutator: str, channel: str = "latest") -> dict[str, Any]:
    """Extract one set's data into a compact, app-friendly structure."""
    set_data = next((s for s in raw["setData"] if s["mutator"] == mutator), None)
    if set_data is None:
        raise ValueError(f"Set '{mutator}' not found. Available: {', '.join(standard_sets(raw))}")
    all_items = {i["apiName"]: i for i in raw["items"]}

    champions = {}
    for c in set_data["champions"]:
        if not c.get("traits") or not c.get("cost"):
            continue  # dummies, summons, PvE monsters
        champions[c["apiName"]] = {
            "name": c["name"],
            "cost": c["cost"],
            "traits": c["traits"],
            "role": c.get("role"),
            "range": (c.get("stats") or {}).get("range"),
            "icon": icon_url(c.get("squareIcon") or c.get("icon"), channel),
            "ability": {
                "name": (c.get("ability") or {}).get("name"),
                "desc": (c.get("ability") or {}).get("desc"),
            },
        }

    traits = {}
    for t in set_data["traits"]:
        traits[t["apiName"]] = {
            "name": t["name"],
            "desc": t.get("desc"),
            "icon": icon_url(t.get("icon"), channel),
            "breakpoints": [
                {"min": e["minUnits"], "max": e["maxUnits"], "style": e["style"]}
                for e in t.get("effects", [])
            ],
        }

    # Items: the set's own list, plus the classic TFT_Item_* pool that every set uses.
    item_names = set(set_data.get("items", [])) | {n for n in all_items if n.startswith("TFT_Item_")}
    components = {n for n in item_names if "component" in (all_items.get(n, {}).get("tags") or [])}
    items = {}
    for name in sorted(item_names):
        i = all_items.get(name)
        if not i:
            continue
        items[name] = {
            "name": i["name"],
            "kind": _item_kind(name, i, components),
            "composition": i.get("composition") or [],
            "desc": i.get("desc"),
            "icon": icon_url(i.get("icon"), channel),
        }

    augments = {}
    for name in set_data.get("augments", []):
        a = all_items.get(name)
        if not a:
            continue
        augments[name] = {
            "name": a["name"],
            "desc": a.get("desc"),
            "icon": icon_url(a.get("icon"), channel),
            "associated_traits": a.get("associatedTraits") or [],
        }

    return {
        "set": mutator,
        "set_number": set_data["number"],
        "champions": champions,
        "traits": traits,
        "items": items,
        "augments": augments,
    }


def save(static: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(static, indent=1, ensure_ascii=False), encoding="utf-8")


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- name lookup

def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _match_score(query: str, name: str) -> int | None:
    """Lower is better; None means no match."""
    q, n = _norm(query), _norm(name)
    if not q:
        return None
    if q == n:
        return 0
    if n.startswith(q):
        return 1
    words = [_norm(w) for w in re.split(r"[\s'\-.]+", name) if w]
    if any(w.startswith(q) for w in words):
        return 2
    if q in n:
        return 3
    return None


def find_champion(static: dict[str, Any], query: str) -> str | None:
    best = None
    for api, c in static["champions"].items():
        for candidate in (c["name"], api.split("_", 1)[-1]):
            s = _match_score(query, candidate)
            if s is not None and (best is None or s < best[0]):
                best = (s, api)
    return best[1] if best else None


def find_item(static: dict[str, Any], query: str) -> str | None:
    best = None
    for api, i in static["items"].items():
        s = _match_score(query, i["name"])
        if s is None:
            continue
        key = (s, KIND_PRIORITY.get(i["kind"], 9), len(i["name"]))
        if best is None or key < best[0]:
            best = (key, api)
    return best[1] if best else None
