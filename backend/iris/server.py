"""Local web server for IRIS: serves the chat UI and streams replies with server-sent events.

Binds to 127.0.0.1 only, so nothing outside your PC can reach it.
"""

from __future__ import annotations

import json
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .appconfig import ConfigStore
from urllib.parse import unquote

from .assistant import Iris
from .custom_comps import CompError
from .knowledge import ToolError
from .library import CompLibrary
from .persona import EXPANSION, NAME
from .updater import Updater

WEB_DIR = Path(__file__).parent / "web"
MAX_MESSAGE_CHARS = 4000
# The only files the UI may load besides index.html.
WEB_FILES = {"logo.svg": "image/svg+xml", "comps.css": "text/css; charset=utf-8",
             "comps.js": "text/javascript; charset=utf-8"}


def make_handler(iris: Iris, config: ConfigStore | None = None, updater: Updater | None = None,
                 library: CompLibrary | None = None):
    library = library or CompLibrary(iris.kb)

    class Handler(BaseHTTPRequestHandler):
        server_version = "IRIS"

        def log_message(self, fmt, *args):  # keep the console quiet
            pass

        # ------------------------------------------------------------ helpers

        def _json(self, data: Any, status: int = 200) -> None:
            body = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 64_000:
                raise ValueError("request too large")
            raw = self.rfile.read(length) if length else b"{}"
            data = json.loads(raw or b"{}")
            if not isinstance(data, dict):
                raise ValueError("expected a JSON object")
            return data

        def _same_origin(self) -> bool:
            # Block other websites in your browser from posting to IRIS.
            origin = self.headers.get("Origin")
            host = self.headers.get("Host", "")
            return origin is None or origin in (f"http://{host}",)

        def _library(self, fn) -> None:
            try:
                self._json(fn())
            except CompError as e:
                self._json({"error": str(e)}, 400)
            except ToolError as e:
                self._json({"error": str(e)}, 404)

        # ------------------------------------------------------------- routes

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                body = (WEB_DIR / "index.html").read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif self.path.lstrip("/") in WEB_FILES:
                name = self.path.lstrip("/")
                body = (WEB_DIR / name).read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", WEB_FILES[name])
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                self.wfile.write(body)
            elif self.path == "/api/status":
                self._json({"name": NAME, "expansion": EXPANSION, **iris.kb.status(),
                            "app": config is not None,
                            "needs_setup": config is not None and not config.public()["anthropic_api_key"]
                            and not config.public()["anthropic_from_env"]})
            elif self.path == "/api/settings" and config:
                self._json(config.public())
            elif self.path == "/api/update" and updater:
                self._json(updater.status())
            elif self.path == "/api/gamedata":
                self._library(library.game_data)
            elif self.path == "/api/comps":
                self._library(library.list)
            elif self.path.startswith("/api/comps/"):
                comp_id = unquote(self.path[len("/api/comps/"):])
                self._library(lambda: library.detail(comp_id))
            else:
                self._json({"error": "not found"}, 404)

        def do_POST(self):
            if not self._same_origin():
                return self._json({"error": "forbidden"}, 403)
            try:
                data = self._body()
            except (ValueError, json.JSONDecodeError) as e:
                return self._json({"error": str(e)}, 400)

            if self.path == "/api/chat":
                text = str(data.get("message", "")).strip()
                if not text:
                    return self._json({"error": "empty message"}, 400)
                if len(text) > MAX_MESSAGE_CHARS:
                    return self._json({"error": "message too long"}, 400)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                try:
                    for event in iris.chat(text):
                        self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    pass  # the window was closed mid-reply
            elif self.path == "/api/mode":
                iris.set_in_game(bool(data.get("in_game")))
                self._json(iris.kb.status())
            elif self.path == "/api/reset":
                iris.reset()
                self._json({"ok": True})
            elif self.path == "/api/settings" and config:
                try:
                    changed = config.update(data)
                except ValueError as e:
                    return self._json({"error": str(e)}, 400)
                if "anthropic_api_key" in changed:
                    iris.credentials_changed()
                self._json({**config.public(), "changed": changed})
            elif self.path == "/api/plan":
                self._library(lambda: library.plan(data))
            elif self.path == "/api/comps/save":
                self._library(lambda: library.save(data))
            elif self.path == "/api/comps/delete":
                self._library(lambda: {"deleted": library.delete(str(data.get("id", "")))})
            elif self.path == "/api/update" and updater:
                started = updater.start(static_only=bool(data.get("static_only")))
                self._json({"started": started, **updater.status()})
            else:
                self._json({"error": "not found"}, 404)

    return Handler


def serve(iris: Iris, port: int = 8765, open_browser: bool = True, config: ConfigStore | None = None,
          updater: Updater | None = None, library: CompLibrary | None = None) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(iris, config, updater, library))
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"{NAME} is running at {url}  (Ctrl+C to stop)")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    return server
