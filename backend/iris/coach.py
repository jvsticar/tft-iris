"""Post-game coach: ties your match history, the reviews and the game watcher together."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from .games import AccountError, GameHistory, GameSync
from .knowledge import Knowledge, ToolError
from .review import review_game, trends

# After a game ends Riot's API takes a few minutes to publish it.
FETCH_DELAYS = (45, 60, 90, 120, 180, 300)


class Coach:
    def __init__(self, kb: Knowledge, history: GameHistory, sync: GameSync,
                 sleep: Callable[[float], None] = time.sleep):
        self.kb = kb
        self.history = history
        self.sync = sync
        self.sleep = sleep
        self._cache: dict[tuple, dict[str, Any]] = {}
        self.new_review: str | None = None   # match id of a freshly fetched game, for the UI banner
        self.waiting_for_game = False
        # Writes a review as prose (set by the app to IRIS's Claude call); None turns write-ups off.
        self.writer: Callable[[dict[str, Any]], str] | None = None
        self._writing: dict[str, str | None] = {}   # match id -> None while writing, or the error
        kb.coach = self

    # ----------------------------------------------------------- reviews

    def _meta_stamp(self) -> Any:
        meta = self.kb._meta.get()
        return (meta or {}).get("generated_at")

    def review(self, match_id: str | None = None) -> dict[str, Any]:
        puuid = self.sync.known_puuid()
        match_id = match_id or self.history.latest_id(puuid)
        if not match_id:
            raise ToolError("No games downloaded yet. Open the Games tab and press Sync (needs your Riot ID "
                            "and Riot key in Settings).")
        key = (match_id, self._meta_stamp(), self.kb.in_game)
        if key not in self._cache:
            got = self.history.get(match_id)
            if not got:
                raise ToolError(f"Game {match_id} isn't downloaded.")
            match, owner = got
            self._cache[key] = review_game(match, owner, self.kb.static, self.kb._meta.get(),
                                           self.history.recording_for(match), self.kb.in_game,
                                           vision=self.history.vision_for(match))
        return self._cache[key]

    # ----------------------------------------------------------- write-ups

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
        """Write (or rewrite) a game's review in the background."""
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

    def _auto_write(self, match_id: str) -> None:
        if self.writer and not self.history.writeup(match_id):
            try:
                self.write_now(match_id)
            except (ToolError, ValueError, KeyError):
                pass

    def games(self, limit: int = 30) -> dict[str, Any]:
        puuid = self.sync.known_puuid()
        rows = self.history.list(puuid, limit)
        out, reviews = [], []
        for g in rows:
            try:
                r = self.review(g["match_id"])
            except (ToolError, ValueError, KeyError):
                out.append({**g, "comp": None})
                continue
            reviews.append(r)
            out.append({**g, "comp": (r["comp"] or {}).get("name"), "carry": r["carry"],
                        "board": [{"unit": u["unit"], "star": u["star"], "items": u["items"]} for u in r["board"]],
                        "level": r["level"], "issues": sum(f["kind"] == "bad" for f in r["findings"])})
        return {"games": out, "trends": trends([r for r in reviews if r["queue"] == "Ranked"] or reviews),
                "sync": self.sync.status, "new_review": self.new_review, "waiting": self.waiting_for_game}

    # ------------------------------------------------------------ syncing

    def sync_now(self) -> dict[str, Any]:
        try:
            return self.sync.sync()
        except AccountError as e:
            raise ToolError(str(e)) from None

    def sync_in_background(self) -> bool:
        if self.sync.status["running"]:
            return False
        threading.Thread(target=self.sync.sync_quietly, daemon=True).start()
        return True

    def after_game(self, recording: dict[str, Any]) -> None:
        """Called when the watcher sees a game end: save the recording, then fetch the game."""
        if recording.get("snapshots") or recording.get("vision"):
            self.history.save_recording(recording.get("started_at") or time.time(), recording["ended_at"],
                                        recording.get("riot_id"), recording.get("snapshots") or [],
                                        recording.get("vision"))
        threading.Thread(target=self._fetch_finished_game, daemon=True).start()

    def _fetch_finished_game(self) -> None:
        def ids() -> list[str]:
            return [g["match_id"] for g in self.history.list(self.sync.known_puuid(), 50)]

        before = set(ids())
        self.waiting_for_game = True
        try:
            for delay in FETCH_DELAYS:
                self.sleep(delay)
                self.sync.sync_quietly(count=5)
                new = [m for m in ids() if m not in before]
                if new:
                    self.new_review = new[0]
                    self._auto_write(new[0])
                    return
                if self.sync.status.get("error"):
                    return
        finally:
            self.waiting_for_game = False

    # ------------------------------------------------------------ for IRIS

    def tool_my_games(self, limit: int = 10) -> dict[str, Any]:
        data = self.games(max(1, min(limit, 30)))
        if not data["games"]:
            raise ToolError("No games downloaded yet. The player needs their Riot ID and Riot key in Settings, "
                            "then Sync in the Games tab.")
        return {"trends": data["trends"],
                "games": [{k: g.get(k) for k in ("match_id", "queue", "placement", "comp", "level", "issues")}
                          | {"carry": (g.get("carry") or {}).get("name")} for g in data["games"]]}

    def tool_game_review(self, match_id: str | None = None) -> dict[str, Any]:
        r = dict(self.review(match_id))
        r["board"] = [f"{u['star']}★ {u['name']}" + (f" ({', '.join(u['item_names'])})" if u["item_names"] else "")
                      for u in r["board"]]
        r["lobby"] = [{k: v for k, v in p.items() if k != "units"} for p in r["lobby"]]
        return r
