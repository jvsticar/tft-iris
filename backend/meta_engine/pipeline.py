"""The full data refresh: static data -> crawl -> build. Used by the CLI and the IRIS app."""

from __future__ import annotations

import json
from typing import Callable

from . import ddragon, export, static_data
from .analysis import infer
from .crawler import crawl_matches, refresh_players
from .riot_client import RiotClient
from .storage import Store
from .config import Settings

Log = Callable[[str], None]


def refresh_static(settings: Settings, set_name: str | None = None, log: Log = print,
                   dd_download: Callable[[], dict] | None = None) -> dict:
    log("Downloading game data from Community Dragon…")
    raw = static_data.download_raw(settings.cdragon_channel)
    catalog = static_data.set_catalog(raw)
    for c in catalog:
        c["source"] = "cdragon"

    # Riot's Data Dragon publishes a new set on launch day, often before Community Dragon does.
    dd = None
    try:
        log("Checking Riot's Data Dragon for a newer set…")
        dd = (dd_download or ddragon.download)()
        entry = ddragon.catalog_entry(dd)
        if entry and entry["mutator"] not in {c["mutator"] for c in catalog}:
            catalog.insert(0, entry)
    except Exception as e:  # noqa: BLE001 - optional source; Community Dragon still works
        log(f"  Data Dragon unavailable ({e}).")
    catalog.sort(key=lambda c: -(c.get("number") or 0))

    settings.sets_path.parent.mkdir(parents=True, exist_ok=True)
    settings.sets_path.write_text(json.dumps(catalog, indent=1, ensure_ascii=False), encoding="utf-8")
    known = {c["mutator"]: c for c in catalog}
    mutator = set_name or settings.game_set or catalog[0]["mutator"]
    if mutator not in known:
        log(f"{mutator} isn't published yet; using {catalog[0]['mutator']}.")
        mutator = catalog[0]["mutator"]

    if known[mutator]["source"] == "ddragon" and dd is not None:
        previous = static_data.load(settings.static_path) if settings.static_path.exists() else None
        recipes = static_data.build_static(raw, static_data.standard_sets(raw)[0])["items"]
        static = ddragon.build_static(dd, recipes, previous)
        log(f"{mutator} from Riot's Data Dragon ({dd['version']}). It doesn't list champion traits: "
            + ("kept the ones worked out from ranked games." if static["traits_inferred"] else
               "they'll be worked out from ranked games after the next crawl (needs a Riot key)."))
    else:
        static = static_data.build_static(raw, mutator, settings.cdragon_channel)
    static_data.save(static, settings.static_path)
    log(f"{mutator}: {len(static['champions'])} champions, {len(static['traits'])} traits, "
        f"{len(static['augments'])} augments.")
    return static


def crawl(settings: Settings, log: Log = print) -> dict:
    client = RiotClient(settings)
    store = Store(settings.db_path)
    try:
        log(f"Reading the {settings.platform.upper()} ladder ({settings.min_rank.title()}+)…")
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
        if static.get("source") == "ddragon":
            boards = list(store.boards(None, static["set"]))
            if boards:
                result = infer.infer(boards, static)
                infer.apply(static, result)
                static_data.save(static, settings.static_path)
                log(f"Worked out traits for {result['champions_covered']}/{result['champions_total']} champions "
                    f"from {result['games']} games.")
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
