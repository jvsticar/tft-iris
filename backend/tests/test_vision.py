from iris.econ import analyse_econ, augment_choices, augment_points, clean_gold, econ_points, rounds
from iris.vision import (AugmentMatcher, ScreenWatcher, parse_gold, parse_round, prepare, scale_region,
                         to_bmp)


def test_parsers():
    assert parse_round("Stage 3-2") == "3-2" and parse_round("4 - 1") == "4-1" and parse_round("2–5") == "2-5"
    assert parse_round("") is None and parse_round("13") is None and parse_round("9-9") is None
    assert parse_gold("54") == 54 and parse_gold(" 1O ") == 10 and parse_gold("abc") is None
    assert parse_gold("1234") is None and parse_gold(None) is None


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
    img, w, h = prepare(bytes([250, 250, 250, 255, 10, 10, 10, 255]), 2, 1, 2)
    assert (w, h) == (4, 2) and img[0] == 0 and img[8] == 255 and len(img) == 4 * 2 * 4
    assert to_bmp(img, w, h)[:2] == b"BM"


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
        return bytes(4 * (box[2] - box[0]) * (box[3] - box[1])), box[2] - box[0], box[3] - box[1]

    def ocr(self, img, w, h):
        return (self.cur or {}).get(self.region, "")


def test_screen_watcher_reads_gold_rounds_and_offers():
    names = {"A1": "Cybernetic Implants II", "A2": "Jeweled Lotus", "A3": "Pandora's Items", "A4": "Tiny Titans"}
    offer = {"aug0": "Cybernetic Implants II", "aug1": "Jeweled Lotus", "aug2": "Pandora's Items"}
    rerolled = {**offer, "aug1": "Tiny Titans"}
    frames = [{"round": "2-1", "gold": "12", **offer}, {"round": "2-1", "gold": "12", **rerolled},
              {"round": "2-1", "gold": "10"}, None, {"round": "2-2", "gold": "16"}, {"gold": "20"}, {"gold": "22"}]
    sw = ScreenWatcher(level_fn=lambda: {"level": 4, "health": 100})
    sw.matcher = AugmentMatcher(names)
    screen = FakeScreen(frames)
    for _ in range(7):
        sw.tick(screen)
    res = sw.stop()
    assert [s["gold"] for s in res["samples"]] == [12, 12, 10, 16, 20, 22]
    assert res["samples"][-1]["round"] == "2-2"   # carried forward when the round isn't readable
    assert [(o["round"], o["slots"]) for o in res["augment_offers"]] == [("2-1", [["A1"], ["A2", "A4"], ["A3"]])]
    assert sw.status["reads"] == 6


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
