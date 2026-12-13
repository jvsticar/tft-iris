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
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# (left, top, right, bottom) at 1920x1080, checked against real TFT screenshots from several sets.
# Gold isn't at a fixed spot (the shop bar has moved between sets), so IRIS reads a strip across the
# middle of the shop bar, finds the gold coin icon in it by colour and reads the number to its right.
REGIONS_1080 = {
    "round": (740, 4, 880, 34),
    "gold_strip": (760, 878, 1160, 914),
    "level": (260, 876, 430, 912),   # "Lvl. 4", used when the game's API doesn't report your level
    "aug0": (400, 526, 704, 560),
    "aug1": (808, 526, 1112, 560),
    "aug2": (1213, 526, 1517, 560),
}
AUG_SLOTS = ("aug0", "aug1", "aug2")
# Windows' text recognition reads game-sized text best; enlarging short texts makes it worse.
UPSCALE = {"round": 1, "gold": 1, "gold_strip": 1, "level": 1, "aug0": 2, "aug1": 2, "aug2": 2}
AUGMENT_MATCH = 0.82      # similarity needed to call OCR text an augment name
MAX_SAMPLES = 4000         # ~1 hour at one a second

_ROUND = re.compile(r"([1-9])\s*[-–—~]\s*([1-9])")


# ------------------------------------------------------------------ parsing (testable anywhere)

_ROUND_NODASH = re.compile(r"(?<![0-9])([1-7])([1-7])(?![0-9])")


def parse_round(text: str | None) -> str | None:
    t = (text or "").replace("O", "0").replace("l", "1").replace("I", "1")
    # The thin dash is sometimes lost ("21"); the reader only trusts such a reading if it repeats.
    m = _ROUND.search(t) or _ROUND_NODASH.search(t)
    if not m:
        return None
    stage, rnd = int(m.group(1)), int(m.group(2))
    return f"{stage}-{rnd}" if stage <= 8 and rnd <= 7 else None


_LEVEL = re.compile(r"(?:lv|nv|niv|level|stufe)[a-z]*[.\-:]?\s*(10|[1-9])(?![0-9])", re.IGNORECASE)


def parse_level(text: str | None) -> int | None:
    m = _LEVEL.search((text or "").replace("|", " "))
    return int(m.group(1)) if m else None


def parse_gold(text: str | None) -> int | None:
    t = (text or "").replace("O", "0").replace("o", "0").replace("l", "1").replace("I", "1").replace("S", "5")
    t = t.replace("B", "8").replace("Z", "2")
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


def round_key(rnd: str) -> tuple[int, int]:
    a, _, b = rnd.partition("-")
    return int(a), int(b or 0)


def scale_region(box: tuple[int, int, int, int], client: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """A 1080p box mapped onto the game's client area (x, y, width, height) in screen pixels."""
    x, y, w, h = client
    # The HUD keeps its 16:9 layout and is centred on wider (or taller) windows.
    s = min(w / 1920, h / 1080)
    ox, oy = x + (w - 1920 * s) / 2, y + (h - 1080 * s) / 2
    return (round(ox + box[0] * s), round(oy + box[1] * s), round(ox + box[2] * s), round(oy + box[3] * s))


def otsu(lum: list[int]) -> int:
    """The brightness that best splits the pixels into text and background."""
    hist = [0] * 256
    for v in lum:
        hist[v] += 1
    total, sum_all = len(lum), sum(i * c for i, c in enumerate(hist))
    best, best_t, w0, sum0 = -1.0, 128, 0, 0
    for t in range(256):
        w0 += hist[t]
        if w0 == 0 or w0 == total:
            continue
        sum0 += t * hist[t]
        m0, m1 = sum0 / w0, (sum_all - sum0) / (total - w0)
        between = w0 * (total - w0) * (m0 - m1) ** 2
        if between > best:
            best, best_t = between, t + 1
    return best_t


def threshold(bgra: bytes, w: int, h: int) -> int:
    lum = [max(bgra[i], bgra[i + 1], bgra[i + 2]) for i in range(0, w * h * 4, 4)]
    return max(70, otsu(lum)) if lum else 128


def prepare(bgra: bytes, w: int, h: int, scale: int, thr: int | None = None) -> tuple[bytes, int, int]:
    """Bright game text on a dark background -> black text on white, scaled up, with a white margin
    (text recognition works best on clean dark-on-light text that doesn't touch the edges)."""
    lum = [max(bgra[i], bgra[i + 1], bgra[i + 2]) for i in range(0, w * h * 4, 4)]
    if not lum:
        return b"", 0, 0
    if thr is None:
        thr = max(70, otsu(lum))
    pad = 6 * scale
    out_w, out_h = w * scale + 2 * pad, h * scale + 2 * pad
    out = bytearray(b"\xff" * (out_w * out_h * 4))
    for y in range(h):
        line = bytearray(b"\xff" * (pad * 4))
        for v in lum[y * w:(y + 1) * w]:
            c = 0 if v >= thr else 255
            line += bytes((c, c, c, 255)) * scale
        line += b"\xff" * (pad * 4)
        for k in range(scale):
            start = ((pad + y * scale + k) * out_w) * 4
            out[start:start + out_w * 4] = line
    return bytes(out), out_w, out_h


def pad(bgra: bytes, w: int, h: int, m: int) -> tuple[bytes, int, int]:
    """Add a white margin of m pixels."""
    W2 = w + 2 * m
    white = b"\xff" * 4
    rows = [white * W2] * m
    for y in range(h):
        rows.append(white * m + bgra[y * w * 4:(y + 1) * w * 4] + white * m)
    rows += [white * W2] * m
    return b"".join(rows), W2, h + 2 * m


def tile(bgra: bytes, w: int, h: int, n: int, gap: int) -> tuple[bytes, int, int]:
    """The same image n times side by side on white: Windows' text recognition skips lines that are
    too short (a lone "34"), but reads "34 34 34"."""
    white = b"\xff" * 4
    W2 = n * w + (n - 1) * gap
    rows = []
    for y in range(h):
        row = bgra[y * w * 4:(y + 1) * w * 4]
        rows.append((row + white * gap) * (n - 1) + row)
    return b"".join(rows), W2, h


def hstack(a: tuple[bytes, int, int], b: tuple[bytes, int, int], gap: int) -> tuple[bytes, int, int]:
    """Two images side by side on white, centred vertically."""
    (ia, wa, ha), (ib, wb, hb) = a, b
    H = max(ha, hb)
    W2 = wa + gap + wb
    white = b"\xff" * 4

    def row(img, w, h, y):
        top = (H - h) // 2
        return img[(y - top) * w * 4:(y - top + 1) * w * 4] if top <= y < top + h else white * w

    return b"".join(row(ia, wa, ha, y) + white * gap + row(ib, wb, hb, y) for y in range(H)), W2, H


def text_height(bgra: bytes, w: int, h: int) -> int:
    """Rows that hold dark (text) pixels in a prepared image."""
    rows = [y for y in range(h) if any(bgra[(y * w + x) * 4] < 128 for x in range(w))]
    return rows[-1] - rows[0] + 1 if rows else 0


def strip_label(text: str, label: str) -> str:
    """Remove the helper word put in front of a short text (and anything OCR'd before it)."""
    words = text.split()
    for i, word in enumerate(words[:3]):
        if difflib.SequenceMatcher(None, word.lower(), label.lower()).ratio() >= 0.6:
            return " ".join(words[i + 1:])
    return text


def crop(bgra: bytes, w: int, h: int, x1: int, y1: int, x2: int, y2: int) -> tuple[bytes, int, int]:
    x1, y1, x2, y2 = max(0, x1), max(0, y1), min(w, x2), min(h, y2)
    if x2 <= x1 or y2 <= y1:
        return b"", 0, 0
    rows = [bgra[(y * w + x1) * 4:(y * w + x2) * 4] for y in range(y1, y2)]
    return b"".join(rows), x2 - x1, y2 - y1


def _is_coin(b: int, g: int, r: int) -> bool:
    """The gold coin icon is a muted tan (about 200,170,110), unlike the orange odds icon or white text."""
    return 150 <= r <= 240 and 115 <= g <= 210 and 50 <= b <= 150 and 10 <= r - g <= 50 and 30 <= g - b <= 95


def find_coin(bgra: bytes, w: int, h: int) -> tuple[int, int] | None:
    """(left, right) columns of the gold coin icon in the gold strip, or None."""
    if not w or not h:
        return None
    scale = h / 36  # the strip is 36 px tall at 1080p
    cols = []
    for x in range(w):
        n = 0
        for y in range(h):
            i = (y * w + x) * 4
            if _is_coin(bgra[i], bgra[i + 1], bgra[i + 2]):
                n += 1
        cols.append(n)
    runs, start, mass = [], None, 0
    for x, n in enumerate(cols + [0]):
        if n >= 2:
            if start is None:
                start, mass = x, 0
            mass += n
        elif start is not None:
            runs.append((mass, start, x - 1))
            start = None
    # The coin is roughly 10-16 px wide at 1080p; allow for gaps and scaling.
    fits = [r for r in runs if 5 * scale <= r[2] - r[1] + 1 <= 30 * scale and r[0] >= 12 * scale * scale]
    if not fits:
        return None
    _, left, right = max(fits)
    return left, right


def gold_digits(bgra: bytes, w: int, h: int) -> tuple[bytes, int, int] | None:
    """The part of the gold strip that holds the number, right of the coin."""
    coin = find_coin(bgra, w, h)
    if coin is None:
        return None
    scale = h / 36
    return crop(bgra, w, h, coin[1] + round(4 * scale), 0, coin[1] + round(56 * scale), h)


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

        try:  # this thread talks to Windows Runtime: join the multi-threaded apartment
            from winrt.runtime import MTA, init_apartment
            init_apartment(MTA)
        except Exception:  # noqa: BLE001 - already initialised, or an older runtime
            pass
        from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.media.ocr import OcrEngine

        self.ctypes, self.wintypes = ctypes, wintypes
        self.user32, self.gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
        self.SoftwareBitmap, self.BGRA8 = SoftwareBitmap, BitmapPixelFormat.BGRA8
        self.engine = None
        try:  # augment names are matched in English, so prefer an English engine when installed
            from winrt.windows.globalization import Language
            en = Language("en-US")
            if OcrEngine.is_language_supported(en):
                self.engine = OcrEngine.try_create_from_language(en)
        except Exception:  # noqa: BLE001
            self.engine = None
        self.engine = self.engine or OcrEngine.try_create_from_user_profile_languages()
        if self.engine is None:
            raise RuntimeError("Windows text recognition isn't available (add an English language pack).")
        self.loop = asyncio.new_event_loop()
        self.lock = threading.Lock()
        self._labels: dict[tuple[str, int], tuple[bytes, int, int]] = {}

    def _dpi_aware(self) -> None:
        """Physical pixels on scaled displays (125%, 150%...), for whichever thread is reading."""
        try:
            self.user32.SetThreadDpiAwarenessContext(self.ctypes.c_void_p(-4))
        except (AttributeError, OSError):
            pass

    def game_client(self) -> tuple[int, int, int, int] | None:
        """(x, y, width, height) of the game's client area, if it's the window in front."""
        self._dpi_aware()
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

        with self.lock:  # the reader thread and a test capture can share this engine
            result = self.loop.run_until_complete(run())
        return " ".join(line.text for line in result.lines)


    def render_label(self, text: str, cap_height: int) -> tuple[bytes, int, int]:
        """A word drawn with GDI as black on white, its capitals about cap_height tall."""
        key = (text, cap_height)
        if key in self._labels:
            return self._labels[key]
        ct, g = self.ctypes, self.gdi32
        size = max(8, round(cap_height / 0.7))
        w, h = size * len(text) + size, size * 2
        dc = g.CreateCompatibleDC(None)
        screen_dc = self.user32.GetDC(0)
        bmp = g.CreateCompatibleBitmap(screen_dc, w, h)
        old = g.SelectObject(dc, bmp)
        font = g.CreateFontW(-size, 0, 0, 0, 700, 0, 0, 0, 0, 0, 0, 4, 0, "Segoe UI")
        old_font = g.SelectObject(dc, font)
        try:
            g.PatBlt(dc, 0, 0, w, h, 0x00FF0062)  # WHITENESS
            g.SetBkMode(dc, 1)
            g.SetTextColor(dc, 0)
            g.TextOutW(dc, size // 4, size // 3, text, len(text))

            class BITMAPINFOHEADER(ct.Structure):
                _fields_ = [("biSize", ct.c_uint32), ("biWidth", ct.c_int32), ("biHeight", ct.c_int32),
                            ("biPlanes", ct.c_uint16), ("biBitCount", ct.c_uint16), ("biCompression", ct.c_uint32),
                            ("biSizeImage", ct.c_uint32), ("biXPelsPerMeter", ct.c_int32),
                            ("biYPelsPerMeter", ct.c_int32), ("biClrUsed", ct.c_uint32), ("biClrImportant", ct.c_uint32)]

            bih = BITMAPINFOHEADER(ct.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
            buf = ct.create_string_buffer(w * h * 4)
            g.GetDIBits(dc, bmp, 0, h, buf, ct.byref(bih), 0)
        finally:
            g.SelectObject(dc, old_font)
            g.DeleteObject(font)
            g.SelectObject(dc, old)
            g.DeleteObject(bmp)
            g.DeleteDC(dc)
            self.user32.ReleaseDC(0, screen_dc)
        raw = bytearray(buf.raw)
        for i in range(0, len(raw), 4):  # black text on white, opaque
            v = 0 if min(raw[i], raw[i + 1], raw[i + 2]) < 128 else 255
            raw[i:i + 4] = bytes((v, v, v, 255))
        # trim to the text with a small margin
        rows = [y for y in range(h) if any(raw[(y * w + x) * 4] == 0 for x in range(w))]
        cols = [x for x in range(w) if any(raw[(y * w + x) * 4] == 0 for y in range(h))]
        if rows and cols:
            m = 2
            out = crop(bytes(raw), w, h, cols[0] - m, rows[0] - m, cols[-1] + m + 1, rows[-1] + m + 1)
        else:
            out = (bytes(raw), w, h)
        self._labels[key] = out
        return out

    def ocr_short(self, bgra: bytes, w: int, h: int, label: str) -> str:
        """Windows' text recognition skips lines that are only a few digits ("34", "2-1"); a word
        drawn in front ("Gold 34") makes it read them. The word is removed from the result."""
        th = text_height(bgra, w, h)
        if not th:
            return ""
        word = self.render_label(label, th)
        text = ""
        for gap in (max(4, th // 2), max(6, th)):  # a lone "0" is only read close to the word
            text = strip_label(self.ocr(*hstack(word, (bgra, w, h), gap)), label)
            if text:
                break
        return text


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
                 augment_names_fn: Callable[[], dict[str, str]] | None = None,
                 clock: Callable[[], float] = time.time):
        self.screen_factory = screen_factory
        self.level_fn = level_fn or (dict)
        self.augment_names_fn = augment_names_fn or (dict)
        self.interval = interval
        self.clock = clock
        self.matcher: AugmentMatcher | None = None
        self.samples: list[dict[str, Any]] = []
        self.offers: list[Offer] = []
        self._open: Offer | None = None
        self._round: str | None = None
        self._pending: str | None = None
        self._shop_visible = False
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
        self.samples, self.offers, self._open, self._round, self._pending = [], [], None, None, None
        self._started = self.clock()
        self._stop = threading.Event()
        self.status.update(running=True, error=None, reads=0, gold_reads=0, last=None)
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

    @staticmethod
    def _ocr(screen: Any, img: tuple[bytes, int, int], label: str | None) -> str:
        if label and hasattr(screen, "ocr_short"):
            return screen.ocr_short(*img, label)
        return screen.ocr(*img)

    @staticmethod
    def _scale(name: str, client: tuple[int, int, int, int]) -> int:
        return UPSCALE[name] * (2 if client[3] < 900 else 1)  # small windows: enlarge a little

    def read(self, screen: Any, name: str, client: tuple[int, int, int, int], thr: int | None = None,
             label: str | None = None) -> str:
        raw, w, h = screen.grab(scale_region(REGIONS_1080[name], client))
        return self._ocr(screen, prepare(raw, w, h, self._scale(name, client), thr), label)

    def read_round(self, screen: Any, client: tuple[int, int, int, int]) -> str | None:
        """Round text, trying a lower threshold when the screen is dimmed (e.g. behind augment cards)."""
        for thr in (None, 60):
            rnd = parse_round(self.read(screen, "round", client, thr, label="Stage"))
            if rnd:
                return rnd
        return None

    def read_gold(self, screen: Any, client: tuple[int, int, int, int]) -> int | None:
        raw, w, h = screen.grab(scale_region(REGIONS_1080["gold_strip"], client))
        digits = gold_digits(raw, w, h)
        self._shop_visible = digits is not None
        if digits is None:  # the shop bar isn't showing (scouting, carousel, augment pick)
            return None
        base = self._scale("gold_strip", client)
        for scale, thr in ((base, None), (base * 2, None), (base, 150)):  # a lone digit reads better larger
            gold = parse_gold(self._ocr(screen, prepare(*digits, scale, thr), "Gold"))
            if gold is not None:
                return gold
        return None

    def _accept_round(self, rnd: str | None) -> str | None:
        """Rounds only move forward and last at least half a minute, so a new reading must repeat
        (or be the first) before it's trusted; backward readings are misreads."""
        if rnd is None:
            return self._round
        if rnd == self._round:
            self._pending = None
            return self._round
        if self._round is not None and round_key(rnd) < round_key(self._round):
            return self._round
        if self._round is None or rnd == self._pending:
            self._round, self._pending = rnd, None
        else:
            self._pending = rnd
        return self._round

    def tick(self, screen: Any) -> None:
        client = screen.game_client()
        if client is None:
            self.status["last"] = "game window not in front"
            return
        now = self.clock() - self._started
        raw_round = self.read_round(screen, client)
        rnd = self._accept_round(raw_round)
        gold = self.read_gold(screen, client)
        live = self.level_fn() or {}
        if gold is None and isinstance(live.get("gold"), (int, float)) and live["gold"] > 0:
            gold = int(live["gold"])  # the game's own API, when it reports gold
        if not live.get("level") and self._shop_visible:
            live = {**live, "level": parse_level(self.read(screen, "level", client))}
        sample = {"t": round(now, 1), "round": rnd, "gold": gold, "level": live.get("level"),
                  "health": live.get("health")}
        if len(self.samples) < MAX_SAMPLES:
            self.samples.append(sample)
        self.status["reads"] += 1
        if gold is not None:
            self.status["gold_reads"] = self.status.get("gold_reads", 0) + 1
        self.status["last"] = f"{rnd or '?'} · {gold if gold is not None else '?'} gold"
        # The shop bar is hidden while augment cards are up, so the cards are only read then (or while
        # an offer is open, plus every few seconds in case the coin wasn't found): far less work.
        if not self._shop_visible or self._open is not None or self.status["reads"] % 4 == 0:
            self._augments(screen, client, raw_round or rnd, now)

    def _augments(self, screen: Any, client: tuple[int, int, int, int], rnd: str | None, now: float) -> None:
        if not self.matcher:
            return
        found = [self.matcher.match(self.read(screen, s, client)) for s in AUG_SLOTS]
        if sum(1 for f in found if f) >= 2:
            if self._open is None:
                self._open = Offer(rnd, now)
            elif rnd and self._open.round != rnd and (self._open.round is None
                                                       or round_key(rnd) > round_key(self._open.round)):
                self._open.round = rnd  # the round on screen during the pick beats the one carried over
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
        """Save the game window and each region as IRIS sees it right now, with what it read
        (for checking the positions on your setup)."""
        screen = self._screen
        if screen is None:
            screen, err = self.screen_factory()
            if screen is None:
                raise RuntimeError(err or "Screen reading isn't available.")
        client = screen.game_client()
        if client is None:
            raise RuntimeError("Bring the TFT window to the front first (Borderless or Windowed mode).")
        folder.mkdir(parents=True, exist_ok=True)
        out: dict[str, Any] = {}
        stamp = time.strftime("%Y%m%d-%H%M%S")
        x, y, w, h = client
        raw, fw, fh = screen.grab((x, y, x + w, y + h))
        (folder / f"{stamp}-window.bmp").write_bytes(to_bmp(raw, fw, fh))
        for name, box in REGIONS_1080.items():
            raw, w, h = screen.grab(scale_region(box, client))
            if name == "gold_strip":
                digits = gold_digits(raw, w, h)
                out["coin_found"] = digits is not None
                if digits is not None:
                    raw, w, h = digits
            img, w2, h2 = prepare(raw, w, h, UPSCALE[name])
            (folder / f"{stamp}-{name}.bmp").write_bytes(to_bmp(raw, w, h))
            (folder / f"{stamp}-{name}-ocr.bmp").write_bytes(to_bmp(img, w2, h2) if w2 else b"")
            out[name] = screen.ocr(img, w2, h2) if w2 else ""
        out["round_read"] = self.read_round(screen, client)
        out["gold_read"] = self.read_gold(screen, client)
        if self.matcher is None:
            self.matcher = AugmentMatcher(self.augment_names_fn())
        out["augments_read"] = [self.matcher.match(out[s]) for s in AUG_SLOTS]
        return {"folder": str(folder), "client": client, "text": out}
