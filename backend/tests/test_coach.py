import json
import random
import threading
import urllib.error
import urllib.request

import pytest

from iris.app_update import AppUpdater, parse_version
from iris.appconfig import ConfigStore
from iris.assistant import Iris
from iris.coach import Coach
from iris.games import AccountError, GameHistory, GameSync, parse_riot_id
from iris.knowledge import ToolError, run_tool
from iris.live import GameWatcher, _lcu_from_cmdline, _lcu_from_lockfile, snapshot
from iris.review import review_game, stage_label, trends
from iris.server import serve
from meta_engine.config import Settings

from . import fixtures
from .test_iris import kb  # noqa: F401  (fixture)


def my_match(match_id="NA1_9", seed=5, me_index=0):
    m = fixtures.make_match(match_id, random.Random(seed))
    for i, p in enumerate(m["info"]["participants"]):
        if i == me_index:
            p["puuid"] = "me"
    m["metadata"]["participants"] = [p["puuid"] for p in m["info"]["participants"]]
    return m


# ---------------------------------------------------------------- review

def test_stage_label():
    assert stage_label(3) == "1-3" and stage_label(5) == "2-1" and stage_label(11) == "2-7" and stage_label(12) == "3-1"
    assert stage_label(None) is None


def test_review_compares_to_meta(kb):  # noqa: F811
    m = my_match()
    me = next(p for p in m["info"]["participants"] if p["puuid"] == "me")
    me.update(placement=6, gold_left=22, level=7)
    me["units"] = me["units"][:5]  # board not full
    r = review_game(m, "me", kb.static, kb.meta)
    codes = {f["code"] for f in r["findings"]}
    assert r["placement"] == 6 and r["comp"] is not None
    assert {"gold_unspent", "board_not_full"} <= codes
    assert len(r["lobby"]) == 8 and sum(p["you"] for p in r["lobby"]) == 1
    assert r["augments"] and "overall" in r["augments"][0]
    # Augment stats disappear in-game.
    hidden = review_game(m, "me", kb.static, kb.meta, in_game=True)
    assert hidden["augment_stats_hidden"] and "overall" not in hidden["augments"][0]
    assert {f["code"] for f in hidden["findings"] if f["area"] == "augments"} == {"hidden"}
    assert [x["key"] for x in r["sections"]] == ["augments", "line", "economy"]
    assert all(x["grade"] in ("good", "bad", "mixed", "neutral") for x in r["sections"])
    assert any(f["area"] == "augments" and f["code"] != "hidden" for f in r["findings"])
    assert "level_behind_lobby" in codes or "level_behind_stage" in codes or me["level"] >= 7
    with pytest.raises(ValueError):
        review_game(m, "someone-else", kb.static, kb.meta)


def test_review_uses_recording(kb):  # noqa: F811
    rec = [{"game_time": 300, "level": 5, "gold": 30}, {"game_time": 900, "level": 8, "gold": 10}]
    r = review_game(my_match(), "me", kb.static, kb.meta, recording=rec)
    assert r["timeline"] and any(f["code"] == "reached_8" for f in r["findings"])


def test_trends():
    rs = [{"placement": p, "queue": "Ranked", "comp": {"name": "A"} if p < 5 else None,
           "findings": [{"kind": "bad", "code": "gold_unspent"}] if p > 4 else []} for p in (1, 3, 6, 8)]
    t = trends(rs)
    assert t["avg_placement"] == 4.5 and t["top4_rate"] == 0.5 and t["wins"] == 1
    assert t["recurring_issues"] == [{"issue": "gold_unspent", "games": 2}]
    assert trends([]) == {"games": 0}


# ----------------------------------------------------------- history/sync

class FakeRiot:
    def __init__(self, matches):
        self.matches = {m["metadata"]["match_id"]: m for m in matches}
        self.account_calls = 0

    def account_by_riot_id(self, name, tag):
        self.account_calls += 1
        return {"puuid": "me"} if (name, tag) == ("Me", "NA1") else None

    def match_ids(self, puuid, count=20, start_time=None):
        return list(self.matches)[:count]

    def match(self, mid):
        return self.matches[mid]


def test_parse_riot_id():
    assert parse_riot_id(" Hide on bush#KR1 ") == ("Hide on bush", "KR1")
    for bad in ("nohash", "#tag", "name#"):
        with pytest.raises(AccountError):
            parse_riot_id(bad)


def test_sync_downloads_new_games(tmp_path):
    riot = FakeRiot([my_match("NA1_1", 1), my_match("NA1_2", 2)])
    hist = GameHistory(tmp_path / "g.sqlite")
    rid = {"v": "Me#NA1"}
    sync = GameSync(hist, lambda: Settings(api_key="x"), lambda: rid["v"], client_factory=lambda s: riot)
    assert sync.sync()["new"] == 2 and sync.sync()["new"] == 0
    assert riot.account_calls == 1 and {g["match_id"] for g in hist.list("me")} == {"NA1_1", "NA1_2"}
    rid["v"] = "Nobody#NA1"
    with pytest.raises(AccountError):
        sync.sync()
    assert "doesn't know" in sync.status["error"]
    no_key = GameSync(hist, lambda: Settings(api_key=None), lambda: "Me#NA1", client_factory=lambda s: riot)
    with pytest.raises(AccountError):
        no_key.sync()


def test_recording_links_to_match(tmp_path):
    hist = GameHistory(tmp_path / "g.sqlite")
    m = my_match()
    start = m["info"]["game_datetime"] / 1000
    hist.save_recording(start - 60, start + 1800, "Me#NA1", [{"game_time": 1, "level": 3}])
    assert hist.recording_for(m) == [{"game_time": 1, "level": 3}]
    other = my_match("NA1_10")
    other["info"]["game_datetime"] += 10 ** 8
    assert hist.recording_for(other) is None


def make_coach(kb, tmp_path, matches):  # noqa: F811
    hist = GameHistory(tmp_path / "g.sqlite")
    riot = FakeRiot(matches)
    sync = GameSync(hist, lambda: Settings(api_key="x"), lambda: "Me#NA1", client_factory=lambda s: riot)
    return Coach(kb, hist, sync, sleep=lambda s: None), riot


def test_coach_reviews_and_tools(kb, tmp_path):  # noqa: F811
    coach, _ = make_coach(kb, tmp_path, [my_match("NA1_1", 1), my_match("NA1_2", 2)])
    with pytest.raises(ToolError):
        coach.review()
    coach.sync_now()
    games = coach.games()
    assert len(games["games"]) == 2 and games["trends"]["games"] == 2
    assert run_tool(kb, "game_review", {})["match_id"] in ("NA1_1", "NA1_2")
    assert run_tool(kb, "my_games", {"limit": 5})["trends"]["games"] == 2
    r = run_tool(kb, "game_review", {"match_id": "NA1_1"})
    assert all(isinstance(b, str) for b in r["board"])


def test_after_game_fetches_new_game(kb, tmp_path):  # noqa: F811
    coach, riot = make_coach(kb, tmp_path, [my_match("NA1_1", 1)])
    coach.sync_now()
    riot.matches = {"NA1_2": my_match("NA1_2", 2), **riot.matches}
    coach._fetch_finished_game()
    assert coach.new_review == "NA1_2" and not coach.waiting_for_game
    coach.after_game({"started_at": 1.0, "ended_at": 2.0, "riot_id": "Me#NA1", "snapshots": [{"level": 4}]})
    rows = coach.history.db.execute("SELECT COUNT(*) FROM recordings").fetchone()[0]
    assert rows == 1


# ------------------------------------------------------------------ live

class FakeLive:
    def __init__(self):
        self.stats = None

    def get(self, path):
        if path == "/gamestats":
            return self.stats
        if path == "/activeplayername":
            return "Me#NA1"
        if path == "/allgamedata":
            return {"activePlayer": {"level": 5, "currentGold": 32.0, "championStats": {"currentHealth": 80.0}},
                    "gameData": {"gameTime": 312.4}}
        return None


def test_watcher_detects_tft_games_and_records():
    live, events = FakeLive(), []
    t = {"now": 0.0}
    w = GameWatcher(lambda s: events.append(("start", s)), lambda s: events.append(("end", s)),
                    client=live, lcu=FakeLcu(), record_every=10, clock=lambda: t["now"])
    w.poll()
    assert events == []
    live.stats = {"gameMode": "CLASSIC"}  # a League game is detected as League
    w.poll()
    assert events[0][0] == "start" and events[0][1]["game"] == "lol"
    live.stats = {"gameMode": "TFT"}       # a different game: the League one ends, TFT starts
    w.poll()
    assert [e[0] for e in events] == ["start", "end", "start"] and events[1][1]["game"] == "lol"
    events.clear()
    w.snapshots = []
    t["now"] = 5
    w.poll()  # too soon to record again
    t["now"] = 11
    w.poll()
    assert events == [] and w.status()["game"] == "tft" and w.riot_id == "Me#NA1"
    assert len(w.snapshots) == 1 and w.snapshots[0] == {"game_time": 312.4, "level": 5, "gold": 32.0, "health": 80.0}
    live.stats = None
    w.poll()
    assert len(events) == 0  # one miss is a blip
    w.poll()
    assert events[0][0] == "end" and len(events[0][1]["snapshots"]) == 1 and not w.in_game


class FakeLcu:
    def __init__(self, session=None):
        self.session, self.found = session, session is not None

    def get(self, path):
        if path == "/lol-gameflow/v1/session":
            return self.session
        if path == "/lol-summoner/v1/current-summoner" and self.found:
            return {"gameName": "Client Me", "tagLine": "OCE"}
        return None


def test_watcher_uses_league_client_first():
    live, lcu, events = FakeLive(), FakeLcu({"phase": "ChampSelect", "map": {"id": 22}}), []
    w = GameWatcher(lambda s: events.append(("start", s)), lambda s: events.append(("end", s)),
                    client=live, lcu=lcu, clock=lambda: 0.0)
    live.stats = {"gameMode": "TFT"}
    w.poll()
    assert events == [] and w.status()["diagnostics"]["phase"] == "ChampSelect"
    lcu.session = {"phase": "InProgress", "gameData": {"queue": {"gameMode": "TFT"}}}
    live.stats = None  # the game's own API isn't up yet: the League client is enough
    w.poll()
    assert events[0][0] == "start" and events[0][1]["riot_id"] == "Client Me#OCE"
    lcu.session = {"phase": "InProgress", "map": {"gameMode": "CLASSIC"}}  # now a League game
    w.poll()
    assert [e[0] for e in events] == ["start", "end", "start"] and events[-1][1]["game"] == "lol"


def test_watcher_falls_back_to_game_client_with_unknown_mode():
    live, events = FakeLive(), []
    w = GameWatcher(lambda s: events.append("start"), lambda s: events.append("end"),
                    client=live, lcu=FakeLcu(), clock=lambda: 0.0)
    live.stats = {"gameMode": ""}
    w.poll()
    assert events == ["start"] and w.status()["diagnostics"]["league_client"] == "not found"


def test_lcu_credentials():
    assert _lcu_from_cmdline(["x.exe", "--app-port=50123", "--remoting-auth-token=abc"]) == (50123, "abc")
    assert _lcu_from_cmdline(["x.exe"]) is None
    assert _lcu_from_lockfile("LeagueClient:1234:50123:secret:https") == (50123, "secret")
    assert _lcu_from_lockfile("junk") is None


def test_snapshot_ignores_missing_fields():
    assert snapshot({}) == {}
    assert snapshot({"gameData": {"gameTime": 10.123}}) == {"game_time": 10.1}


# ------------------------------------------------------------ app update

def test_app_updater():
    assert parse_version("v0.1.12") == (0, 1, 12) and parse_version("0.0.0-dev") is None
    rel = {"tag_name": "v0.1.20", "html_url": "u", "body": "notes",
           "assets": [{"name": "IRIS-Setup-0.1.20.exe", "browser_download_url": "https://x/IRIS-Setup-0.1.20.exe", "size": 1}]}
    up = AppUpdater("0.1.10", fetch=lambda url: rel)
    info = up.check()
    assert info["available"] and info["latest"]["installer"].endswith(".exe")
    assert not AppUpdater("0.1.20", fetch=lambda url: rel).check()["available"]
    assert AppUpdater("0.0.0-dev", fetch=lambda url: rel).check() == {
        "current": "0.0.0-dev", "dev_build": True, "installing": False, "error": None, "available": False}

    def offline(url):
        raise OSError("no network")
    assert "check_error" in AppUpdater("0.1.1", fetch=offline).check()

    done = threading.Event()
    calls = []
    assert up.install(lambda: done.set(), download=lambda url, target: calls.append(("dl", url)),
                      launch=lambda cmd: calls.append(("run", cmd)))
    assert done.wait(5) and calls[0][0] == "dl" and "/SILENT" in calls[1][1]


def test_new_settings(tmp_path):
    store = ConfigStore(tmp_path / "settings.json")
    assert set(store.update({"riot_id": "Me#NA1", "voice": True, "overlay_opacity": 5})) == \
        {"riot_id", "voice", "overlay_opacity"}
    assert store.config.overlay_opacity == 1.0
    with pytest.raises(ValueError):
        store.update({"riot_id": "no tag"})
    assert ConfigStore(tmp_path / "settings.json").public()["riot_id"] == "Me#NA1"


# ---------------------------------------------------------------- server

class FakeOverlay:
    def __init__(self):
        self.visible = False

    def status(self):
        return {"supported": True, "visible": self.visible}

    def show(self):
        self.visible = True

    def hide(self):
        self.visible = False


def test_coach_and_overlay_endpoints(kb, tmp_path):  # noqa: F811
    coach, _ = make_coach(kb, tmp_path, [my_match("NA1_1", 1)])
    coach.sync_now()
    store = ConfigStore(tmp_path / "settings.json")
    overlay = FakeOverlay()
    server = serve(Iris(kb), port=0, open_browser=False, config=store, coach=coach, overlay=overlay,
                   app_updater=AppUpdater("0.0.0-dev"))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def get(path):
        return json.load(opener.open(base + path))

    def post(path, body):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        return json.load(opener.open(req))

    try:
        assert get("/api/games")["games"][0]["match_id"] == "NA1_1"
        assert get("/api/games/NA1_1")["placement"]
        with pytest.raises(urllib.error.HTTPError):
            get("/api/games/NA1_404")
        assert post("/api/overlay", {"show": True})["visible"] and get("/api/status")["overlay"]["visible"]
        stats = get("/api/stats")
        assert stats["units"] and stats["augments"] and stats["unit_items"]
        post("/api/mode", {"in_game": True})
        assert get("/api/stats")["augments"] == [] and get("/api/stats")["augments_hidden"]
        post("/api/mode", {"in_game": False})
        assert get("/api/games/NA1_1/writeup")["status"] == "off"
        aug = get("/api/augments?q=good")["augments"]
        assert aug[0]["name"] == "Good Augment" and "avg_placement" not in json.dumps(aug)
        assert get("/api/app-update")["dev_build"]
        assert b"IRIS overlay" in opener.open(base + "/overlay").read()
        assert post("/api/games/sync", {})["started"] in (True, False)
    finally:
        server.shutdown()


# ------------------------------------------------------------- set choice

def fake_raw():
    def set_(n, champ):
        return {"mutator": f"TFTSet{n}", "number": n, "name": f"Set{n}",
                "champions": [{"apiName": f"TFT{n}_{champ}", "name": champ, "cost": 3, "traits": ["A"], "stats": {}}],
                "traits": [{"apiName": f"TFT{n}_A", "name": "A", "effects": [{"minUnits": 2, "maxUnits": 3, "style": 1},
                                                                            {"minUnits": 4, "maxUnits": 9, "style": 3}]}],
                "items": [], "augments": []}
    return {"items": [], "setData": [set_(18, "Gromp"), set_(19, "Newbie"), {"mutator": "TFTSet19_PAIRS", "number": 19,
                                                                           "name": "x", "champions": [], "traits": []}]}


def test_game_set_choice(tmp_path, monkeypatch):
    from meta_engine import ddragon, pipeline, static_data
    monkeypatch.setattr(static_data, "download_raw", lambda channel="latest": fake_raw())

    def offline(*a, **k):
        raise OSError("offline")
    monkeypatch.setattr(ddragon, "download", offline)
    s = Settings(api_key=None)
    s.data_dir = tmp_path
    assert pipeline.refresh_static(s, log=lambda *_: None)["set"] == "TFTSet19"   # newest by default
    catalog = json.loads(s.sets_path.read_text())
    assert [c["mutator"] for c in catalog] == ["TFTSet19", "TFTSet18"] and catalog[1]["champions"] == ["Gromp"]
    s.game_set = "TFTSet18"
    assert pipeline.refresh_static(s, log=lambda *_: None)["set"] == "TFTSet18"
    s.game_set = "TFTSet20"  # not in the files yet: fall back to the newest
    assert pipeline.refresh_static(s, log=lambda *_: None)["set"] == "TFTSet19"

    store = ConfigStore(tmp_path / "settings.json")
    assert store.update({"game_set": "TFTSet18"}) == ["game_set"]
    assert store.meta_settings().game_set == "TFTSet18"
    with pytest.raises(ValueError):
        store.update({"game_set": "../etc"})


def test_writeups(kb, tmp_path):  # noqa: F811
    import time as _t
    coach, _ = make_coach(kb, tmp_path, [my_match("NA1_1", 1)])
    coach.sync_now()
    assert coach.writeup("NA1_1")["status"] == "off"
    seen = []

    def writer(review):
        seen.append(review)
        return "### Augments\n- + fine\n### Line\n### Economy\n**Next game:** level earlier."

    coach.writer = writer
    assert coach.writeup("NA1_1")["status"] == "none"
    coach.write_now("NA1_1")
    for _ in range(50):
        if coach.writeup("NA1_1")["status"] == "done":
            break
        _t.sleep(0.02)
    w = coach.writeup("NA1_1")
    assert w["status"] == "done" and "Next game" in w["text"] and seen[0]["sections"]

    def broken(review):
        raise RuntimeError("no credits")

    coach.writer = broken
    coach.history.db.execute("DELETE FROM writeups")
    coach.write_now("NA1_1")
    for _ in range(50):
        if coach.writeup("NA1_1")["status"] == "error":
            break
        _t.sleep(0.02)
    assert coach.writeup("NA1_1") == {"status": "error", "error": "no credits"}


def test_review_with_screen_readings(kb, tmp_path):  # noqa: F811
    m = my_match()
    me = next(p for p in m["info"]["participants"] if p["puuid"] == "me")
    picked = me["augments"]
    others = ([a for a in kb.static["augments"] if a not in picked] + ["X_Unknown1", "X_Unknown2"])[:2]
    rows = []
    for i, (rnd, g, lv) in enumerate([("2-1", 4, 4), ("2-3", 20, 5), ("3-2", 52, 6), ("3-5", 60, 7), ("4-2", 70, 8),
                                      ("4-2", 10, 8)]):
        rows.append({"t": i, "round": rnd, "gold": g, "level": lv, "health": 100 - i})
    vision = {"samples": rows, "augment_offers": [{"round": "2-1", "t": 0, "slots": [[picked[0]], [others[0]], [others[1]]]}]}
    hist = GameHistory(tmp_path / "v.sqlite")
    hist.add(m, "me")
    start = m["info"]["game_datetime"] / 1000
    hist.save_recording(start, start + 1800, "Me#NA1", [], vision)
    assert hist.vision_for(m) == vision and hist.recording_for(m) == []
    r = review_game(m, "me", kb.static, kb.meta, vision=vision)
    eco = next(s for s in r["sections"] if s["key"] == "economy")
    assert eco["econ"]["level_at"]["8"] == "4-2" and r["watched"]
    assert not any(p["code"] == "no_timeline" for p in eco["points"])
    aug = next(s for s in r["sections"] if s["key"] == "augments")
    assert aug["choices"][0]["picked"] == picked[0] and len(aug["choices"][0]["options"]) == 3


def test_watcher_last_resort_is_the_game_process(tmp_path):
    from iris.live import install_dir_from_settings, lockfile_candidates
    live, events, running = FakeLive(), [], [True]
    w = GameWatcher(lambda s: events.append("start"), lambda s: events.append("end"),
                    client=live, lcu=FakeLcu(), clock=lambda: 0.0, process_fn=lambda: running[0])
    w.poll()
    assert events == ["start"] and w.status()["diagnostics"]["game_process"] == "running"
    running[0] = False
    w.poll(); w.poll()
    assert events == ["start", "end"]
    text = 'product_install_full_path: "E:/Games/Riot Games/League of Legends"\nother: 1\n'
    assert str(install_dir_from_settings(text)).endswith("League of Legends")
    f = tmp_path / "s.yaml"
    f.write_text(text)
    assert lockfile_candidates(f)[0].name == "lockfile" and "E:" in str(lockfile_candidates(f)[0])
