"""Your own comps: copies of meta comps you've edited, or boards built from scratch.

Saved as comps.json next to settings.json, so they survive data updates and app updates.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any

from meta_engine.config import default_data_dir

MAX_COMPS = 200
MAX_UNITS = 14          # a full level-10 board plus a few bench options
MAX_ITEMS = 3
BOARD_ROWS, BOARD_COLS = 4, 7
STYLES = ("standard", "fast-8", "fast-9", "reroll-1", "reroll-2", "reroll-3")


class CompError(ValueError):
    pass


def emblem_traits(item_ids: list[str], static: dict[str, Any]) -> list[str]:
    """Trait names granted by emblem items ('Rebel Emblem' -> 'Rebel')."""
    out = []
    for i in item_ids:
        it = static["items"].get(i)
        if it and it["kind"] == "emblem":
            out.append(re.sub(r"\s*Emblem$", "", it["name"]))
    return out


def clean_comp(data: Any, static: dict[str, Any] | None) -> dict[str, Any]:
    """Validate a comp sent by the editor and keep only known fields."""
    if not isinstance(data, dict):
        raise CompError("A comp must be an object.")
    name = str(data.get("name") or "").strip()[:60]
    if not name:
        raise CompError("Give the comp a name.")
    units_in = data.get("units")
    if not isinstance(units_in, list) or not units_in:
        raise CompError("Add at least one champion.")
    if len(units_in) > MAX_UNITS:
        raise CompError(f"At most {MAX_UNITS} champions.")
    champs = (static or {}).get("champions")
    items = (static or {}).get("items")
    units, taken = [], set()
    for u in units_in:
        if not isinstance(u, dict) or not isinstance(u.get("unit"), str):
            raise CompError("Each champion needs a unit id.")
        if champs is not None and u["unit"] not in champs:
            raise CompError(f"Unknown champion '{u['unit']}'.")
        its = u.get("items") or []
        if not isinstance(its, list) or len(its) > MAX_ITEMS or not all(isinstance(i, str) for i in its):
            raise CompError(f"At most {MAX_ITEMS} items per champion.")
        if items is not None and any(i not in items for i in its):
            raise CompError("Unknown item.")
        star = u.get("star", 2)
        if star not in (1, 2, 3, 4):
            raise CompError("Star level must be 1 to 4.")
        pos = u.get("pos")
        if pos is not None:
            if (not isinstance(pos, list) or len(pos) != 2 or not all(isinstance(p, int) and not isinstance(p, bool) for p in pos)
                    or not (0 <= pos[0] < BOARD_ROWS and 0 <= pos[1] < BOARD_COLS)):
                raise CompError("Invalid board position.")
            if tuple(pos) in taken:
                raise CompError("Two champions on the same hex.")
            taken.add(tuple(pos))
        units.append({"unit": u["unit"], "items": its, "star": star, "pos": pos,
                      "carry": bool(u.get("carry"))})
    style = data.get("style") if data.get("style") in STYLES else "standard"
    base = data.get("base")
    return {
        "name": name,
        "base": base if isinstance(base, str) else None,
        "units": units,
        "style": style,
        "notes": str(data.get("notes") or "")[:4000],
    }


class CustomComps:
    def __init__(self, path: Path | None = None):
        self.path = path or default_data_dir().parent / "comps.json"
        self._lock = threading.Lock()

    def all(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        return data.get("comps", []) if isinstance(data, dict) else []

    def get(self, comp_id: str) -> dict[str, Any] | None:
        return next((c for c in self.all() if c["id"] == comp_id), None)

    def _write(self, comps: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"comps": comps}, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)

    def save(self, data: dict[str, Any], static: dict[str, Any] | None) -> dict[str, Any]:
        comp = clean_comp(data, static)
        with self._lock:
            comps = self.all()
            comp_id = data.get("id")
            existing = next((c for c in comps if c["id"] == comp_id), None) if isinstance(comp_id, str) else None
            if existing:
                existing.update(comp, updated_at=int(time.time()))
                comp = existing
            else:
                if len(comps) >= MAX_COMPS:
                    raise CompError(f"You already have {MAX_COMPS} comps; delete some first.")
                comp = {"id": "my-" + secrets.token_hex(4), **comp,
                        "created_at": int(time.time()), "updated_at": int(time.time())}
                comps.append(comp)
            self._write(comps)
        return comp

    def delete(self, comp_id: str) -> bool:
        with self._lock:
            comps = self.all()
            kept = [c for c in comps if c["id"] != comp_id]
            if len(kept) == len(comps):
                return False
            self._write(kept)
            return True
