"""Crawls recent ranked TFT games of high-elo players into the local store."""

from __future__ import annotations

import time
from typing import Callable

from .config import RANKED_TFT_QUEUE_ID, Settings
from .riot_client import RiotClient
from .storage import Store


def refresh_players(client: RiotClient, store: Store, settings: Settings,
                    log: Callable[[str], None] = print) -> int:
    total = 0
    for tier in settings.tiers:
        entries = client.league_entries(tier)
        for e in entries:
            puuid = e.get("puuid")
            if not puuid and e.get("summonerId"):
                puuid = client.puuid_for_summoner(e["summonerId"])
            if puuid:
                store.upsert_player(puuid, tier, e.get("leaguePoints"))
                total += 1
        store.commit()
        log(f"  {tier}: {len(entries)} players")
    return total


def crawl_matches(client: RiotClient, store: Store, settings: Settings,
                  log: Callable[[str], None] = print) -> dict[str, int]:
    start_time = int(time.time()) - settings.lookback_days * 86400
    players = store.players_to_crawl(settings.player_refresh_hours, settings.max_players)
    stats = {"players": 0, "new_matches": 0, "skipped": 0}
    log(f"  crawling {len(players)} players (last {settings.lookback_days} days, "
        f"up to {settings.matches_per_player} games each)")
    for n, puuid in enumerate(players, 1):
        for match_id in client.match_ids(puuid, settings.matches_per_player, start_time):
            if store.known_match(match_id):
                continue
            match = client.match(match_id)
            if not match:
                store.skip_match(match_id, "not found")
                stats["skipped"] += 1
                continue
            info = match.get("info", {})
            if info.get("queue_id") != RANKED_TFT_QUEUE_ID:
                store.skip_match(match_id, f"queue {info.get('queue_id')}")
                stats["skipped"] += 1
                continue
            store.add_match(match)
            stats["new_matches"] += 1
        store.mark_crawled(puuid)
        store.commit()
        stats["players"] += 1
        if n % 25 == 0:
            log(f"  {n}/{len(players)} players, {stats['new_matches']} new matches")
    return stats
