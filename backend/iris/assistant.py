"""The IRIS conversation loop on the Claude Messages API.

Streams IRIS's reply token by token, runs her tool calls against local data, and loops until
she's done. Yields simple event dicts that the web server forwards to the UI.
"""

from __future__ import annotations

import json
import os
import threading
from typing import Any, Callable, Iterator

import anthropic

from .knowledge import TOOL_LABELS, TOOLS, Knowledge, ToolError, run_tool, validate_input
from .persona import SYSTEM_PROMPT

MODEL = os.environ.get("IRIS_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("IRIS_EFFORT", "medium")  # low | medium | high | xhigh | max
MAX_TOOL_ROUNDS = 8
MAX_JSON_RETRIES = 2

IN_GAME_NOTE = ("A game is now in progress. In-game rules apply until told otherwise: act as a reference "
                "guide, no live commands about the player's game, no augment win rates or placements.")
OUT_OF_GAME_NOTE = "The game has ended. In-game limits no longer apply."
NO_KEY_MESSAGE = "Add your Claude API key in Settings (the gear icon) so I can answer."


class Iris:
    def __init__(self, kb: Knowledge, client: Any = None,
                 client_factory: Callable[[], Any] | None = None):
        """client: a ready Anthropic client. client_factory: builds one on demand (the app passes
        one that reads the key from Settings); it may return None when no key is configured."""
        self.kb = kb
        self._client = client
        self._client_factory = client_factory or anthropic.Anthropic
        self.messages: list[dict[str, Any]] = []
        self._pending_notes: list[str] = []
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ state

    @property
    def client(self) -> Any:
        if self._client is None:
            self._client = self._client_factory()
        return self._client

    def credentials_changed(self) -> None:
        """Rebuild the client on the next message (e.g. after a new key is saved in Settings)."""
        self._client = None

    def set_in_game(self, in_game: bool) -> None:
        if in_game != self.kb.in_game:
            self.kb.in_game = in_game
            # Delivered as a mid-conversation system message with the next user turn, which
            # keeps the cached system prompt and history intact.
            self._pending_notes.append(IN_GAME_NOTE if in_game else OUT_OF_GAME_NOTE)

    def reset(self) -> None:
        with self._lock:
            self.messages = []
            self._pending_notes = [IN_GAME_NOTE] if self.kb.in_game else []

    # ------------------------------------------------------------------- chat

    def chat(self, text: str) -> Iterator[dict[str, Any]]:
        with self._lock:
            yield from self._chat(text)

    def _request(self) -> dict[str, Any]:
        return dict(
            model=MODEL,
            max_tokens=64000,
            system=SYSTEM_PROMPT,
            tools=TOOLS,
            messages=self.messages,
            output_config={"effort": EFFORT},
            cache_control={"type": "ephemeral"},
            # If a request is declined by a safety classifier, re-run it on a fallback model.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )

    def _chat(self, text: str) -> Iterator[dict[str, Any]]:
        start = len(self.messages)
        notes, self._pending_notes = self._pending_notes, []
        self.messages.append({"role": "user", "content": text})
        for note in notes:
            self.messages.append({"role": "system", "content": note})

        def rollback() -> None:
            # Forget the whole failed turn; the mode notes go out again with the next message.
            del self.messages[start:]
            self._pending_notes = notes + self._pending_notes

        if self.client is None:
            rollback()
            yield {"type": "error", "message": NO_KEY_MESSAGE}
            return

        json_retries = 0
        rounds = 0
        while rounds < MAX_TOOL_ROUNDS:
            try:
                with self.client.beta.messages.stream(**self._request()) as stream:
                    for event in stream:
                        if event.type == "text":
                            yield {"type": "text", "text": event.text}
                        elif event.type == "content_block_start" and event.content_block.type == "tool_use":
                            name = event.content_block.name
                            yield {"type": "tool", "name": name, "label": TOOL_LABELS.get(name, name)}
                    final = stream.get_final_message()
                json_retries = 0
            except ValueError:
                # Tool input the SDK couldn't parse at all: no tool_use id to answer, so redo the turn.
                json_retries += 1
                if json_retries > MAX_JSON_RETRIES:
                    rollback()
                    yield {"type": "error", "message": "IRIS got tangled up. Try asking again."}
                    return
                yield {"type": "retry"}
                continue
            except anthropic.AuthenticationError:
                rollback()
                yield {"type": "error", "message": "Your Claude API key was refused. Check it in Settings."}
                return
            except anthropic.RateLimitError:
                rollback()
                yield {"type": "error", "message": "Rate limited by the API. Wait a moment and try again."}
                return
            except anthropic.APIConnectionError:
                rollback()
                yield {"type": "error", "message": "Can't reach the Claude API. Check your connection."}
                return
            except anthropic.APIStatusError as e:
                rollback()
                if "credit balance" in str(e.message).lower():
                    yield {"type": "error", "message": "Your Anthropic account is out of API credits. Add credits at "
                           "console.anthropic.com → Settings → Billing, then try again. (Comps, the overlay and game "
                           "reviews keep working without them.)"}
                    return
                yield {"type": "error", "message": f"Claude API error ({e.status_code}): {e.message}"}
                return

            # Keep the full content (thinking and tool blocks included), unchanged.
            self.messages.append({"role": "assistant", "content": final.content})

            if final.stop_reason == "refusal":
                yield {"type": "error", "message": "IRIS can't help with that one."}
                break
            tool_uses = [b for b in final.content if b.type == "tool_use"]
            if not tool_uses:
                break
            if final.stop_reason == "max_tokens":
                # A truncated tool input can parse as a valid-looking partial object: don't run it.
                yield {"type": "error", "message": "IRIS's reply was cut off. Try a narrower question."}
                self.messages.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": b.id, "is_error": True,
                     "content": "Not run: input was truncated."} for b in tool_uses]})
                break

            results = []
            for block in tool_uses:
                results.append(self._run(block))
            self.messages.append({"role": "user", "content": results})
            rounds += 1
        else:
            yield {"type": "error", "message": "IRIS used too many lookups on that question."}

        yield {"type": "done"}

    def _run(self, block: Any) -> dict[str, Any]:
        error = validate_input(block.name, block.input)
        if error:
            return {"type": "tool_result", "tool_use_id": block.id, "is_error": True,
                    "content": json.dumps({"INVALID_INPUT": error})}
        try:
            result = run_tool(self.kb, block.name, block.input)
            return {"type": "tool_result", "tool_use_id": block.id,
                    "content": json.dumps(result, ensure_ascii=False)}
        except ToolError as e:
            return {"type": "tool_result", "tool_use_id": block.id, "is_error": True, "content": str(e)}
