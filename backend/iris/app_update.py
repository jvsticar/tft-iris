"""Checks GitHub for a newer IRIS release and installs it.

Every push to main publishes a release with an installer (see .github/workflows). The installer
replaces the program files only; settings, keys, saved comps and games live elsewhere.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from .version import __version__

REPO = "jvsticar/tft-iris"
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
CHECK_EVERY = 6 * 3600


def parse_version(v: str) -> tuple[int, ...] | None:
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)$", v.strip())
    return tuple(int(x) for x in m.groups()) if m else None


def _fetch_json(url: str) -> Any:
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "IRIS-app"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


class AppUpdater:
    def __init__(self, current: str = __version__, fetch: Callable[[str], Any] = _fetch_json,
                 clock: Callable[[], float] = time.time):
        self.current = current
        self.fetch = fetch
        self.clock = clock
        self._checked_at = 0.0
        self._latest: dict[str, Any] | None = None
        self.state: dict[str, Any] = {"installing": False, "error": None}

    @property
    def is_dev(self) -> bool:
        return parse_version(self.current) is None

    def check(self, force: bool = False) -> dict[str, Any]:
        out = {"current": self.current, "dev_build": self.is_dev, **self.state}
        if self.is_dev:
            return {**out, "available": False}
        if force or self.clock() - self._checked_at > CHECK_EVERY:
            self._checked_at = self.clock()
            try:
                rel = self.fetch(LATEST_URL)
                asset = next((a for a in rel.get("assets", []) if re.match(r"IRIS-Setup-.*\.exe$", a.get("name", ""))), None)
                self._latest = {"version": rel.get("tag_name", "").lstrip("v"), "url": rel.get("html_url"),
                                "notes": (rel.get("body") or "")[:2000],
                                "installer": asset.get("browser_download_url") if asset else None,
                                "size": asset.get("size") if asset else None}
            except urllib.error.HTTPError as e:
                msg = ("GitHub says the releases page doesn't exist. If the IRIS repository is private, IRIS "
                       "can't see its releases: make it public or download updates from GitHub yourself."
                       if e.code == 404 else f"GitHub answered {e.code} {e.reason}. Try again later.")
                return {**out, "available": False, "check_error": msg}
            except Exception as e:  # noqa: BLE001 - offline etc.; just report
                return {**out, "available": False, "check_error": f"Couldn't reach GitHub: {e}"}
        latest = self._latest or {}
        newer = parse_version(latest.get("version", "")) or ()
        return {**out, "latest": latest or None, "available": bool(newer) and newer > parse_version(self.current)}

    def install(self, quit_app: Callable[[], None], download: Callable[[str, Path], None] | None = None,
                launch: Callable[[list[str]], None] | None = None) -> bool:
        """Download the installer, start it silently and close IRIS so files can be replaced."""
        info = self.check()
        if not info.get("available") or not (info.get("latest") or {}).get("installer"):
            return False
        if self.state["installing"]:
            return False
        self.state.update(installing=True, error=None)

        def run():
            try:
                target = Path(tempfile.gettempdir()) / f"IRIS-Setup-{info['latest']['version']}.exe"
                (download or _download)(info["latest"]["installer"], target)
                # /SILENT shows progress only; the installer relaunches IRIS when done.
                (launch or _launch)([str(target), "/SILENT", "/SUPPRESSMSGBOXES", "/NOCANCEL", "/RELAUNCH"])
                quit_app()
            except Exception as e:  # noqa: BLE001
                self.state.update(installing=False, error=f"Update failed: {e}")

        threading.Thread(target=run, daemon=True).start()
        return True


def _download(url: str, target: Path) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "IRIS-app"})
    with urllib.request.urlopen(req, timeout=120) as r, open(target, "wb") as f:
        while chunk := r.read(1 << 16):
            f.write(chunk)


def _launch(cmd: list[str]) -> None:
    if os.name != "nt":
        raise RuntimeError("Automatic install only works on Windows; download the installer instead.")
    subprocess.Popen(cmd, close_fds=True, creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))


def quit_process() -> None:
    time.sleep(0.5)
    os._exit(0)
