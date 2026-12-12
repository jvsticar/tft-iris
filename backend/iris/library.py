"""The comp browser and team planner: meta comps and your own comps, shaped for the UI.

Everything here is information you pick and read yourself (Riot allows that in-game). The one
exception is augment placement stats, which are left out while the in-game switch is on.
"""

from __future__ import annotations

from typing import Any

from . import planner
from .custom_comps import CompError, CustomComps, emblem_traits
from .knowledge import Knowledge, ToolError, clean_text

SHOWN_ITEM_KINDS = ("component", "completed", "emblem", "artifact", "radiant")
HIDDEN_ITEM_MARKERS = ("_Assist", "Assist_", "MarketOffering", "_Grant", "Debug", "Tutorial")


def _variant_rank(api: str) -> tuple[int, int]:
    return ("Corrupted" in api, len(api))


class CompLibrary:
    def __init__(self, kb: Knowledge, custom: CustomComps | None = None):
        self.kb = kb
        self.custom = custom or CustomComps(kb.settings.data_dir.parent / "comps.json")
        kb.library = self

    # ------------------------------------------------------------ game data

    def game_data(self) -> dict[str, Any]:
        """Champions, traits and items for the editor's pickers."""
        st = self.kb.static
        meta = self.kb._meta.get() or {}
        unit_items = meta.get("unit_items") or {}
        champions = [
            {"id": api, "name": c["name"], "cost": c["cost"], "traits": c["traits"], "icon": c.get("icon"),
             "role": c.get("role"), "range": c.get("range"), "first_level": planner.first_buyable_level(c["cost"]),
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

    # ---------------------------------------------------------------- lists

    def _meta_comps(self) -> list[dict[str, Any]]:
        meta = self.kb._meta.get()
        return meta["comps"] if meta else []

    @staticmethod
    def _carry_items(comp: dict[str, Any]) -> dict[str, list[str]]:
        """Each item user's most common full build (or top items) from a meta comp."""
        out = {}
        for u in comp.get("carries", []) + comp.get("item_holders", []):
            build = (u.get("best_builds") or [None])[0]
            out[u["unit"]] = build["items"] if build else [i["item"] for i in u.get("items", [])[:3]]
        return out

    def _meta_summary(self, c: dict[str, Any]) -> dict[str, Any]:
        items = self._carry_items(c)
        return {
            "id": c["id"], "source": "meta", "name": c["name"], "tier": c["tier"],
            "avg_placement": c["avg_placement"], "top4_rate": c["top4_rate"], "win_rate": c.get("win_rate"),
            "play_rate": c.get("play_rate"), "games": c["games"],
            "style": c["play_style"]["style"],
            "units": [{"unit": u, "items": items.get(u, []),
                       "carry": u in {x["unit"] for x in c["carries"]}} for u in c["final_board"]],
            "traits": planner.active_traits(c["final_board"], self.kb.static),
        }

    def _custom_summary(self, c: dict[str, Any]) -> dict[str, Any]:
        st = self.kb.static
        unit_ids = [u["unit"] for u in c["units"]]
        emblems = emblem_traits([i for u in c["units"] for i in u["items"]], st)
        base = next((m for m in self._meta_comps() if m["id"] == c.get("base")), None)
        return {
            "id": c["id"], "source": "custom", "name": c["name"], "style": c["style"],
            "base": c.get("base"), "base_name": base["name"] if base else None,
            "tier": base["tier"] if base else None,
            "units": [{"unit": u["unit"], "items": u["items"], "carry": u.get("carry", False)}
                      for u in c["units"]],
            "traits": planner.active_traits(unit_ids, st, emblems),
            "updated_at": c.get("updated_at"),
        }

    def list(self) -> dict[str, Any]:
        st = self.kb._static.get()
        if st is None:
            return {"ready": False, "meta": [], "custom": []}
        meta = self.kb._meta.get() or {}
        custom = []
        for c in self.custom.all():
            try:
                custom.append(self._custom_summary(c))
            except (KeyError, TypeError):
                continue  # from an older set; keep it on disk but don't show a broken card
        return {
            "ready": True, "set": st["set"], "patches": meta.get("patches"),
            "matches": (meta.get("sample") or {}).get("matches"),
            "meta": [self._meta_summary(c) for c in self._meta_comps()],
            "custom": custom,
        }

    # --------------------------------------------------------------- detail

    def detail(self, comp_id: str) -> dict[str, Any]:
        st = self.kb.static
        if comp_id.startswith("my-"):
            c = self.custom.get(comp_id)
            if not c:
                raise ToolError("That comp no longer exists.")
            out = self._custom_summary(c)
            out.update(notes=c.get("notes", ""), board=[
                {"unit": u["unit"], "items": u["items"], "star": u.get("star", 2), "pos": u.get("pos"),
                 "carry": u.get("carry", False)} for u in c["units"]])
            unit_ids = [u["unit"] for u in c["units"]]
            priority = [u["unit"] for u in c["units"] if u.get("carry")] + unit_ids
            out["plan"] = planner.plan_for(unit_ids, st, priority, c["style"],
                                           emblem_traits([i for u in c["units"] for i in u["items"]], st))
            return out

        c = next((m for m in self._meta_comps() if m["id"] == comp_id), None)
        if not c:
            raise ToolError("That comp isn't in the current tier list.")
        out = self._meta_summary(c)
        unit_stats = {u["unit"]: u for g in ("carries", "item_holders", "core_units", "flex_units")
                      for u in c.get(g, [])}
        items = self._carry_items(c)
        out.update(
            plan_text=c["play_style"]["plan"],
            final_level=c.get("final_level"),
            board=[{"unit": u, "items": items.get(u, []), "star": 3 if (unit_stats.get(u, {}).get("three_star_rate") or 0) >= 0.5 else 2,
                    "pos": None, "carry": u in {x["unit"] for x in c["carries"]}} for u in c["final_board"]],
            unit_stats=[{k: v for k, v in u.items()} for u in unit_stats.values()],
            flex=[u["unit"] for u in c.get("flex_units", []) if u["unit"] not in c["final_board"]],
            common_augments=[{"id": a, "name": st["augments"].get(a, {}).get("name", a),
                              "icon": st["augments"].get(a, {}).get("icon")} for a in c["common_augments"]],
            # Flex units only fill slots the final board leaves open (e.g. at level 9).
            plan=planner.plan_for(c["final_board"] + [u["unit"] for u in c.get("flex_units", [])
                                                      if u["unit"] not in c["final_board"]],
                                  st, planner.comp_priority(c), c["play_style"]["style"]),
        )
        if not self.kb.in_game:
            out["augment_stats"] = c.get("augments_out_of_game_only", [])
        return out

    def plan(self, data: dict[str, Any]) -> dict[str, Any]:
        """Live traits and level plan while editing."""
        st = self.kb.static
        units = data.get("units")
        if not isinstance(units, list) or len(units) > 20:
            raise CompError("units must be a list of champions.")
        board = [u for u in units if isinstance(u, dict) and u.get("unit") in st["champions"]]
        ids = [u["unit"] for u in board]
        priority = [u["unit"] for u in board if u.get("carry")] + ids
        held = [i for u in board for i in (u.get("items") or []) if isinstance(i, str)]
        style = data.get("style") if isinstance(data.get("style"), str) else "standard"
        return planner.plan_for(ids, st, priority, style, emblem_traits(held, st))

    # ---------------------------------------------------------------- edits

    def save(self, data: dict[str, Any]) -> dict[str, Any]:
        return self._custom_summary(self.custom.save(data, self.kb.static))

    def delete(self, comp_id: str) -> bool:
        return self.custom.delete(comp_id)

    # ----------------------------------------------------------- for IRIS

    def my_comps(self, comp: str | None = None) -> dict[str, Any]:
        """IRIS's view of the user's saved comps."""
        st = self.kb.static
        champs = st["champions"]
        items = st["items"]

        def describe(c: dict[str, Any]) -> dict[str, Any]:
            s = self._custom_summary(c)
            return {
                "id": c["id"], "name": c["name"], "style": c["style"], "based_on": s["base_name"],
                "units": [{"name": champs.get(u["unit"], {}).get("name", u["unit"]),
                           "cost": champs.get(u["unit"], {}).get("cost"), "star": u.get("star", 2),
                           "carry": u.get("carry", False),
                           "items": [items.get(i, {}).get("name", i) for i in u["items"]]} for u in c["units"]],
                "traits": [f"{t['count']} {t['name']}" + (f" ({t['style']})" if t["active"] else " (inactive)")
                           for t in s["traits"]],
                "notes": c.get("notes", ""),
            }

        comps = self.custom.all()
        if comp:
            q = comp.lower()
            match = [c for c in comps if c["id"] == comp or q in c["name"].lower()]
            if not match:
                raise ToolError(f"No saved comp matching '{comp}'. Saved: {', '.join(c['name'] for c in comps) or 'none'}.")
            return describe(match[0])
        return {"comps": [describe(c) for c in comps]} if comps else {"comps": [], "note": "No saved comps yet."}
