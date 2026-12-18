"""IRIS's tools: lookups over the meta engine's data (static.json, meta.json, matches.sqlite).

Every tool returns plain JSON-able data. Tools that would show augment outcome stats check the
in-game flag and refuse while a game is running (Riot / Overwolf rules).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable

from meta_engine import static_data
from meta_engine.analysis.items import item_options
from meta_engine.config import Settings
from meta_engine.export import choose_patches
from meta_engine.storage import Store


class ToolError(Exception):
    """A problem to report back to the model as an is_error tool result."""


def clean_text(text: str | None) -> str | None:
    """Strip the game's markup from descriptions: tags, @Variables@, %i:scaleAP% icons."""
    if not text:
        return text
    text = re.sub(r"<br\s*/?>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"%i:scale(\w+)%", r" \1", text)
    text = re.sub(r"@([^@]+)@", lambda m: "[" + m.group(1).split("*")[0] + "]", text)
    return re.sub(r"[ \t]+", " ", text.replace("&nbsp;", " ")).strip()


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


class _Cached:
    """A JSON file reloaded whenever it changes on disk (e.g. after a nightly meta update)."""

    def __init__(self, path: Path):
        self.path = path
        self._mtime: float | None = None
        self._data: Any = None

    def get(self) -> Any:
        if not self.path.exists():
            return None
        mtime = self.path.stat().st_mtime
        if mtime != self._mtime:
            self._data = json.loads(self.path.read_text(encoding="utf-8"))
            self._mtime = mtime
        return self._data


class Knowledge:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or Settings()
        self._static = _Cached(self.settings.static_path)
        self._meta = _Cached(self.settings.meta_path)
        self.in_game = False
        self.live_game: str | None = None   # "tft" or "lol" while a game runs
        self.rift: Any = None               # the Summoner's Rift coach, set by the app
        self.coach = None    # set by Coach: the user's own games

    # ------------------------------------------------------------ data access

    @property
    def static(self) -> dict[str, Any]:
        s = self._static.get()
        if s is None:
            raise ToolError("No game data yet. Run `python -m meta_engine static` (or `update`).")
        return s

    @property
    def meta(self) -> dict[str, Any]:
        m = self._meta.get()
        if m is None:
            raise ToolError("No meta data yet (no comps or stats). Run `python -m meta_engine update` "
                            "after setting RIOT_API_KEY.")
        return m

    def status(self) -> dict[str, Any]:
        s, m = self._static.get(), self._meta.get()
        return {
            "set": (s or {}).get("set"),
            "source": (s or {}).get("source", "cdragon"),
            "traits_pending": (s or {}).get("source") == "ddragon" and not (s or {}).get("traits_inferred"),
            "has_static": s is not None,
            "has_meta": m is not None,
            "patches": (m or {}).get("patches"),
            "matches": ((m or {}).get("sample") or {}).get("matches"),
            "comps": len((m or {}).get("comps", [])),
            "generated_at": (m or {}).get("generated_at"),
            "in_game": self.in_game,
        }

    # -------------------------------------------------------------- resolvers

    def _champion(self, name: str) -> str:
        api = static_data.find_champion(self.static, name)
        if not api:
            raise ToolError(f"No champion called '{name}' in {self.static['set']}.")
        return api

    def _item(self, name: str) -> str:
        api = static_data.find_item(self.static, name)
        if not api:
            raise ToolError(f"No item called '{name}'.")
        return api

    def _trait(self, name: str) -> str:
        best = None
        for api, t in self.static["traits"].items():
            n, q = _norm(t["name"]), _norm(name)
            score = 0 if n == q else 1 if n.startswith(q) else 2 if q in n else None
            if score is not None and (best is None or score < best[0]):
                best = (score, api)
        if not best:
            raise ToolError(f"No trait called '{name}' in {self.static['set']}.")
        return best[1]

    def _augment(self, name: str) -> str | None:
        q = _norm(name)
        matches = [(0 if _norm(a["name"]) == q else 1, api) for api, a in self.static["augments"].items()
                   if q and q in _norm(a["name"])]
        return min(matches)[1] if matches else None

    def _trait_names_of(self, champ_api: str) -> set[str]:
        return set(self.static["champions"].get(champ_api, {}).get("traits", []))

    # ------------------------------------------------------------------ tools

    def meta_info(self) -> dict[str, Any]:
        m = self.meta
        return {"set": m["set"], "patches": m["patches"], "sample": m["sample"], "method": m["method"],
                "generated_at": m["generated_at"], "lines_found": len(m["comps"])}

    def stats(self, kind: str, name: str | None = None, sort: str = "avg_placement", limit: int = 15) -> dict[str, Any]:
        ex = self.meta.get("explorer")
        if not ex:
            raise ToolError("No stats yet: the data needs updating (Settings → Update now).")
        if kind == "augments" and self.in_game:
            raise ToolError("Augment stats aren't available while a game is running (Riot's rules).")
        table = ex.get(kind)
        rows = list(table.values()) if isinstance(table, dict) else list(table or [])
        sample = {"games": self.meta["sample"]["matches"], "patches": self.meta["patches"]}
        if name:
            q = _norm(name)
            hits = [r for r in rows if _norm(r["name"]) == q] or [r for r in rows if q and q in _norm(r["name"])]
            if not hits:
                raise ToolError(f"No {kind} stats for '{name}' (it may have too few games).")
            out = [dict(r) for r in hits[:6]]
            if kind == "units":
                for r in out:
                    ui = (self.meta.get("unit_items") or {}).get(r["unit"], {})
                    r["best_items"] = ui.get("best_items", [])[:8]
                    r["best_builds"] = ui.get("best_builds", [])[:5]
            for r in out:
                r.pop("icon", None)
            return {**sample, "rows": out}
        key = sort if sort in ("avg_placement", "top4_rate", "win_rate", "games") else "avg_placement"
        min_games = max(5, self.meta["sample"]["boards"] // 400)
        rows = [r for r in rows if r["games"] >= min_games]
        rows.sort(key=lambda r: r[key] if key == "avg_placement" else -r[key])
        keep = ("name", "games", "avg_placement", "top4_rate", "win_rate", "play_rate", "cost", "units")
        return {**sample, "min_games": min_games, "sorted_by": key,
                "rows": [{k: r[k] for k in keep if k in r} for r in rows[:max(1, min(limit, 60))]]}

    def lookup(self, name: str, kind: str | None = None) -> dict[str, Any]:
        st = self.static
        kinds = [kind] if kind else ["champion", "trait", "item", "augment"]
        for k in kinds:
            try:
                if k == "champion":
                    api = static_data.find_champion(st, name)
                    if api and (kind or _norm(name) in _norm(st["champions"][api]["name"])):
                        return self._lookup_champion(api)
                elif k == "trait":
                    return self._lookup_trait(self._trait(name))
                elif k == "item":
                    api = static_data.find_item(st, name)
                    if api:
                        return self._lookup_item(api)
                elif k == "augment":
                    api = self._augment(name)
                    if api:
                        return self._lookup_augment(api)
            except ToolError:
                if kind:
                    raise
        raise ToolError(f"Nothing called '{name}' found in {st['set']}.")

    def _comps_with_unit(self, api: str) -> list[dict[str, Any]]:
        meta = self._meta.get()
        if not meta:
            return []
        out = []
        for c in meta["comps"]:
            role = ("carry" if api in {u["unit"] for u in c["carries"]} else
                    "core" if api in {u["unit"] for u in c["core_units"]} else
                    "flex" if api in {u["unit"] for u in c["flex_units"]} else None)
            if role:
                out.append({"id": c["id"], "name": c["name"], "tier": c["tier"], "role": role})
        return out[:8]

    def _lookup_champion(self, api: str) -> dict[str, Any]:
        c = self.static["champions"][api]
        meta = self._meta.get() or {}
        items = (meta.get("unit_items") or {}).get(api, {})
        return {
            "kind": "champion", "name": c["name"], "cost": c["cost"], "traits": c["traits"],
            "role": c.get("role"), "range": c.get("range"),
            "ability": {"name": c["ability"].get("name"), "desc": clean_text(c["ability"].get("desc"))},
            "comps": self._comps_with_unit(api),
            "best_items": [{"name": i["name"], "avg_placement": i["avg_placement"], "games": i["games"]}
                           for i in items.get("best_items", [])[:6]],
        }

    def _lookup_trait(self, api: str) -> dict[str, Any]:
        t = self.static["traits"][api]
        units = [{"name": c["name"], "cost": c["cost"]} for c in self.static["champions"].values()
                 if t["name"] in c["traits"] or api in c["traits"]]
        return {"kind": "trait", "name": t["name"], "desc": clean_text(t.get("desc")),
                "breakpoints": [b["min"] for b in t["breakpoints"]],
                "champions": sorted(units, key=lambda u: (u["cost"], u["name"]))}

    def _lookup_item(self, api: str) -> dict[str, Any]:
        items = self.static["items"]
        it = items[api]
        out = {"kind": "item", "name": it["name"], "type": it["kind"], "desc": clean_text(it.get("desc")),
               "recipe": [items.get(c, {}).get("name", c) for c in it["composition"]]}
        if it["kind"] == "component":
            out["builds_into"] = sorted(
                {f"{i['name']} (+ {items.get(next((c for c in i['composition'] if c != api), api), {}).get('name', '?')})"
                 for i in items.values() if i["kind"] in ("completed", "emblem") and api in i["composition"]})
        return out

    def _lookup_augment(self, api: str) -> dict[str, Any]:
        a = self.static["augments"][api]
        out = {"kind": "augment", "name": a["name"], "desc": clean_text(a.get("desc"))}
        meta = self._meta.get()
        if meta:
            used_in = [c for c in meta["comps"] if api in c["common_augments"]]
            out["common_in_comps"] = [c["name"] for c in used_in[:6]]
            if not self.in_game:
                out["stats_by_comp"] = [
                    {"comp": c["name"], **{k: v for k, v in s.items() if k != "augment"}}
                    for c in used_in for s in c["augments_out_of_game_only"] if s["augment"] == api][:6]
        return out

    def my_games(self, limit: int = 10) -> dict[str, Any]:
        if self.coach is None:
            raise ToolError("Game history isn't available here.")
        return self.coach.tool_my_games(limit)

    def game_review(self, match_id: str | None = None) -> dict[str, Any]:
        if self.coach is None:
            raise ToolError("Game history isn't available here.")
        return self.coach.tool_game_review(match_id)

    def rift_games(self, limit: int = 10) -> dict[str, Any]:
        if self.rift is None:
            raise ToolError("League game history isn't available here.")
        return self.rift.tool_games(limit)

    def rift_review(self, match_id: str | None = None) -> dict[str, Any]:
        if self.rift is None:
            raise ToolError("League game history isn't available here.")
        return self.rift.tool_review(match_id)

    def item_stats(self, champion: str, held_items: list[str] | None = None) -> dict[str, Any]:
        api = self._champion(champion)
        held = [self._item(h) for h in (held_items or [])]
        store = Store(self.settings.db_path)
        try:
            patches = choose_patches(store, self.static["set"], None)
            res = item_options(store.boards(patches, self.static["set"]), self.static, api, held,
                               self.settings.prior_weight, min_games=10, limit=8)
        finally:
            store.close()
        if res["unit_games"] == 0:
            raise ToolError(f"No games with {res['unit_name']} in the data yet.")
        res["component_completions"] = {self.static["items"][k]["name"]: v
                                         for k, v in res["component_completions"].items()}
        res.pop("held", None)
        res["patches"] = patches
        return res


# ------------------------------------------------------------- tool schema

def _obj(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


TOOLS: list[dict[str, Any]] = [
    {
        "name": "lookup",
        "description": "Look up a champion, trait, item or augment in the current set: what it does, cost, "
                       "traits, recipe, what a component builds into, which comps use it.",
        "input_schema": _obj({
            "name": {"type": "string"},
            "kind": {"type": "string", "enum": ["champion", "trait", "item", "augment"],
                     "description": "Set when the name is ambiguous."},
        }, ["name"]),
    },
    {
        "name": "item_stats",
        "description": "Item explorer, like tactics.tools: for a champion, optionally already holding some "
                       "items or components, which items and full builds perform best. Components held "
                       "(e.g. 'Sparring Gloves') also show what that component should become.",
        "input_schema": _obj({
            "champion": {"type": "string"},
            "held_items": {"type": "array", "items": {"type": "string"},
                           "description": "Items or components the champion already has or will get."},
        }, ["champion"]),
    },
    {
        "name": "my_games",
        "description": "The player's own recent games (downloaded from Riot): placement, comp, carry, level, "
                       "number of issues found, plus trends (average placement, top 4 rate, comps played and how "
                       "they did, mistakes that repeat across games). Use for 'how am I doing', 'what do I keep "
                       "doing wrong', 'review my last few games'.",
        "input_schema": _obj({"limit": {"type": "integer", "description": "How many recent games (default 10)."}}, []),
    },
    {
        "name": "game_review",
        "description": "Full review of one of the player's games: final board, items, traits, augments with "
                       "placement stats, level, gold left, the meta comp it matched and how contested it was, "
                       "the whole lobby, findings (good/bad/info) and the level/gold timeline if it was "
                       "recorded. Without match_id, reviews their latest game.",
        "input_schema": _obj({"match_id": {"type": "string"}}, []),
    },
    {
        "name": "stats",
        "description": "Stats explorer from recent high-rank games (like tactics.tools): avg placement, top 4 and "
                       "win rate, play rate. kind=units|items|augments|traits. With 'name', one row in detail (a "
                       "unit's best items and builds and star levels; an item's best holders; an augment's stats "
                       "by pick stage and best lines). Without it, the top rows sorted by 'sort'. Augment stats "
                       "aren't available while a game is running.",
        "input_schema": _obj({
            "kind": {"type": "string", "enum": ["units", "items", "augments", "traits"]},
            "name": {"type": "string", "description": "A champion, item, augment or trait name."},
            "sort": {"type": "string", "enum": ["avg_placement", "top4_rate", "win_rate", "games"],
                     "description": "Default avg_placement (best first)."},
            "limit": {"type": "integer", "description": "Rows to return (default 15)."},
        }, ["kind"]),
    },
    {
        "name": "rift_games",
        "description": "The player's recent League of Legends (Summoner's Rift) games: champion, role, win, KDA, "
                       "CS, issues found, plus trends (win rate, KDA, deaths per game, CS and vision per minute, "
                       "where and how they tend to die, mistakes that repeat, champion pool).",
        "input_schema": _obj({"limit": {"type": "integer", "description": "How many recent games (default 10)."}}, []),
    },
    {
        "name": "rift_review",
        "description": "Full review of one Summoner's Rift game from Riot's timeline: every death (time, place, "
                       "enemies involved, gold held, objectives lost while dead), laning vs the lane opponent at "
                       "10 and 15 minutes, objectives and where the player was for each, vision, item timings, "
                       "unspent gold, damage share, all ten players. Without match_id, the latest game.",
        "input_schema": _obj({"match_id": {"type": "string"}}, []),
    },
    {
        "name": "meta_info",
        "description": "What the data is based on: set, patch(es), number of games, ranks, how tiers are scored.",
        "input_schema": _obj({}, []),
    },
]
for _tool in TOOLS:
    # Stream tool inputs as they're generated; inputs are validated before running (validate_input).
    _tool["eager_input_streaming"] = True

TOOL_LABELS = {
    "stats": "Checking the stats",
    "lookup": "Looking it up",
    "item_stats": "Crunching item stats",
    "meta_info": "Checking the data",
    "my_games": "Looking at your games",
    "game_review": "Reviewing your game",
    "rift_games": "Looking at your League games",
    "rift_review": "Reviewing your League game",
}

_TYPES = {"string": str, "integer": int, "array": list, "object": dict}


def validate_input(name: str, args: Any) -> str | None:
    """Check a tool call's input against its schema. Returns an error message or None."""
    tool = next((t for t in TOOLS if t["name"] == name), None)
    if tool is None:
        return f"Unknown tool '{name}'."
    if not isinstance(args, dict):
        return "Input must be an object."
    schema = tool["input_schema"]
    for key in schema["required"]:
        if key not in args:
            return f"Missing required field '{key}'."
    for key, value in args.items():
        spec = schema["properties"].get(key)
        if spec is None:
            return f"Unknown field '{key}'."
        expected = _TYPES[spec["type"]]
        if not isinstance(value, expected) or (expected is int and isinstance(value, bool)):
            return f"Field '{key}' must be {spec['type']}."
        if "enum" in spec and value not in spec["enum"]:
            return f"Field '{key}' must be one of {spec['enum']}."
        if spec["type"] == "array" and not all(isinstance(v, str) for v in value):
            return f"Field '{key}' must be a list of strings."
    return None


def run_tool(kb: Knowledge, name: str, args: dict[str, Any]) -> dict[str, Any]:
    handlers: dict[str, Callable[..., Any]] = {
        "stats": kb.stats, "lookup": kb.lookup, "item_stats": kb.item_stats, "meta_info": kb.meta_info,
        "my_games": kb.my_games, "game_review": kb.game_review,
        "rift_games": kb.rift_games, "rift_review": kb.rift_review,
    }
    return handlers[name](**args)
