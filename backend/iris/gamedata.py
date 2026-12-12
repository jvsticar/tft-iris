"""Game data for the UI (champion, trait and item names and icons) and the stats explorer.

Augment outcome stats are left out while the in-game switch is on (Riot's rules).
"""

from __future__ import annotations

from typing import Any

from .knowledge import Knowledge, ToolError, clean_text

SHOWN_ITEM_KINDS = ("component", "completed", "emblem", "artifact", "radiant")
HIDDEN_ITEM_MARKERS = ("_Assist", "Assist_", "MarketOffering", "_Grant", "Debug", "Tutorial")


def _variant_rank(api: str) -> tuple[int, int]:
    return ("Corrupted" in api, len(api))


class GameData:
    def __init__(self, kb: Knowledge):
        self.kb = kb

    # ------------------------------------------------------------ game data

    def game_data(self) -> dict[str, Any]:
        """Champions, traits and items for the editor's pickers."""
        st = self.kb.static
        meta = self.kb._meta.get() or {}
        unit_items = meta.get("unit_items") or {}
        champions = [
            {"id": api, "name": c["name"], "cost": c["cost"], "traits": c["traits"], "icon": c.get("icon"),
             "role": c.get("role"), "range": c.get("range"),
             "best_items": [i["item"] for i in (unit_items.get(api) or {}).get("best_items", [])[:6]
                            if "item" in i]}
            for api, c in st["champions"].items()
        ]
        champions.sort(key=lambda c: (c["cost"], c["name"]))
        traits = [{"id": api, "name": t["name"], "icon": t.get("icon"),
                   "breakpoints": [b["min"] for b in t["breakpoints"]], "desc": clean_text(t.get("desc"))}
                  for api, t in st["traits"].items()]
        traits.sort(key=lambda t: t["name"])
        # The game files hold variants of some items (e.g. Corrupted copies) and armory/shop
        # placeholders; show each item once, by its plain id.
        best: dict[tuple, str] = {}
        for api, i in st["items"].items():
            if i["kind"] not in SHOWN_ITEM_KINDS or any(m in api for m in HIDDEN_ITEM_MARKERS):
                continue
            key = (i["name"], i["kind"])
            if key not in best or _variant_rank(api) < _variant_rank(best[key]):
                best[key] = api
        items = [{"id": api, "name": st["items"][api]["name"], "kind": st["items"][api]["kind"],
                  "icon": st["items"][api].get("icon"), "composition": st["items"][api]["composition"]}
                 for api in best.values()]
        items.sort(key=lambda i: (SHOWN_ITEM_KINDS.index(i["kind"]), i["name"]))
        return {"set": st["set"], "champions": champions, "traits": traits, "items": items,
                "board": {"rows": 4, "cols": 7}}

    def stats(self) -> dict[str, Any]:
        """The stats explorer tables. Augment outcome stats are withheld while a game is running."""
        meta = self.kb._meta.get()
        if not meta:
            raise ToolError("No stats yet. Add your Riot key in Settings and press Update now.")
        if not meta.get("explorer"):
            raise ToolError("Your data was built by an older version of IRIS. Press Update now in Settings "
                            "to build the stats.")
        ex = meta["explorer"]
        out = {"set": meta["set"], "patches": meta["patches"], "sample": meta["sample"],
               "generated_at": meta["generated_at"], "units": list(ex["units"].values()),
               "items": list(ex["items"].values()), "traits": ex["traits"],
               "unit_items": meta.get("unit_items") or {}, "augments_hidden": self.kb.in_game}
        out["augments"] = [] if self.kb.in_game else list(ex["augments"].values())
        return out
