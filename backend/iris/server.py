"""Local web server for IRIS: serves the UI and streams chat replies with server-sent events.

Binds to 127.0.0.1 only, so nothing outside your PC can reach it.
"""

from __future__ import annotations

import json
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlparse

from .appconfig import ConfigStore
from .assistant import Iris
from .knowledge import ToolError, clean_text
from .gamedata import GameData
from .persona import EXPANSION, NAME
from .updater import Updater
from .version import __version__

WEB_DIR = Path(__file__).parent / "web"
MAX_MESSAGE_CHARS = 4000
# The only files the UI may load. Anything else is a 404.
PAGES = {"/": "index.html", "/index.html": "index.html", "/overlay": "overlay.html"}
WEB_FILES = {"logo.svg": "image/svg+xml", "app.css": "text/css; charset=utf-8",
             "ui.js": "text/javascript; charset=utf-8", "stats.js": "text/javascript; charset=utf-8",
             "rift.js": "text/javascript; charset=utf-8",
             "games.js": "text/javascript; charset=utf-8", "voice.js": "text/javascript; charset=utf-8"}


def make_handler(iris: Iris, config: ConfigStore | None = None, updater: Updater | None = None,
                 library: GameData | None = None, coach: Any = None, watcher: Any = None,
                 overlay: Any = None, app_updater: Any = None, quit_app: Callable[[], None] | None = None,
                 screen: Any = None, rift: Any = None):
    library = library or GameData(iris.kb)

    class Handler(BaseHTTPRequestHandler):
        server_version = "IRIS"

        def log_message(self, fmt, *args):  # keep the console quiet
            pass

        # ------------------------------------------------------------ helpers

        def _send(self, body: bytes, ctype: str, status: int = 200, cache: str = "no-cache") -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, data: Any, status: int = 200) -> None:
            self._send(json.dumps(data).encode(), "application/json", status)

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

        def _call(self, fn) -> None:
            """Run an API function and map its errors to HTTP statuses."""
            try:
                self._json(fn())
            except ToolError as e:
                self._json({"error": str(e)}, 404)
            except (ValueError, RuntimeError, OSError) as e:
                self._json({"error": str(e)}, 400)

        def _status(self) -> dict[str, Any]:
            out = {"name": NAME, "expansion": EXPANSION, "version": __version__, **iris.kb.status(),
                   "app": config is not None,
                   "needs_setup": config is not None and not config.public()["anthropic_api_key"]
                   and not config.public()["anthropic_from_env"]}
            if watcher is not None:
                out["live"] = watcher.status()
            if overlay is not None:
                out["overlay"] = overlay.status()
            if coach is not None:
                out["new_review"] = coach.new_review
            if screen is not None:
                out["screen"] = screen.status
            if rift is not None:
                out["new_rift_review"] = rift.new_review
            return out

        def _augments(self, q: str) -> dict[str, Any]:
            """Augment text. Never outcome stats: the overlay is used in-game."""
            st = iris.kb.static
            ql = q.strip().lower()
            if len(ql) < 2:
                return {"augments": []}
            hits = sorted(((a["name"], api, a) for api, a in st["augments"].items() if ql in a["name"].lower()),
                          key=lambda x: (not x[0].lower().startswith(ql), x[0]))[:12]
            out = []
            for name, api, a in hits:
                out.append({"id": api, "name": name, "icon": a.get("icon"), "desc": clean_text(a.get("desc"))})
            return {"augments": out}

        # ------------------------------------------------------------- routes

        def do_GET(self):
            url = urlparse(self.path)
            path, query = url.path, parse_qs(url.query)
            if path in PAGES:
                self._send((WEB_DIR / PAGES[path]).read_bytes(), "text/html; charset=utf-8")
            elif path.lstrip("/") in WEB_FILES:
                name = path.lstrip("/")
                self._send((WEB_DIR / name).read_bytes(), WEB_FILES[name])
            elif path == "/api/status":
                self._json(self._status())
            elif path == "/api/settings" and config:
                self._json(config.public())
            elif path == "/api/update" and updater:
                self._json(updater.status())
            elif path == "/api/gamedata":
                self._call(library.game_data)
            elif path == "/api/stats":
                self._call(library.stats)
            elif path == "/api/overlay-settings":
                self._json({"opacity": config.config.overlay_opacity if config else 0.92})
            elif path == "/api/augments":
                self._call(lambda: self._augments((query.get("q") or [""])[0]))
            elif path == "/api/games" and coach:
                self._call(lambda: {**coach.games(), "riot_id": config.config.riot_id if config else None})
            elif path.startswith("/api/games/") and path.endswith("/writeup") and coach:
                match_id = unquote(path[len("/api/games/"):-len("/writeup")])
                self._call(lambda: coach.writeup(match_id))
            elif path.startswith("/api/games/") and coach:
                match_id = unquote(path[len("/api/games/"):])
                self._call(lambda: {**coach.review(match_id), "writeup": coach.writeup(match_id)})
            elif path == "/api/rift/games" and rift:
                self._call(lambda: {**rift.games(), "riot_id": config.config.riot_id if config else None})
            elif path.startswith("/api/rift/games/") and path.endswith("/writeup") and rift:
                match_id = unquote(path[len("/api/rift/games/"):-len("/writeup")])
                self._call(lambda: rift.writeup(match_id))
            elif path.startswith("/api/rift/games/") and rift:
                match_id = unquote(path[len("/api/rift/games/"):])
                self._call(lambda: {**rift.review(match_id), "writeup": rift.writeup(match_id)})
            elif path == "/api/sets":
                sets_path = iris.kb.settings.sets_path
                sets = json.loads(sets_path.read_text(encoding="utf-8")) if sets_path.exists() else []
                self._json({"sets": sets, "current": iris.kb.status()["set"]})
            elif path == "/api/app-update" and app_updater:
                self._call(lambda: app_updater.check(force=bool(query.get("force"))))
            else:
                self._json({"error": "not found"}, 404)

        def do_POST(self):
            if not self._same_origin():
                return self._json({"error": "forbidden"}, 403)
            try:
                data = self._body()
            except (ValueError, json.JSONDecodeError) as e:
                return self._json({"error": str(e)}, 400)
            path = urlparse(self.path).path

            if path == "/api/chat":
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
            elif path == "/api/mode":
                iris.set_in_game(bool(data.get("in_game")))
                self._json(iris.kb.status())
            elif path == "/api/reset":
                iris.reset()
                self._json({"ok": True})
            elif path == "/api/settings" and config:
                try:
                    changed = config.update(data)
                except ValueError as e:
                    return self._json({"error": str(e)}, 400)
                if "anthropic_api_key" in changed:
                    iris.credentials_changed()
                if "game_set" in changed and updater:
                    iris.kb.settings.game_set = config.config.game_set or None
                    updater.start(static_only=True)  # re-download champions/items for that set
                self._json({**config.public(), "changed": changed})
            elif path == "/api/update" and updater:
                started = updater.start(static_only=bool(data.get("static_only")))
                self._json({"started": started, **updater.status()})
            elif path == "/api/games/sync" and coach:
                self._json({"started": coach.sync_in_background(), **coach.sync.status})
            elif path == "/api/games/writeup" and coach:
                self._call(lambda: coach.write_now(str(data.get("match_id") or "")))
            elif path == "/api/rift/sync" and rift:
                self._json({"started": rift.sync_in_background(), **rift.sync.status})
            elif path == "/api/rift/writeup" and rift:
                self._call(lambda: rift.write_now(str(data.get("match_id") or "")))
            elif path == "/api/rift/seen" and rift:
                rift.new_review = None
                self._json({"ok": True})
            elif path == "/api/vision/test" and screen is not None:
                folder = iris.kb.settings.data_dir.parent / "captures"
                self._call(lambda: screen.test_capture(folder))
            elif path == "/api/games/seen" and coach:
                coach.new_review = None
                self._json({"ok": True})
            elif path == "/api/overlay" and overlay is not None:
                if data.get("show") is True:
                    overlay.show()
                elif data.get("show") is False:
                    overlay.hide()
                self._json(overlay.status())
            elif path == "/api/app-update/install" and app_updater:
                self._json({"started": app_updater.install(quit_app or (lambda: None)), **app_updater.state})
            else:
                self._json({"error": "not found"}, 404)

    return Handler


def serve(iris: Iris, port: int = 8765, open_browser: bool = True, config: ConfigStore | None = None,
          updater: Updater | None = None, library: GameData | None = None, **services: Any) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(iris, config, updater, library, **services))
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"{NAME} is running at {url}  (Ctrl+C to stop)")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    return server
