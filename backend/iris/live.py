"""Game detection and recorder, using Riot's official Live Client Data API.

While a game runs, the game client serves https://127.0.0.1:2999/liveclientdata/ on your own
PC. IRIS polls it to know when a TFT game starts and ends (to switch on Riot's in-game rules
and show the overlay), and every few seconds saves what it exposes about you (game time, level,
gold, health) so the post-game review can show a timeline. Nothing is sent anywhere.

The API only describes your own player. IRIS never reads the screen or game memory.
"""

from __future__ import annotations

import json
import ssl
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable

LIVE_URL = "https://127.0.0.1:2999/liveclientdata"
MAX_SNAPSHOTS = 1500  # ~4 hours at one per 10 s


class LiveClient:
    def __init__(self, base: str = LIVE_URL, timeout: float = 1.0):
        self.base = base
        self.timeout = timeout
        # The game serves a self-signed certificate on localhost only.
        self._ctx = ssl.create_default_context()
        self._ctx.check_hostname = False
        self._ctx.verify_mode = ssl.CERT_NONE
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                                   urllib.request.HTTPSHandler(context=self._ctx))

    def get(self, path: str) -> Any:
        try:
            with self._opener.open(self.base + path, timeout=self.timeout) as r:
                return json.loads(r.read() or b"null")
        except (urllib.error.URLError, OSError, ValueError):
            return None


def snapshot(data: dict[str, Any]) -> dict[str, Any]:
    """The parts of allgamedata the review uses, when the game provides them."""
    ap = data.get("activePlayer") or {}
    gd = data.get("gameData") or {}
    stats = ap.get("championStats") or {}
    snap = {"game_time": gd.get("gameTime"), "level": ap.get("level"), "gold": ap.get("currentGold"),
            "health": stats.get("currentHealth")}
    return {k: (round(v, 1) if isinstance(v, float) else v) for k, v in snap.items() if v is not None}


def riot_id_of(data: Any) -> str | None:
    if isinstance(data, str) and "#" in data:
        return data
    if isinstance(data, dict):
        ap = data.get("activePlayer") or data
        rid = ap.get("riotId")
        if rid:
            return rid
    return None


class GameWatcher:
    def __init__(self, on_start: Callable[[dict[str, Any]], None], on_end: Callable[[dict[str, Any]], None],
                 client: LiveClient | None = None, interval: float = 3.0, record_every: float = 10.0,
                 clock: Callable[[], float] = time.time):
        self.client = client or LiveClient()
        self.on_start, self.on_end = on_start, on_end
        self.interval, self.record_every = interval, record_every
        self.clock = clock
        self.enabled = True
        self.in_game = False
        self.mode: str | None = None
        self.riot_id: str | None = None
        self.started_at: float | None = None
        self.snapshots: list[dict[str, Any]] = []
        self._last_record = 0.0
        self._misses = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def status(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "in_game": self.in_game, "mode": self.mode, "riot_id": self.riot_id,
                "started_at": self.started_at, "snapshots": len(self.snapshots)}

    def poll(self) -> None:
        stats = self.client.get("/gamestats") if self.enabled else None
        if stats and isinstance(stats, dict):
            self._misses = 0
            mode = str(stats.get("gameMode") or "")
            if not mode.upper().startswith("TFT"):
                return  # a League game: none of IRIS's business
            now = self.clock()
            if not self.in_game:
                self.in_game, self.mode, self.started_at = True, mode, now
                self.snapshots, self._last_record = [], float("-inf")
                self.riot_id = riot_id_of(self.client.get("/activeplayername")) or self.riot_id
                self.on_start(self.status())
            if now - self._last_record >= self.record_every and len(self.snapshots) < MAX_SNAPSHOTS:
                self._last_record = now
                data = self.client.get("/allgamedata")
                if isinstance(data, dict):
                    self.riot_id = self.riot_id or riot_id_of(data)
                    snap = snapshot(data)
                    if snap:
                        self.snapshots.append(snap)
        elif self.in_game:
            self._misses += 1
            if self._misses >= 2:  # two misses in a row, not a blip
                self.in_game = False
                self.on_end({**self.status(), "ended_at": self.clock(), "snapshots": self.snapshots})
                self.snapshots = []

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.poll()
            except Exception as e:  # noqa: BLE001 - never let the watcher die
                print(f"game watcher: {e}")

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="game-watcher", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
