"""The Summoner's Rift coach: reviews, write-ups, syncing and the after-game fetch."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from ..knowledge import ToolError
from .analysis import review_rift_game, rift_trends
from .history import RiftHistory, RiftSync
from .static import RiftStatic

FETCH_DELAYS = (60, 60, 90, 120, 180, 300)


class RiftCoach:
    def __init__(self, history: RiftHistory, sync: RiftSync, static: RiftStatic,
                 known_puuid: Callable[[], str | None], sleep: Callable[[float], None] = time.sleep):
        self.history, self.sync, self.static = history, sync, static
        self.known_puuid = known_puuid
        self.sleep = sleep
        self.writer: Callable[[dict[str, Any]], str] | None = None
        self._cache: dict[str, dict[str, Any]] = {}
        self._writing: dict[str, str | None] = {}
        self.new_review: str | None = None
        self.waiting_for_game = False

    # --- reviews

    def review(self, match_id: str | None = None) -> dict[str, Any]:
        match_id = match_id or self.history.latest_id(self.known_puuid())
        if not match_id:
            raise ToolError("No League games downloaded yet. Open Review → Summoner's Rift and press Sync "
                            "(needs your Riot ID and Riot key in Settings).")
        if match_id not in self._cache:
            got = self.history.get(match_id)
            if not got:
                raise ToolError(f"League game {match_id} isn't downloaded.")
            match, timeline, puuid = got
            static = self.static.for_game(match["info"].get("gameVersion"))
            self._cache[match_id] = review_rift_game(match, timeline, puuid, static,
                                                     self.history.recording_for(match))
        return self._cache[match_id]

    def games(self, limit: int = 30) -> dict[str, Any]:
        out, reviews = [], []
        for g in self.history.list(self.known_puuid(), limit):
            try:
                r = self.review(g["match_id"])
            except (ToolError, ValueError, KeyError, TypeError):
                out.append(g)
                continue
            reviews.append(r)
            out.append({**g, "champion_name": r["champion_name"], "role": r["role"], "kills": r["kills"],
                        "deaths": r["deaths"], "assists": r["assists"], "cs": r["cs"], "duration": r["duration"],
                        "ddragon": r["ddragon"], "issues": sum(p["kind"] == "bad" for p in r["findings"])})
        ranked = [r for r in reviews if r["queue_id"] in (420, 440)]
        return {"games": out, "trends": rift_trends(ranked or reviews), "sync": self.sync.status,
                "new_review": self.new_review, "waiting": self.waiting_for_game}

    # --- write-ups

    def writeup(self, match_id: str) -> dict[str, Any]:
        if match_id in self._writing and self._writing[match_id] is None:
            return {"status": "writing"}
        text = self.history.writeup(match_id)
        if text:
            return {"status": "done", "text": text}
        if self._writing.get(match_id):
            return {"status": "error", "error": self._writing[match_id]}
        return {"status": "none" if self.writer else "off"}

    def write_now(self, match_id: str) -> dict[str, Any]:
        if not self.writer:
            raise ToolError("Add your Claude API key in Settings for written reviews.")
        if match_id in self._writing and self._writing[match_id] is None:
            return {"status": "writing"}
        review = self.review(match_id)
        self._writing[match_id] = None

        def work() -> None:
            try:
                text = self.writer(review)
                if not text:
                    raise ToolError("Claude returned an empty review.")
                self.history.save_writeup(match_id, text)
                self._writing.pop(match_id, None)
            except Exception as e:  # noqa: BLE001 - shown in the UI
                self._writing[match_id] = str(e)

        threading.Thread(target=work, daemon=True).start()
        return {"status": "writing"}

    # --- syncing and the game watcher

    def sync_now(self) -> dict[str, Any]:
        try:
            return self.sync.sync()
        except Exception as e:  # noqa: BLE001
            raise ToolError(str(e)) from None

    def sync_in_background(self) -> bool:
        if self.sync.status["running"]:
            return False
        threading.Thread(target=self.sync.sync_quietly, daemon=True).start()
        return True

    def after_game(self, recording: dict[str, Any]) -> None:
        """Save what was recorded during the game, then fetch the game once Riot publishes it."""
        body = {"snapshots": recording.get("snapshots") or [], "events": recording.get("events") or []}
        if body["snapshots"] or body["events"]:
            self.history.save_recording(recording.get("started_at") or time.time(),
                                        recording.get("ended_at") or time.time(), recording.get("riot_id"), body)
        threading.Thread(target=self._fetch_finished_game, daemon=True).start()

    def _fetch_finished_game(self) -> None:
        before = {g["match_id"] for g in self.history.list(self.known_puuid(), 50)}
        self.waiting_for_game = True
        try:
            for delay in FETCH_DELAYS:
                self.sleep(delay)
                self.sync.sync_quietly(count=5)
                new = [g["match_id"] for g in self.history.list(self.known_puuid(), 50) if g["match_id"] not in before]
                if new:
                    self.new_review = new[0]
                    if self.writer and not self.history.writeup(new[0]):
                        try:
                            self.write_now(new[0])
                        except (ToolError, ValueError, KeyError):
                            pass
                    return
                if self.sync.status.get("error"):
                    return
        finally:
            self.waiting_for_game = False

    # --- for IRIS's chat tools

    def tool_games(self, limit: int = 10) -> dict[str, Any]:
        data = self.games(max(1, min(limit, 30)))
        if not data["games"]:
            raise ToolError("No League games downloaded yet (Review → Summoner's Rift → Sync).")
        return {"trends": data["trends"],
                "games": [{k: g.get(k) for k in ("match_id", "queue", "champion_name", "role", "win", "kills",
                                                 "deaths", "assists", "cs", "duration", "issues")}
                          for g in data["games"]]}

    def tool_review(self, match_id: str | None = None) -> dict[str, Any]:
        r = self.review(match_id)
        slim = {k: v for k, v in r.items() if k not in ("teams",)}
        slim["sections"] = []
        for s in r["sections"]:
            s = dict(s)
            s.pop("diff", None)
            s.pop("kills", None)
            slim["sections"].append(s)
        slim["teams"] = [{k: p[k] for k in ("you", "team", "champion_name", "role", "kills", "deaths", "assists",
                                            "cs", "gold", "damage", "vision")} for p in r["teams"]]
        return slim
