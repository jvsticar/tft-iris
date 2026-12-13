"""Windows-only CI check: run the screen reader (real Windows text recognition) over public TFT
screenshots from other open-source TFT projects, downloaded at build time (not stored here)."""

from __future__ import annotations

import io
import sys
import urllib.request

sys.path.insert(0, __file__.rsplit("scripts", 1)[0])

from PIL import Image  # noqa: E402

from iris import vision  # noqa: E402

RAW = "https://raw.githubusercontent.com/"
# (screenshot, round, gold, augment names on the cards or None)
FRAMES = [
    ("lexuankyxd/TFT-Bot/HEAD/b.png", "1-3", 0, None),
    ("lexuankyxd/TFT-Bot/HEAD/a.png", "2-1", None, ["Pandora's Items II", "Evolve and Overcome", "Cooking Pot"]),
    ("AdriaGual/TFT_BOT/HEAD/screenshotItem.png", "2-3", 14, None),
    ("AdriaGual/TFT_BOT/HEAD/screenshotItem2.png", "3-7", 116, None),
    ("ZhongliangGuo/TFT-Copilot/HEAD/examples/my_board.png", "2-6", 24, None),
]


class ImageScreen(vision.WindowsScreen):
    def set(self, im: Image.Image) -> None:
        r, g, b, a = im.convert("RGBA").split()
        self.w, self.h = im.size
        self.data = Image.merge("RGBA", (b, g, r, Image.new("L", im.size, 255))).tobytes()

    def game_client(self):
        return (0, 0, self.w, self.h)

    def grab(self, box):
        return vision.crop(self.data, self.w, self.h, *box)


def main() -> int:
    screen = ImageScreen()
    results, ok = [], True
    names = {"A": "Pandora's Items II", "B": "Evolve and Overcome", "C": "Cooking Pot", "D": "Jeweled Lotus"}
    for path, want_round, want_gold, cards in FRAMES:
        with urllib.request.urlopen(RAW + path, timeout=30) as r:
            screen.set(Image.open(io.BytesIO(r.read())))
        sw = vision.ScreenWatcher()
        sw.matcher = vision.AugmentMatcher(names)
        client = screen.game_client()
        rnd, gold = sw.read_round(screen, client), sw.read_gold(screen, client)
        augs = [sw.matcher.match(sw.read(screen, s, client)) for s in vision.AUG_SLOTS]
        want_augs = [next(k for k, v in names.items() if v == c) for c in cards] if cards else None
        good = rnd == want_round and gold == want_gold and (want_augs is None or augs == want_augs)
        ok &= good
        if gold != want_gold and want_gold is not None:
            raw, w, h = screen.grab(vision.scale_region(vision.REGIONS_1080["gold_strip"], client))
            d = vision.gold_digits(raw, w, h)
            tries = []
            for sc in (1, 2, 3, 4):
                img = vision.prepare(*d, sc) if d else None
                if img:
                    tries.append(f"x{sc} short={screen.ocr_short(*img, 'Gold')!r} label-raw="
                                 f"{screen.ocr(*vision.hstack(screen.render_label('Gold', vision.text_height(*img)), img, 8))!r}")
            results.append(f"gold tries: {tries}")
        results.append(f"{path.split('/')[-1]}: round {rnd} (want {want_round}), gold {gold} (want {want_gold})"
                       + (f", cards {augs}" if cards else "") + ("" if good else " MISMATCH"))
    print(f"::{'notice' if ok else 'warning'}::Real-frame check {'PASSED' if ok else 'FAILED'}: " + " | ".join(results))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
