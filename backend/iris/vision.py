"""Screen reader for the post-game review: reads your gold, the round and the augment cards you're
offered from the TFT window while you play, so the review can talk about your economy and your
augment choices afterwards.

What it does and doesn't do:
- It reads a few small regions of your own screen (what you can already see) about once a second,
  using Windows' built-in text recognition. Nothing is shown or said during the game, nothing is
  saved as an image (unless you press "Save a test capture" in Settings), and nothing leaves your PC.
- It never reads game memory, injects anything or touches the game's files.
- Its findings are only used after the game, in the review (Riot's rules allow post-game analysis).

Screen positions are for a 16:9 game window, measured at 1920x1080 and scaled to your window.
Play in Borderless or Windowed mode; exclusive full screen can't be captured.
"""

from __future__ import annotations

import difflib
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

# (left, top, right, bottom) at 1920x1080.
REGIONS_1080 = {
    "round": (753, 10, 870, 34),
    "gold": (870, 883, 920, 909),
    "aug0": (417, 552, 687, 582),
    "aug1": (825, 552, 1095, 582),
    "aug2": (1230, 552, 1500, 582),
}
AUG_SLOTS = ("aug0", "aug1", "aug2")
UPSCALE = {"round": 3, "gold": 4, "aug0": 2, "aug1": 2, "aug2": 2}
AUGMENT_MATCH = 0.82      # similarity needed to call OCR text an augment name
MAX_SAMPLES = 4000         # ~1 hour at one a second

_ROUND = re.compile(r"([1-9])\s*[-–—~]\s*([1-9])")


# ------------------------------------------------------------------ parsing (testable anywhere)

def parse_round(text: str | None) -> str | None:
    m = _ROUND.search((text or "").replace("O", "0").replace("l", "1").replace("I", "1"))
    if not m:
        return None
    stage, rnd = int(m.group(1)), int(m.group(2))
    return f"{stage}-{rnd}" if stage <= 8 and rnd <= 7 else None


def parse_gold(text: str | None) -> int | None:
    t = (text or "").replace("O", "0").replace("o", "0").replace("l", "1").replace("I", "1").replace("S", "5")
    digits = re.sub(r"[^0-9]", "", t)
    if not digits or len(digits) > 3:
        return None
    n = int(digits)
    return n if n <= 400 else None


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", s.lower()).strip()


class AugmentMatcher:
    def __init__(self, names: dict[str, str]):
        """names: augment api id -> display name."""
        self.by_norm: dict[str, str] = {}
        for api, name in names.items():
            n = _norm(name)
            if n and n not in self.by_norm:
                self.by_norm[n] = api
        self.keys = list(self.by_norm)

    def match(self, text: str | None) -> str | None:
        t = _norm(text or "")
        if len(t) < 3:
            return None
        if t in self.by_norm:
            return self.by_norm[t]
        best = difflib.get_close_matches(t, self.keys, n=1, cutoff=AUGMENT_MATCH)
        return self.by_norm[best[0]] if best else None


def scale_region(box: tuple[int, int, int, int], client: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """A 1080p box mapped onto the game's client area (x, y, width, height) in screen pixels."""
    x, y, w, h = client
    sx, sy = w / 1920, h / 1080
    return (round(x + box[0] * sx), round(y + box[1] * sy), round(x + box[2] * sx), round(y + box[3] * sy))


def prepare(bgra: bytes, w: int, h: int, scale: int) -> tuple[bytes, int, int]:
    """Bright game text on a dark background -> black text on white, scaled up for OCR."""
    lum = [max(bgra[i], bgra[i + 1], bgra[i + 2]) for i in range(0, w * h * 4, 4)]
    if not lum:
        return b"", 0, 0
    # Threshold halfway between the darkest and brightest pixels, but never below 110.
    lo, hi = min(lum), max(lum)
    thr = max(110, (lo + hi) // 2)
    out_w, out_h = w * scale, h * scale
    out = bytearray(out_w * out_h * 4)
    for y in range(h):
        row = [0 if v >= thr else 255 for v in lum[y * w:(y + 1) * w]]
        line = bytearray()
        for v in row:
            line += bytes((v, v, v, 255)) * scale
        for k in range(scale):
            start = ((y * scale + k) * out_w) * 4
            out[start:start + out_w * 4] = line
    return bytes(out), out_w, out_h


def to_bmp(bgra: bytes, w: int, h: int) -> bytes:
    """A 32-bit BMP file (top-down) for test captures."""
    import struct
    header = struct.pack("<2sIHHI", b"BM", 54 + len(bgra), 0, 0, 54)
    info = struct.pack("<IiiHHIIiiII", 40, w, -h, 1, 32, 0, len(bgra), 2835, 2835, 0, 0)
    return header + info + bgra


# ------------------------------------------------------------------ Windows capture and OCR

class WindowsScreen:
    """Captures regions of the TFT window with GDI and reads them with Windows.Media.Ocr."""

    WINDOW_CLASS = "RiotWindowClass"

    def __init__(self):
        import asyncio
        import ctypes
        from ctypes import wintypes

        from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.media.ocr import OcrEngine

        self.ctypes, self.wintypes = ctypes, wintypes
        self.user32, self.gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
        self.SoftwareBitmap, self.BGRA8 = SoftwareBitmap, BitmapPixelFormat.BGRA8
        self.engine = OcrEngine.try_create_from_user_profile_languages()
        if self.engine is None:
            raise RuntimeError("Windows text recognition isn't available (add an English language pack).")
        self.loop = asyncio.new_event_loop()
        try:  # physical pixels on scaled displays, for this thread only
            self.user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        except (AttributeError, OSError):
            pass

    def game_client(self) -> tuple[int, int, int, int] | None:
        """(x, y, width, height) of the game's client area, if it's the window in front."""
        hwnd = self.user32.FindWindowW(self.WINDOW_CLASS, None)
        if not hwnd or self.user32.GetForegroundWindow() != hwnd or self.user32.IsIconic(hwnd):
            return None
        rect = self.wintypes.RECT()
        self.user32.GetClientRect(hwnd, self.ctypes.byref(rect))
        pt = self.wintypes.POINT(0, 0)
        self.user32.ClientToScreen(hwnd, self.ctypes.byref(pt))
        w, h = rect.right - rect.left, rect.bottom - rect.top
        return (pt.x, pt.y, w, h) if w > 200 and h > 200 else None

    def grab(self, box: tuple[int, int, int, int]) -> tuple[bytes, int, int]:
        ct, u, g = self.ctypes, self.user32, self.gdi32
        x1, y1, x2, y2 = box
        w, h = max(1, x2 - x1), max(1, y2 - y1)
        screen = u.GetDC(0)
        mem = g.CreateCompatibleDC(screen)
        bmp = g.CreateCompatibleBitmap(screen, w, h)
        old = g.SelectObject(mem, bmp)
        try:
            g.BitBlt(mem, 0, 0, w, h, screen, x1, y1, 0x00CC0020 | 0x40000000)  # SRCCOPY | CAPTUREBLT

            class BITMAPINFOHEADER(ct.Structure):
                _fields_ = [("biSize", ct.c_uint32), ("biWidth", ct.c_int32), ("biHeight", ct.c_int32),
                            ("biPlanes", ct.c_uint16), ("biBitCount", ct.c_uint16), ("biCompression", ct.c_uint32),
                            ("biSizeImage", ct.c_uint32), ("biXPelsPerMeter", ct.c_int32),
                            ("biYPelsPerMeter", ct.c_int32), ("biClrUsed", ct.c_uint32), ("biClrImportant", ct.c_uint32)]

            bih = BITMAPINFOHEADER(ct.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
            buf = ct.create_string_buffer(w * h * 4)
            g.GetDIBits(mem, bmp, 0, h, buf, ct.byref(bih), 0)
            return buf.raw, w, h
        finally:
            g.SelectObject(mem, old)
            g.DeleteObject(bmp)
            g.DeleteDC(mem)
            u.ReleaseDC(0, screen)

    def ocr(self, bgra: bytes, w: int, h: int) -> str:
        bitmap = self.SoftwareBitmap.create_copy_from_buffer(bytearray(bgra), self.BGRA8, w, h)

        async def run():
            return await self.engine.recognize_async(bitmap)

        result = self.loop.run_until_complete(run())
        return " ".join(line.text for line in result.lines)


def make_screen() -> Any:
    """The platform screen reader, or None with the reason when it can't run here."""
    if sys.platform != "win32":
        return None, "Screen reading works on Windows only."
    try:
        return WindowsScreen(), None
    except ImportError:
        return None, "Windows text recognition components are missing from this build."
    except Exception as e:  # noqa: BLE001
        return None, str(e)


# ------------------------------------------------------------------ the reader

@dataclass
class Offer:
    round: str | None
    t: float
    slots: list[list[str]] = field(default_factory=lambda: [[], [], []])  # names seen per card (rerolls)
    misses: int = 0

    def out(self) -> dict[str, Any]:
        return {"round": self.round, "t": round(self.t, 1), "slots": self.slots}


class ScreenWatcher:
    """Reads round, gold and augment cards about once a second during a game (in its own thread)."""

    def __init__(self, screen_factory: Callable[[], tuple[Any, str | None]] = make_screen,
                 level_fn: Callable[[], dict[str, Any]] | None = None, interval: float = 1.0,
                 clock: Callable[[], float] = time.time):
        self.screen_factory = screen_factory
        self.level_fn = level_fn or (lambda: {})
        self.interval = interval
        self.clock = clock
        self.matcher: AugmentMatcher | None = None
        self.samples: list[dict[str, Any]] = []
        self.offers: list[Offer] = []
        self._open: Offer | None = None
        self._round: str | None = None
        self._started = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.status: dict[str, Any] = {"running": False, "error": None, "last": None, "reads": 0}
        self._screen = None

    # --- lifecycle

    def start(self, augment_names: dict[str, str]) -> None:
        if self._thread and self._thread.is_alive():
            return
        self.matcher = AugmentMatcher(augment_names)
        self.samples, self.offers, self._open, self._round = [], [], None, None
        self._started = self.clock()
        self._stop = threading.Event()
        self.status.update(running=True, error=None, reads=0, last=None)
        self._thread = threading.Thread(target=self._run, name="screen-reader", daemon=True)
        self._thread.start()

    def stop(self) -> dict[str, Any]:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        self._close_offer()
        self.status["running"] = False
        return self.result()

    def result(self) -> dict[str, Any]:
        return {"samples": self.samples, "augment_offers": [o.out() for o in self.offers]}

    def _run(self) -> None:
        screen, err = self.screen_factory()
        if screen is None:
            self.status.update(running=False, error=err)
            return
        self._screen = screen
        while not self._stop.wait(self.interval):
            try:
                self.tick(screen)
            except Exception as e:  # noqa: BLE001 - never let the reader die mid-game
                self.status["error"] = str(e)

    # --- one read

    def read(self, screen: Any, name: str, client: tuple[int, int, int, int]) -> str:
        raw, w, h = screen.grab(scale_region(REGIONS_1080[name], client))
        img, w2, h2 = prepare(raw, w, h, UPSCALE[name])
        return screen.ocr(img, w2, h2)

    def tick(self, screen: Any) -> None:
        client = screen.game_client()
        if client is None:
            self.status["last"] = "game window not in front"
            return
        now = self.clock() - self._started
        rnd = parse_round(self.read(screen, "round", client)) or self._round
        self._round = rnd
        gold = parse_gold(self.read(screen, "gold", client))
        live = self.level_fn() or {}
        sample = {"t": round(now, 1), "round": rnd, "gold": gold, "level": live.get("level"),
                  "health": live.get("health")}
        if len(self.samples) < MAX_SAMPLES:
            self.samples.append(sample)
        self.status["reads"] += 1
        self.status["last"] = f"{rnd or '?'} · {gold if gold is not None else '?'} gold"
        self._augments(screen, client, rnd, now)

    def _augments(self, screen: Any, client: tuple[int, int, int, int], rnd: str | None, now: float) -> None:
        if not self.matcher:
            return
        found = [self.matcher.match(self.read(screen, s, client)) for s in AUG_SLOTS]
        if sum(1 for f in found if f) >= 2:
            if self._open is None:
                self._open = Offer(rnd, now)
            self._open.misses = 0
            for i, api in enumerate(found):
                if api and api not in self._open.slots[i]:
                    self._open.slots[i].append(api)
        elif self._open is not None:
            self._open.misses += 1
            if self._open.misses >= 3:
                self._close_offer()

    def _close_offer(self) -> None:
        if self._open is not None:
            self.offers.append(self._open)
            self._open = None

    # --- calibration help

    def test_capture(self, folder: Path) -> dict[str, Any]:
        """Save what each region looks like right now (for checking positions)."""
        screen = self._screen
        if screen is None:
            screen, err = self.screen_factory()
            if screen is None:
                raise RuntimeError(err or "Screen reading isn't available.")
        client = screen.game_client()
        if client is None:
            raise RuntimeError("Bring the TFT window to the front first (Borderless or Windowed mode).")
        folder.mkdir(parents=True, exist_ok=True)
        out = {}
        stamp = time.strftime("%Y%m%d-%H%M%S")
        for name, box in REGIONS_1080.items():
            raw, w, h = screen.grab(scale_region(box, client))
            img, w2, h2 = prepare(raw, w, h, UPSCALE[name])
            (folder / f"{stamp}-{name}.bmp").write_bytes(to_bmp(raw, w, h))
            (folder / f"{stamp}-{name}-ocr.bmp").write_bytes(to_bmp(img, w2, h2))
            out[name] = screen.ocr(img, w2, h2)
        return {"folder": str(folder), "client": client, "text": out}
