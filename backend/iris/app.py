"""IRIS desktop app: the local server plus a native window (Edge WebView2 on Windows).

This is what IRIS.exe runs. Falls back to the default browser if the window library is missing.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any

import anthropic

from .app_update import AppUpdater, quit_process
from .appconfig import ConfigStore
from .assistant import Iris
from .coach import Coach
from .gamedata import GameData
from .games import GameHistory, GameSync
from .knowledge import Knowledge
from .live import GameWatcher
from .rift.coach import RiftCoach
from .rift.history import RiftHistory, RiftSync
from .rift.static import RiftStatic
from .server import serve
from .updater import Updater
from .vision import ScreenWatcher


def _log_to_file(config: ConfigStore) -> None:
    """A windowed .exe has no console; keep a log next to the settings for troubleshooting."""
    if sys.stdout is None or sys.stderr is None:
        log = open(config.path.parent / "iris.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = log


class Overlay:
    """The small always-on-top window shown over the game. Created hidden at startup."""

    def __init__(self) -> None:
        self.window: Any = None
        self.visible = False

    def create(self, webview: Any, url: str) -> None:
        x, y = None, None
        try:
            screen = webview.screens[0]
            x, y = screen.width - 400, 90
        except Exception:  # noqa: BLE001 - position is cosmetic
            pass
        self.window = webview.create_window(
            "IRIS overlay", url + "overlay", width=370, height=620, x=x, y=y, min_size=(300, 260),
            frameless=True, easy_drag=False, on_top=True, hidden=True, background_color="#0d0f14")

    def status(self) -> dict[str, Any]:
        return {"supported": self.window is not None, "visible": self.visible}

    def show(self) -> None:
        if self.window is not None:
            self.window.show()
            self.visible = True

    def hide(self) -> None:
        if self.window is not None:
            self.window.hide()
            self.visible = False


@dataclass
class App:
    config: ConfigStore
    iris: Iris
    updater: Updater
    library: GameData
    coach: Coach
    watcher: GameWatcher
    overlay: Overlay
    app_updater: AppUpdater
    screen: ScreenWatcher | None = None
    rift: RiftCoach | None = None

    def serve(self, port: int = 0, open_browser: bool = False):
        return serve(self.iris, port=port, open_browser=open_browser, config=self.config, updater=self.updater,
                     library=self.library, coach=self.coach, watcher=self.watcher, overlay=self.overlay,
                     app_updater=self.app_updater, quit_app=quit_process, screen=self.screen,
                     rift=self.rift)


def build(config: ConfigStore) -> App:
    kb = Knowledge(config.meta_settings())

    def client_factory():
        key = config.config.anthropic_api_key or os.environ.get("ANTHROPIC_API_KEY")
        return anthropic.Anthropic(api_key=key) if key else None

    iris = Iris(kb, client_factory=client_factory)
    updater = Updater(lambda: config.meta_settings())
    library = GameData(kb)
    history = GameHistory(kb.settings.data_dir / "my_games.sqlite")
    sync = GameSync(history, lambda: config.meta_settings(), lambda: config.config.riot_id)
    coach = Coach(kb, history, sync)
    coach.writer = iris.write_review
    data_dir = kb.settings.data_dir
    rift_history = RiftHistory(data_dir / "lol_games.sqlite")
    rift_sync = RiftSync(rift_history, lambda: config.meta_settings(), lambda client: sync.puuid(client))
    rift = RiftCoach(rift_history, rift_sync, RiftStatic(data_dir / "lol_static"), sync.known_puuid)
    rift.writer = iris.write_rift_review
    kb.rift = rift
    overlay = Overlay()
    watcher_ref: dict[str, Any] = {}

    def live_player() -> dict[str, Any]:
        """Level and health from the game's own API, for the screen reader's samples."""
        data = watcher_ref["w"].client.get("/activeplayer")
        if not isinstance(data, dict):
            return {}
        return {"level": data.get("level"), "health": (data.get("championStats") or {}).get("currentHealth"),
                "gold": data.get("currentGold")}

    def augment_names() -> dict[str, str]:
        return {api: a["name"] for api, a in kb.static.get("augments", {}).items()}

    screen = ScreenWatcher(level_fn=live_player, augment_names_fn=augment_names)

    def on_start(status: dict[str, Any]) -> None:
        game = status.get("game")
        print(f"{game} game detected")
        if config.config.auto_detect:
            iris.set_in_game(True, game)
        if not config.config.riot_id and status.get("riot_id"):
            config.update({"riot_id": status["riot_id"]})  # learned from the game client
        if game == "lol":
            return  # League: recorded silently by the watcher; nothing is shown during the game
        if config.config.auto_overlay:
            overlay.show()
        if config.config.screen_reading and game == "tft":
            screen.start(augment_names())

    def on_end(recording: dict[str, Any]) -> None:
        game = recording.get("game")
        print(f"{game} game ended")
        if config.config.auto_detect:
            iris.set_in_game(False)
        if game == "lol":
            rift.after_game(recording)
            return
        if config.config.auto_overlay:
            overlay.hide()
        if screen.status.get("running") or screen.samples:
            recording = {**recording, "vision": screen.stop()}
        if game == "tft":
            coach.after_game(recording)

    watcher = GameWatcher(on_start, on_end)
    watcher_ref["w"] = watcher
    return App(config, iris, updater, library, coach, watcher, overlay, AppUpdater(), screen, rift)


def _older_than(path, hours: float) -> bool:
    try:
        return time.time() - path.stat().st_mtime > hours * 3600
    except OSError:
        return True


def auto_update(app: App) -> None:
    status = app.iris.kb.status()
    config = app.config
    if config.config.riot_api_key and config.config.auto_update and app.updater.needs_update(status["generated_at"]):
        app.updater.start()
    elif not status["has_static"] or _older_than(app.iris.kb.settings.static_path, hours=20):
        # Champion/item data works without a Riot key; refresh it daily so new patches and sets show up.
        app.updater.start(static_only=True)
    if config.config.riot_api_key and config.config.riot_id:
        app.coach.sync_in_background()
        if getattr(app, "rift", None):
            app.rift.sync_in_background()


def main() -> None:
    config = ConfigStore()
    config.path.parent.mkdir(parents=True, exist_ok=True)
    _log_to_file(config)
    app = build(config)
    server = app.serve()
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    auto_update(app)
    app.watcher.start()

    try:
        import webview
    except ImportError:
        import webbrowser
        print("pywebview not installed; opening IRIS in your browser instead.")
        webbrowser.open(url)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
        return

    main_window = webview.create_window("IRIS", url, width=1180, height=820, min_size=(760, 560),
                                        background_color="#0d0f14")
    app.overlay.create(webview, url)
    # Closing the main window quits IRIS, overlay included.
    main_window.events.closed += lambda: os._exit(0)
    webview.start()  # returns when every window is closed
    server.shutdown()


if __name__ == "__main__":
    main()
