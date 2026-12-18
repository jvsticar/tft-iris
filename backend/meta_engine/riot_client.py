"""Minimal Riot API client for TFT with rate limiting and retries.

Uses only the standard library so it runs anywhere Python does.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from typing import Any, Callable

from .config import Settings


class RiotAuthError(RuntimeError):
    """401/403: missing, invalid or expired API key (development keys expire every 24 h)."""


class RiotApiError(RuntimeError):
    pass


class RateLimiter:
    """Sliding-window limiter enforcing several (max_requests, window_seconds) limits at once."""

    def __init__(self, limits, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self.limits = [(n, w, deque()) for n, w in limits]
        self.clock = clock
        self.sleep = sleep

    def acquire(self) -> None:
        while True:
            now = self.clock()
            wait = 0.0
            for max_n, window, stamps in self.limits:
                while stamps and stamps[0] <= now - window:
                    stamps.popleft()
                if len(stamps) >= max_n:
                    wait = max(wait, stamps[0] + window - now)
            if wait <= 0:
                for _, _, stamps in self.limits:
                    stamps.append(now)
                return
            self.sleep(wait + 0.01)


# A transport takes (url, headers) and returns (status, headers, body_bytes).
Transport = Callable[[str, dict[str, str]], tuple[int, dict[str, str], bytes]]


def urllib_transport(url: str, headers: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), e.read() or b""


class RiotClient:
    MAX_RETRIES = 5

    def __init__(self, settings: Settings, transport: Transport = urllib_transport,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic):
        self.settings = settings
        self.transport = transport
        self.sleep = sleep
        self.clock = clock
        self._limiters: dict[str, RateLimiter] = {}
        self.request_count = 0

    def _limiter(self, host: str) -> RateLimiter:
        if host not in self._limiters:
            self._limiters[host] = RateLimiter(self.settings.rate_limits, self.clock, self.sleep)
        return self._limiters[host]

    def _get(self, routing: str, path: str, params: dict[str, Any] | None = None) -> Any:
        host = f"{routing}.api.riotgames.com"
        query = "?" + urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v is not None}) if params else ""
        url = f"https://{host}{path}{query}"
        headers = {
            "X-Riot-Token": self.settings.api_key or "RGAPI-placeholder",
            "User-Agent": "tft-meta-engine",
        }
        for attempt in range(self.MAX_RETRIES):
            self._limiter(host).acquire()
            self.request_count += 1
            status, resp_headers, body = self.transport(url, headers)
            if status == 200:
                return json.loads(body)
            if status == 404:
                return None
            if status in (401, 403):
                try:
                    reason = json.loads(body)["status"]["message"]
                except (ValueError, KeyError, TypeError):
                    reason = "no details"
                raise RiotAuthError(
                    f"Riot API refused the key ({status}: {reason}). Development keys expire after "
                    "24 hours: regenerate it at developer.riotgames.com, or apply for a personal key."
                )
            if status == 429:
                retry_after = {k.lower(): v for k, v in resp_headers.items()}.get("retry-after")
                self.sleep(float(retry_after) if retry_after else 10.0)
                continue
            if status >= 500:
                self.sleep(2 ** attempt)
                continue
            raise RiotApiError(f"Riot API error {status} for {path}: {body[:200]!r}")
        raise RiotApiError(f"Gave up on {path} after {self.MAX_RETRIES} attempts")

    # ---- endpoints

    def league_entries(self, tier: str) -> list[dict[str, Any]]:
        """Players in an apex tier (challenger / grandmaster / master) of ranked TFT."""
        data = self._get(self.settings.platform, f"/tft/league/v1/{tier}", {"queue": "RANKED_TFT"})
        return (data or {}).get("entries", [])

    def league_entries_page(self, tier: str, division: str, page: int) -> list[dict[str, Any]]:
        """One page (up to ~200 players) of a non-apex tier, e.g. DIAMOND I."""
        data = self._get(self.settings.platform, f"/tft/league/v1/entries/{tier}/{division}",
                         {"queue": "RANKED_TFT", "page": page})
        return data if isinstance(data, list) else []

    def puuid_for_summoner(self, summoner_id: str) -> str | None:
        data = self._get(self.settings.platform, f"/tft/summoner/v1/summoners/{summoner_id}")
        return (data or {}).get("puuid")

    def match_ids(self, puuid: str, count: int = 20, start_time: int | None = None) -> list[str]:
        return self._get(
            self.settings.region,
            f"/tft/match/v1/matches/by-puuid/{puuid}/ids",
            {"start": 0, "count": count, "startTime": start_time},
        ) or []

    def account_by_riot_id(self, game_name: str, tag_line: str) -> dict[str, Any] | None:
        """Riot ID (Name#TAG) -> account with puuid. Account routing has no 'sea' host."""
        routing = "asia" if self.settings.region == "sea" else self.settings.region
        path = (f"/riot/account/v1/accounts/by-riot-id/{urllib.parse.quote(game_name, safe='')}/"
                f"{urllib.parse.quote(tag_line, safe='')}")
        return self._get(routing, path)

    def match(self, match_id: str) -> dict[str, Any] | None:
        return self._get(self.settings.region, f"/tft/match/v1/matches/{match_id}")

    # ---- League of Legends (Summoner's Rift reviews)

    def lol_match_ids(self, puuid: str, count: int = 20, start_time: int | None = None) -> list[str]:
        return self._get(self.settings.region, f"/lol/match/v5/matches/by-puuid/{puuid}/ids",
                         {"start": 0, "count": count, "startTime": start_time}) or []

    def lol_match(self, match_id: str) -> dict[str, Any] | None:
        return self._get(self.settings.region, f"/lol/match/v5/matches/{match_id}")

    def lol_timeline(self, match_id: str) -> dict[str, Any] | None:
        """Every player's position, gold, XP and CS each minute, plus every event (kills, wards,
        objectives, item purchases, skill-ups)."""
        return self._get(self.settings.region, f"/lol/match/v5/matches/{match_id}/timeline")
