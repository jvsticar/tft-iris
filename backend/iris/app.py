"""IRIS desktop app: the local server plus a native window (Edge WebView2 on Windows).

This is what IRIS.exe runs. Falls back to the default browser if the window library is missing.
"""

from __future__ import annotations

import os
import sys
import threading

import anthropic

from .appconfig import ConfigStore
from .assistant import Iris
from .knowledge import Knowledge
from .server import serve
from .updater import Updater


def _log_to_file(config: ConfigStore) -> None:
    """A windowed .exe has no console; keep a log next to the settings for troubleshooting."""
    if sys.stdout is None or sys.stderr is None:
        log = open(config.path.parent / "iris.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = log


def build(config: ConfigStore) -> tuple[Iris, Updater]:
    kb = Knowledge(config.meta_settings())

    def client_factory():
        key = config.config.anthropic_api_key or os.environ.get("ANTHROPIC_API_KEY")
        return anthropic.Anthropic(api_key=key) if key else None

    iris = Iris(kb, client_factory=client_factory)
    updater = Updater(lambda: config.meta_settings())
    return iris, updater


def auto_update(iris: Iris, updater: Updater, config: ConfigStore) -> None:
    status = iris.kb.status()
    if config.config.riot_api_key and config.config.auto_update and updater.needs_update(status["generated_at"]):
        updater.start()
    elif not status["has_static"]:
        updater.start(static_only=True)  # champion/item lookups work without a Riot key


def main() -> None:
    config = ConfigStore()
    config.path.parent.mkdir(parents=True, exist_ok=True)
    _log_to_file(config)
    iris, updater = build(config)
    server = serve(iris, port=0, open_browser=False, config=config, updater=updater)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    auto_update(iris, updater, config)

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

    webview.create_window("IRIS", url, width=1120, height=800, min_size=(760, 560),
                          background_color="#0d0f14")
    webview.start()  # returns when the window is closed
    server.shutdown()


if __name__ == "__main__":
    main()
