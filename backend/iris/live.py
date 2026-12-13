"""Game detection and recorder, using Riot's official Live Client Data API.

While a game runs, the game client serves https://127.0.0.1:2999/liveclientdata/ on your own
PC. IRIS polls it to know when a TFT game starts and ends (to switch on Riot's in-game rules
and show the overlay), and every few seconds saves what it exposes about you (game time, level,
gold, health) so the post-game review can show a timeline. Nothing is sent anywhere.

The API only describes your own player. IRIS never reads game memory; the optional screen reader
(vision.py) reads gold, round and augment cards from your screen for the post-game review only.
"""

from __future__ import annotations

import base64
import json
import ssl
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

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


# League modes, i.e. "not TFT" when the game reports them.
LEAGUE_MODES = {"CLASSIC", "ARAM", "URF", "ARURF", "ONEFORALL", "NEXUSBLITZ", "ULTBOOK", "CHERRY", "PRACTICETOOL",
                "TUTORIAL", "SWIFTPLAY", "STRAWBERRY", "KINGPORO", "DOOMBOTSTEEMO", "SNOWURF"}
IN_GAME_PHASES = {"GameStart", "InProgress", "Reconnect"}


def _lcu_from_cmdline(args: list[str]) -> tuple[int, str] | None:
    port = token = None
    for a in args:
        if a.startswith("--app-port="):
            port = a.split("=", 1)[1]
        elif a.startswith("--remoting-auth-token="):
            token = a.split("=", 1)[1]
    return (int(port), token) if port and port.isdigit() and token else None


def _lcu_from_lockfile(text: str) -> tuple[int, str] | None:
    # name:pid:port:password:protocol
    parts = text.strip().split(":")
    return (int(parts[2]), parts[3]) if len(parts) >= 5 and parts[2].isdigit() else None


LOCKFILES = [Path(r"C:\Riot Games\League of Legends\lockfile"), Path(r"D:\Riot Games\League of Legends\lockfile")]
# Where the Riot Client records League's install folder (for installs outside the default path).
PRODUCT_SETTINGS = Path(r"C:\ProgramData\Riot Games\Metadata\league_of_legends.live"
                        r"\league_of_legends.live.product_settings.yaml")
GAME_PROCESS = "league of legends.exe"


def install_dir_from_settings(text: str) -> Path | None:
    """product_install_full_path from the Riot Client's product settings (YAML, read without a parser)."""
    for line in text.splitlines():
        key, _, value = line.strip().partition(":")
        if key.strip() == "product_install_full_path" and value.strip():
            return Path(value.strip().strip("\"'"))
    return None


def lockfile_candidates(settings_file: Path = PRODUCT_SETTINGS) -> list[Path]:
    out = []
    try:
        if settings_file.exists():
            d = install_dir_from_settings(settings_file.read_text(errors="ignore"))
            if d:
                out.append(d / "lockfile")
    except OSError:
        pass
    return out + [p for p in LOCKFILES if p not in out]


def game_process_running() -> bool | None:
    """Whether the game itself (League of Legends.exe, which also runs TFT) is open; None if unknown."""
    try:
        import psutil
    except ImportError:
        return None
    try:
        return any((p.info.get("name") or "").lower() == GAME_PROCESS for p in psutil.process_iter(["name"]))
    except Exception:  # noqa: BLE001
        return None


class LcuClient:
    """The League client's local API (the launcher TFT runs from). It says whether you're in a game
    and which mode, and who's signed in. Credentials come from the running client's command line
    (or its lockfile) and change every time the client starts."""

    def __init__(self, timeout: float = 1.5, rediscover_every: float = 10.0, clock: Callable[[], float] = time.time):
        self.timeout = timeout
        self.rediscover_every = rediscover_every
        self.clock = clock
        self._creds: tuple[int, str] | None = None
        self._last_discover = float("-inf")
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                                   urllib.request.HTTPSHandler(context=ctx))
        self.found = False

    def _discover(self) -> tuple[int, str] | None:
        try:
            import psutil
            for proc in psutil.process_iter(["name", "cmdline", "exe"]):
                name = (proc.info.get("name") or "").lower()
                if name.startswith("leagueclientux"):
                    creds = _lcu_from_cmdline(proc.info.get("cmdline") or [])
                    if creds:
                        return creds
                    exe = proc.info.get("exe")
                    if exe:
                        lock = Path(exe).parent / "lockfile"
                        if lock.exists():
                            return _lcu_from_lockfile(lock.read_text())
        except Exception:  # noqa: BLE001 - psutil missing or access denied: try the lockfile
            pass
        for lock in lockfile_candidates():
            try:
                if lock.exists():
                    return _lcu_from_lockfile(lock.read_text())
            except OSError:
                pass
        return None

    def get(self, path: str) -> Any:
        now = self.clock()
        if self._creds is None and now - self._last_discover >= self.rediscover_every:
            self._last_discover = now
            self._creds = self._discover()
        self.found = self._creds is not None
        if not self._creds:
            return None
        port, token = self._creds
        auth = base64.b64encode(f"riot:{token}".encode()).decode()
        req = urllib.request.Request(f"https://127.0.0.1:{port}{path}", headers={"Authorization": f"Basic {auth}"})
        try:
            with self._opener.open(req, timeout=self.timeout) as r:
                return json.loads(r.read() or b"null")
        except urllib.error.HTTPError:
            return None
        except (urllib.error.URLError, OSError, ValueError):
            self._creds = None  # client closed or restarted: find it again
            self.found = False
            return None


def session_state(session: Any) -> tuple[str | None, str | None]:
    """(phase, game mode) from /lol-gameflow/v1/session."""
    if not isinstance(session, dict):
        return None, None
    gd = session.get("gameData") or {}
    queue = gd.get("queue") or {}
    m = session.get("map") or {}
    mode = queue.get("gameMode") or m.get("gameMode") or ("TFT" if m.get("id") == 22 else None)
    return session.get("phase"), mode


class GameWatcher:
    def __init__(self, on_start: Callable[[dict[str, Any]], None], on_end: Callable[[dict[str, Any]], None],
                 client: LiveClient | None = None, lcu: LcuClient | None = None, interval: float = 3.0,
                 record_every: float = 10.0, clock: Callable[[], float] = time.time,
                 process_fn: Callable[[], bool | None] = game_process_running):
        self.process_fn = process_fn
        self.client = client or LiveClient()
        self.lcu = lcu if lcu is not None else LcuClient()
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
        self.diag: dict[str, Any] = {}

    def status(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "in_game": self.in_game, "mode": self.mode, "riot_id": self.riot_id,
                "started_at": self.started_at, "snapshots": len(self.snapshots), "diagnostics": self.diag}

    def detect(self) -> tuple[bool, str | None, str]:
        """(in a TFT game?, mode, which signal said so)."""
        phase, mode = session_state(self.lcu.get("/lol-gameflow/v1/session"))
        stats = self.client.get("/gamestats")
        live_mode = str(stats.get("gameMode") or "") if isinstance(stats, dict) else None
        self.diag = {"league_client": "found" if self.lcu.found else "not found", "phase": phase, "lcu_mode": mode,
                     "live_client": "responding" if live_mode is not None else "not responding",
                     "live_mode": live_mode, "checked_at": self.clock()}
        if phase is not None:  # the League client is the most reliable signal
            is_tft = (mode or "").upper().startswith("TFT") or (mode is None and live_mode is not None
                                                                and live_mode.upper() not in LEAGUE_MODES)
            return phase in IN_GAME_PHASES and is_tft, mode or live_mode, "league client"
        if live_mode is not None:
            # TFT's live API reports TFT, or sometimes an empty/unknown mode; League modes are excluded.
            return live_mode.upper() not in LEAGUE_MODES, live_mode or "TFT", "game client"
        # Last resort, when neither API answers (e.g. the League client couldn't be read): the game
        # process being open. It can't tell TFT from League, so it's only used without the client.
        running = self.process_fn()
        self.diag["game_process"] = {True: "running", False: "not running"}.get(running, "unknown")
        if running and not self.lcu.found:
            return True, "TFT", "game process"
        return False, None, "none"

    def _who_am_i(self) -> str | None:
        me = self.lcu.get("/lol-summoner/v1/current-summoner")
        if isinstance(me, dict) and me.get("gameName") and me.get("tagLine"):
            return f"{me['gameName']}#{me['tagLine']}"
        return riot_id_of(self.client.get("/activeplayername"))

    def poll(self) -> None:
        playing, mode, source = self.detect() if self.enabled else (False, None, "off")
        if playing:
            self._misses = 0
            now = self.clock()
            if not self.in_game:
                print(f"game watcher: TFT game detected via {source} (mode {mode})")
                self.in_game, self.mode, self.started_at = True, mode, now
                self.snapshots, self._last_record = [], float("-inf")
                self.riot_id = self._who_am_i() or self.riot_id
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
                print("game watcher: game ended")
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
