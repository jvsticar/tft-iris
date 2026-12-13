"""Windows-only smoke test for the screen reader, run in CI.

Draws a fake 1920x1080 TFT frame with GDI (round, gold coin and number, level, augment card names),
then runs the real reader (Windows text recognition included) over it. It can't use the game's
own art, so it checks the plumbing and the OCR path rather than exact positions in a real game.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

sys.path.insert(0, __file__.rsplit("scripts", 1)[0])

from iris import vision

W, H = 1920, 1080
gdi, user = ctypes.windll.gdi32, ctypes.windll.user32
gdi.CreateFontW.restype = wintypes.HFONT
gdi.CreateCompatibleDC.restype = wintypes.HDC
gdi.CreateDIBSection.restype = wintypes.HBITMAP
gdi.CreateSolidBrush.restype = wintypes.HBRUSH
gdi.SelectObject.restype = wintypes.HGDIOBJ
gdi.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32), ("biHeight", ctypes.c_int32),
                ("biPlanes", ctypes.c_uint16), ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
                ("biSizeImage", ctypes.c_uint32), ("biXPelsPerMeter", ctypes.c_int32),
                ("biYPelsPerMeter", ctypes.c_int32), ("biClrUsed", ctypes.c_uint32), ("biClrImportant", ctypes.c_uint32)]


def rgb(r, g, b):
    return r | (g << 8) | (b << 16)


def frame(round_text: str, gold: str | None, cards: list[str] | None) -> bytes:
    dc = gdi.CreateCompatibleDC(None)
    bits = ctypes.c_void_p()
    bih = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), W, -H, 1, 32, 0, 0, 0, 0, 0, 0)
    bmp = gdi.CreateDIBSection(dc, ctypes.byref(bih), 0, ctypes.byref(bits), None, 0)
    gdi.SelectObject(dc, bmp)
    bg = gdi.CreateSolidBrush(rgb(24, 28, 34))
    user.FillRect(dc, ctypes.byref(wintypes.RECT(0, 0, W, H)), bg)
    gdi.SetBkMode(dc, 1)  # transparent

    def text(x, y, s, size, color=(235, 235, 225)):
        font = gdi.CreateFontW(-size, 0, 0, 0, 700, 0, 0, 0, 0, 0, 0, 4, 0, "Segoe UI")
        old = gdi.SelectObject(dc, font)
        gdi.SetTextColor(dc, rgb(*color))
        gdi.TextOutW(dc, x, y, s, len(s))
        gdi.SelectObject(dc, old)
        gdi.DeleteObject(font)

    text(790, 8, round_text, 20, (200, 190, 160))
    if gold is not None:
        coin = gdi.CreateSolidBrush(rgb(200, 170, 110))
        old = gdi.SelectObject(dc, coin)
        gdi.Ellipse(dc, 985, 887, 999, 903)
        gdi.SelectObject(dc, old)
        text(1010, 882, gold, 24)
        text(290, 882, "Lvl. 6", 20)
    for i, name in enumerate(cards or []):
        x1, _, x2, _ = vision.REGIONS_1080[f"aug{i}"]
        text((x1 + x2) // 2 - len(name) * 6, 530, name, 22)
    data = ctypes.string_at(bits, W * H * 4)
    gdi.DeleteObject(bmp)
    gdi.DeleteDC(dc)
    return data


class FrameScreen(vision.WindowsScreen):
    """The real OCR engine, reading drawn frames instead of the screen."""

    def __init__(self):
        super().__init__()
        self.frames: list[bytes] = []
        self.cur = b""

    def game_client(self):
        self.cur = self.frames.pop(0)
        return (0, 0, W, H)

    def grab(self, box):
        x1, y1, x2, y2 = box
        return vision.crop(self.cur, W, H, x1, y1, x2, y2)


def pack(img: bytes, w: int, h: int) -> str:
    """A 1-bit picture of a prepared image, small enough for a build annotation."""
    import base64
    import zlib
    bits = bytes(1 if img[i] < 128 else 0 for i in range(0, w * h * 4, 4))
    return f"{w}x{h}:" + base64.b64encode(zlib.compress(bits, 9)).decode()


def opaque(raw: bytes) -> bytes:
    return bytes(255 if i % 4 == 3 else b for i, b in enumerate(raw))


def inverted(raw: bytes) -> bytes:
    return bytes(255 if i % 4 == 3 else 255 - b for i, b in enumerate(raw))


def diagnose(fs: "FrameScreen") -> str:
    """What the OCR returns for the short regions, with and without the helper word."""
    out = []
    for rnd, gold in (("2-1", "34"), ("4-5", "7"), ("3-2", "108")):
        f = frame(rnd, gold, None)
        for name, label in (("round", "Stage"), ("gold_strip", "Gold"), ("level", None)):
            raw, w, h = vision.crop(f, W, H, *vision.REGIONS_1080[name])
            if name == "gold_strip":
                d = vision.gold_digits(raw, w, h)
                if d is None:
                    out.append(f"{gold}: coin not found")
                    continue
                raw, w, h = d
            for scale in (1, 2):
                img = vision.prepare(raw, w, h, scale)
                txt = fs.ocr_short(*img, label) if label else fs.ocr(*img)
                out.append(f"{name}[{rnd}/{gold}] x{scale}: {txt!r}")
    return " | ".join(out)


def main() -> int:
    screen, err = vision.make_screen()
    print("make_screen:", "ok" if screen else err)
    if screen is None:
        print(f"::warning::Screen reader smoke FAILED: {err}")
        return 1
    fs = FrameScreen()
    try:
        print(f"::notice::OCR diagnosis: {diagnose(fs)}")
    except Exception as e:  # noqa: BLE001
        print(f"::warning::OCR diagnosis crashed: {e!r}")
    names = {"A": "Cooking Pot", "B": "Jeweled Lotus", "C": "Pandora's Items II"}
    fs.frames = [frame("2-1", "12", None), frame("2-1", None, list(names.values())),
                 frame("2-1", None, list(names.values())), frame("2-2", "34", None), frame("2-2", "34", None),
                 frame("2-3", "56", None), frame("2-3", "56", None), frame("2-5", "7", None), frame("2-5", "108", None)]
    sw = vision.ScreenWatcher(screen_factory=lambda: (fs, None))
    sw.matcher = vision.AugmentMatcher(names)
    for _ in range(len(fs.frames)):
        sw.tick(fs)
        print("tick:", sw.status["last"])
    res = sw.stop()
    golds = [s["gold"] for s in res["samples"]]
    rounds = [s["round"] for s in res["samples"]]
    levels = [s["level"] for s in res["samples"]]
    print("gold:", golds, "rounds:", rounds, "levels:", levels, "offers:", res["augment_offers"])
    ok = (golds == [12, None, None, 34, 34, 56, 56, 7, 108] and rounds[-1] == "2-5" and 6 in levels
          and res["augment_offers"] and res["augment_offers"][0]["slots"] == [["A"], ["B"], ["C"]])
    summary = f"gold={golds} rounds={rounds} levels={levels} offers={res['augment_offers']}"
    # A build annotation, so the result is visible without reading the log.
    print(f"::{'notice' if ok else 'warning'}::Screen reader smoke {'PASSED' if ok else 'FAILED'}: {summary}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
