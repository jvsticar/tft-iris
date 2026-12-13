from iris.econ import analyse_econ, augment_choices, augment_points, clean_gold, econ_points, rounds
from iris.vision import (AugmentMatcher, parse_level, ScreenWatcher, find_coin, gold_digits, parse_gold, parse_round, prepare,
                         scale_region, to_bmp)


def test_parsers():
    assert parse_round("Stage 3-2") == "3-2" and parse_round("4 - 1") == "4-1" and parse_round("2–5") == "2-5"
    assert parse_round("") is None and parse_round("9-9") is None and parse_round("123") is None
    assert parse_round("#21") == "2-1"   # dash lost by the OCR
    assert parse_gold("54") == 54 and parse_gold(" 1O ") == 10 and parse_gold("10B") == 108 and parse_gold("abc") is None
    assert parse_gold("1234") is None and parse_gold(None) is None
    assert parse_level("| Lvl. 2 a") == 2 and parse_level("Nv. 10") == 10 and parse_level("LVI- 6") == 6 and parse_level("0/2") is None


def test_augment_matcher():
    m = AugmentMatcher({"A1": "Cybernetic Implants II", "A2": "Jeweled Lotus", "A3": "Pandora's Items"})
    assert m.match("Cybernetic Implants II") == "A1"
    assert m.match("Cybemetic lmplants II") == "A1"     # typical OCR slips
    assert m.match("Pandoras Items") == "A3"
    assert m.match("Gold") is None and m.match("") is None


def test_scale_and_prepare():
    assert scale_region((960, 540, 1920, 1080), (0, 0, 1920, 1080)) == (960, 540, 1920, 1080)
    assert scale_region((960, 540, 1920, 1080), (100, 50, 2560, 1440)) == (1380, 770, 2660, 1490)
    # 2x1 image: one bright pixel, one dark -> black text on white, scaled 2x
    # 2x1 image: one bright pixel, one dark -> black text on white, scaled 2x, with a 12 px white margin
    img, w, h = prepare(bytes([250, 250, 250, 255, 10, 10, 10, 255]), 2, 1, 2)
    assert (w, h) == (28, 26) and len(img) == 28 * 26 * 4
    at = lambda x, y: img[(y * w + x) * 4]  # noqa: E731
    assert at(0, 0) == 255 and at(12, 12) == 0 and at(13, 13) == 0 and at(14, 12) == 255
    assert to_bmp(img, w, h)[:2] == b"BM"


def strip(coin_at=None, w=400, h=36):
    """A gold strip (BGRA): dark bar, a tan coin 12 px wide, white digits after it."""
    px = bytearray(bytes((40, 30, 20, 255)) * (w * h))
    if coin_at is not None:
        for y in range(10, 26):
            for x in range(coin_at, coin_at + 12):
                px[(y * w + x) * 4:(y * w + x) * 4 + 3] = bytes((110, 170, 200))   # B, G, R
            for x in range(coin_at + 20, coin_at + 40):
                px[(y * w + x) * 4:(y * w + x) * 4 + 3] = bytes((240, 240, 240))
        # the orange odds icon must not count as the coin
        for y in range(10, 26):
            for x in range(10, 22):
                px[(y * w + x) * 4:(y * w + x) * 4 + 3] = bytes((31, 146, 243))
    return bytes(px), w, h


def test_find_coin_and_digits():
    assert find_coin(*strip(None)) is None and gold_digits(*strip(None)) is None
    assert find_coin(*strip(200)) == (200, 211)
    raw, w, h = gold_digits(*strip(200))
    assert (w, h) == (52, 36)


class FakeScreen:
    """Plays back what each region 'says' per tick."""

    def __init__(self, frames):
        self.frames = list(frames)
        self.cur = {}
        self.region = None

    def game_client(self):
        self.cur = self.frames.pop(0) if self.frames else {}
        return None if self.cur is None else (0, 0, 1920, 1080)

    def grab(self, box):
        from iris.vision import REGIONS_1080
        self.region = next(k for k, v in REGIONS_1080.items() if v == box)
        if self.region == "gold_strip":
            return strip(150 if (self.cur or {}).get("gold") else None)
        return bytes(4 * (box[2] - box[0]) * (box[3] - box[1])), box[2] - box[0], box[3] - box[1]

    def ocr(self, img, w, h):
        return (self.cur or {}).get("gold" if self.region == "gold_strip" else self.region, "")


def test_screen_watcher_reads_gold_rounds_and_offers():
    names = {"A1": "Cybernetic Implants II", "A2": "Jeweled Lotus", "A3": "Pandora's Items", "A4": "Tiny Titans"}
    offer = {"aug0": "Cybernetic Implants II", "aug1": "Jeweled Lotus", "aug2": "Pandora's Items"}
    rerolled = {**offer, "aug1": "Tiny Titans"}
    # the shop bar (and so the gold) is hidden while augment cards are up
    frames = [{"round": "2-1", "gold": "12"}, {"round": "2-1", **offer}, {"round": "2-1", **rerolled},
              {"round": "2-1", "gold": "10"}, None, {"round": "2-2", "gold": "16"}, {"round": "1-4", "gold": "20"},
              {"round": "2-2", "gold": "22"}, {"gold": "23"}]
    sw = ScreenWatcher(level_fn=lambda: {"level": 4, "health": 100})
    sw.matcher = AugmentMatcher(names)
    screen = FakeScreen(frames)
    for _ in range(9):
        sw.tick(screen)
    res = sw.stop()
    assert [s["gold"] for s in res["samples"]] == [12, None, None, 10, 16, 20, 22, 23]
    # a new round counts once read twice; going backwards is a misread; carried forward when unreadable
    assert [s["round"] for s in res["samples"]] == ["2-1", "2-1", "2-1", "2-1", "2-1", "2-1", "2-2", "2-2"]
    assert [(o["round"], o["slots"]) for o in res["augment_offers"]] == [("2-1", [["A1"], ["A2", "A4"], ["A3"]])]
    assert sw.status["reads"] == 8 and sw.status["gold_reads"] == 6


def samples(rows):
    out, t = [], 0
    for rnd, golds, level, hp in rows:
        for g in golds:
            out.append({"t": t, "round": rnd, "gold": g, "level": level, "health": hp})
            t += 1
    return out


def test_econ_analysis():
    data = samples([
        ("2-1", [4, 2], 4, 100), ("2-2", [8, 8], 4, 100), ("2-3", [14, 14], 5, 98), ("2-5", [24, 24], 6, 95),
        ("3-1", [36, 36], 6, 90), ("3-2", [52, 99, 52], 6, 84), ("3-3", [55, 55], 6, 80),   # 99 is a misread
        ("3-5", [74, 74], 7, 72), ("4-1", [78, 80], 7, 65), ("4-2", [82, 40, 12], 8, 60), ("4-3", [80, 80], 8, 55)])
    assert 99 not in [s["gold"] for s in clean_gold(data)]
    rs = rounds(data)
    assert rs[0]["round"] == "2-1" and rs[-1]["round"] == "4-3"
    e = analyse_econ(data)
    assert e["level_at"]["8"] == "4-2" and e["level_at"]["6"] == "2-5" and e["first_50"] == "3-2"
    assert e["rolldowns"] == [{"round": "4-2", "from": 82, "to": 12, "spent": 70, "level": 8}]
    assert {x["round"] for x in e["lost_hp_while_rich"]} >= {"3-3", "3-5"}
    assert len(e["hoard_rounds"]) == 4
    codes = {c for _, c, _ in econ_points(e)}
    assert {"interest", "first_50", "rolldown", "bled_rich", "hoarded", "level_8"} <= codes
    assert analyse_econ([]) is None


def test_augment_choices():
    stats = {"A1": {"games": 100, "avg_placement": 4.6, "stages": {"2-1": {"games": 40, "avg_placement": 4.7}},
                    "best_lines": [{"comp": "L", "games": 20, "avg_placement": 4.2}]},
             "A2": {"games": 100, "avg_placement": 4.2, "stages": {"2-1": {"games": 40, "avg_placement": 4.1}}},
             "A3": {"games": 3, "avg_placement": 3.0},
             "B1": {"games": 50, "avg_placement": 4.0, "stages": {"3-2": {"games": 30, "avg_placement": 3.9}}},
             "B2": {"games": 50, "avg_placement": 4.5, "stages": {"3-2": {"games": 30, "avg_placement": 4.4}}}}
    names = {k: k + " name" for k in stats}
    offers = [{"round": "2-1", "slots": [["A1"], ["A2"], ["A3"]]}, {"round": "3-2", "slots": [["B1"], ["B2", "B3"], []]}]
    ch = augment_choices(offers, ["A1", "B1"], stats, names, "L")
    assert ch[0]["verdict"] == "better_option" and ch[0]["best_alternative"]["name"] == "A2 name"
    assert next(o for o in ch[0]["options"] if o["picked"])["stats"]["with_line"] == 4.2
    assert next(o for o in ch[0]["options"] if o["augment"] == "A3")["stats"] is None   # too few games
    assert ch[1]["verdict"] == "best_option" and ch[1]["rerolled"]
    pts = augment_points(ch)
    assert pts[0][0] == "bad" and "took A1 name" in pts[0][2] and pts[1][0] == "good"


def test_label_helpers():
    from iris.vision import hstack, strip_label, text_height
    black, white = bytes((0, 0, 0, 255)), bytes((255, 255, 255, 255))
    a = (black * 4, 2, 2)                 # 2x2 black
    b = (white * 3 + black * 3 + white * 3, 3, 3)  # 3x3 with a black middle row
    img, w, h = hstack(a, b, 1)
    assert (w, h) == (6, 3) and len(img) == 6 * 3 * 4
    assert text_height(*b) == 1 and text_height(white * 4, 2, 2) == 0
    assert strip_label("Gold 34", "Gold") == "34" and strip_label("Stage 2-1", "Stage") == "2-1"
    assert strip_label("Go1d 34", "Gold") == "34" and strip_label("34", "Gold") == "34"
