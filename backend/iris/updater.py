"""Runs the data refresh (static data -> crawl -> build) in the background for the app."""

from __future__ import annotations

import threading
import time
import traceback
from collections import deque
from typing import Any, Callable

from meta_engine import pipeline
from meta_engine.config import Settings
from meta_engine.riot_client import RiotAuthError

STALE_AFTER_HOURS = 20


class Updater:
    def __init__(self, settings_factory: Callable[[], Settings],
                 run: Callable[..., Any] = pipeline.update):
        self.settings_factory = settings_factory
        self._run = run
        self._lock = threading.Lock()
        self.running = False
        self.log: deque[str] = deque(maxlen=200)
        self.error: str | None = None
        self.finished_at: float | None = None
        self._thread: threading.Thread | None = None

    def status(self) -> dict[str, Any]:
        return {"running": self.running, "log": list(self.log)[-40:], "error": self.error,
                "finished_at": self.finished_at}

    def start(self, static_only: bool = False) -> bool:
        with self._lock:
            if self.running:
                return False
            self.running, self.error = True, None
            self.log.clear()
            self._thread = threading.Thread(target=self._work, args=(static_only,), daemon=True)
            self._thread.start()
            return True

    def _say(self, line: str) -> None:
        self.log.append(line.strip())

    def _work(self, static_only: bool) -> None:
        settings = self.settings_factory()
        try:
            if static_only:
                pipeline.refresh_static(settings, log=self._say)
            elif not settings.api_key:
                self.error = "Add your Riot API key in Settings to fetch games."
            else:
                self._run(settings, log=self._say)
        except RiotAuthError as e:
            self.error = str(e)
        except Exception as e:  # report anything else to the UI rather than dying silently
            self.error = f"{type(e).__name__}: {e}"
            self._say(traceback.format_exc(limit=-4))
        finally:
            self.running = False
            self.finished_at = time.time()

    def wait(self, timeout: float | None = None) -> None:
        if self._thread:
            self._thread.join(timeout)

    def needs_update(self, generated_at: float | None) -> bool:
        return generated_at is None or time.time() - generated_at > STALE_AFTER_HOURS * 3600
