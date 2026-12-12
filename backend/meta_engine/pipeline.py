"""The full data refresh: static data -> crawl -> build. Used by the CLI and the IRIS app."""

from __future__ import annotations

import json
from typing import Callable

from . import export, static_data
from .crawler import crawl_matches, refresh_players
from .riot_client import RiotClient
from .storage import Store
from .config import Settings

Log = Callable[[str], None]


def refresh_static(settings: Settings, set_name: str | None = None, log: Log = print) -> dict:
    log("Downloading game data from Community Dragon…")
    raw = static_data.download_raw(settings.cdragon_channel)
    catalog = static_data.set_catalog(raw)
    settings.sets_path.parent.mkdir(parents=True, exist_ok=True)
    settings.sets_path.write_text(json.dumps(catalog, indent=1, ensure_ascii=False), encoding="utf-8")
    known = [s["mutator"] for s in catalog]
    mutator = set_name or settings.game_set or known[0]
    if settings.game_set and not set_name and settings.game_set not in known:
        log(f"{settings.game_set} isn't in the game files yet; using {known[0]}.")
        mutator = known[0]
    static = static_data.build_static(raw, mutator, settings.cdragon_channel)
    static_data.save(static, settings.static_path)
    log(f"{mutator}: {len(static['champions'])} champions, {len(static['traits'])} traits, "
        f"{len(static['augments'])} augments.")
    return static


def crawl(settings: Settings, log: Log = print) -> dict:
    client = RiotClient(settings)
    store = Store(settings.db_path)
    try:
        log(f"Reading the {settings.platform.upper()} Master+ ladder…")
        players = refresh_players(client, store, settings, log)
        log(f"{players} players. Fetching their recent ranked games…")
        result = crawl_matches(client, store, settings, log)
        log(f"{result['new_matches']} new games ({store.counts()['matches']} stored in total).")
        return result
    finally:
        store.close()


def build(settings: Settings, patch: str | None = None, log: Log = print) -> dict:
    static = static_data.load(settings.static_path)
    store = Store(settings.db_path)
    try:
        log("Building the tier list and comp guides…")
        meta = export.build_meta(store, static, settings, patch, log=log)
    finally:
        store.close()
    export.save(meta, settings.meta_path)
    log(f"Done: {len(meta['comps'])} comps from {meta['sample']['matches']} games.")
    return meta


def update(settings: Settings, set_name: str | None = None, patch: str | None = None,
           log: Log = print) -> dict:
    static = refresh_static(settings, set_name, log)
    crawl(settings, log)
    if not set_name and not settings.game_set:
        # The newest set in the game files can be test-server-only content. Trust what real
        # ranked games are being played on.
        store = Store(settings.db_path)
        live = store.latest_set()
        store.close()
        if live and live != static["set"]:
            log(f"Ranked games are on {live}; switching game data to it.")
            refresh_static(settings, live, log)
    return build(settings, patch, log)
