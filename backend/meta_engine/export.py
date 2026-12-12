"""Builds meta.json: the tier list, comp guides and item tables the desktop app reads."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable

from .analysis.comps import build_comps
from .analysis.explorer import build_explorer
from .analysis.items import unit_item_tables
from .config import Settings
from .storage import Store

# If the newest patch has fewer games than this, the previous patch is mixed in.
MIN_PATCH_MATCHES = 300


def comp_min_games(n_boards: int, settings: Settings) -> int:
    """How many games a comp needs to be listed: fewer when there's little data, up to min_comp_games."""
    return max(1, min(settings.min_comp_games, max(settings.min_comp_games_floor, n_boards // 150)))


def choose_patches(store: Store, set_core_name: str | None, patch: str | None) -> list[str]:
    if patch:
        return [patch]
    counts = store.patch_counts(set_core_name)
    if not counts:
        return []
    chosen, total = [], 0
    for p, n in reversed(counts):
        chosen.append(p)
        total += n
        if total >= MIN_PATCH_MATCHES or len(chosen) == 2:
            break
    return chosen


def build_meta(store: Store, static: dict[str, Any], settings: Settings, patch: str | None = None,
               log: Callable[[str], None] = print) -> dict[str, Any]:
    set_name = store.latest_set()
    if set_name and set_name != static["set"]:
        log(f"  warning: newest matches are {set_name} but static data is {static['set']}. "
            f"Run `static --set {set_name}` to refresh it.")
    patches = choose_patches(store, static["set"], patch)
    boards = list(store.boards(patches, static["set"]))
    log(f"  {len(boards)} boards ({len(boards) // 8} matches) from patch(es) {', '.join(patches) or '-'}")

    min_games = comp_min_games(len(boards), settings)
    comps = build_comps(boards, static, min_games, settings.prior_weight)
    return {
        "generated_at": int(time.time()),
        "set": static["set"],
        "patches": patches,
        "sample": {"boards": len(boards), "matches": len(boards) // 8,
                   "platform": settings.platform, "tiers": list(settings.tiers), "min_rank": settings.min_rank},
        "method": {
            "score": f"average placement shrunk toward 4.5 with {settings.prior_weight:g} prior games",
            "tiers": "S < 4.05 <= A < 4.3 <= B < 4.5 <= C < 4.7 <= D",
            "min_comp_games": min_games,
        },
        "comps": comps,
        "unit_items": unit_item_tables(boards, static, settings.prior_weight),
        "explorer": build_explorer(boards, static, comps, settings.prior_weight),
    }


def save(meta: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(meta, indent=1, ensure_ascii=False), encoding="utf-8")
