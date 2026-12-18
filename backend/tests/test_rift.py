import json
import urllib.request

from iris.live import lol_snapshot
from iris.rift.analysis import review_rift_game, rift_trends
from iris.rift.coach import RiftCoach
from iris.rift.history import RiftHistory, RiftSync
from iris.rift.mapzones import describe, zone
from iris.rift.static import RiftStatic, compact, patch_of, pick_version
from meta_engine.config import Settings

from .rift_fixture import STATIC, make_game
from .test_iris import kb  # noqa: F401  (fixture)


def codes(review, kind=None):
    return {p["code"] for p in review["findings"] if kind is None or p["kind"] == kind}


def test_map_zones():
    assert zone(500, 500) == "base_blue" and zone(14300, 14300) == "base_red"
    assert zone(1000, 8000) == "top" and zone(8000, 1000) == "bot" and zone(7400, 7400) == "mid"
    assert zone(9866, 4414) == "river" and zone(3800, 7000) == "jungle_blue" and zone(11000, 8000) == "jungle_red"
    assert describe("jungle_red", 100) == "the enemy jungle" and describe("jungle_red", 200) == "your jungle"


def test_review_finds_the_costly_deaths():
    match, timeline = make_game()
    r = review_rift_game(match, timeline, "me-puuid", STATIC)
    assert r["win"] and r["champion_name"] == "Ahri" and r["role"] == "Mid" and r["duration"] == "32:00"
    deaths = r["sections"][0]["deaths"]
    first, second = deaths
    assert first["time"] == "12:30" and first["where"] == "the enemy jungle" and first["enemies"] == 3
    assert {"enemy_jungle", "holding_gold", "objective_lost", "shutdown", "outnumbered"} <= set(first["tags"])
    assert [o["name"] for o in first["lost"]] == ["Infernal Drake"]
    assert [o["name"] for o in second["lost"]] == ["Baron", "Tower (Bot)"] and "late" in second["tags"]
    # dead time estimates are scaled to Riot's total time spent dead (70 s)
    assert abs(sum(d["dead_for"] for d in deaths) - 70) <= 2
    assert r["costliest"][0].startswith("Death at 27:00") and "Baron" in r["costliest"][0]
    assert {"death_before_objective", "gave_shutdown", "no_control_wards", "sat_on_gold"} <= codes(r, "bad")
    assert {"cs10", "first_item", "damage_share"} <= codes(r, "good")
    laning = r["sections"][1]
    assert laning["at"]["10"]["cs"] == 80 and laning["at"]["10"]["opp"]["cs"] == 70
    assert laning["opponent"]["champion"] == "Zed" and laning["diff"][9]["cs"] == 10
    objectives = {o["name"]: o for o in r["sections"][2]["objectives"]}
    assert objectives["Baron"]["you"] == "dead" and objectives["Infernal Drake"]["you"] == "dead"
    eco = r["sections"][4]
    assert [i["name"] for i in eco["completed_items"]] == ["Sorcerer's Shoes", "Luden's Companion", "Rabadon's Deathcap"]
    assert eco["idle_gold"] == [{"from": "18:00", "to": "21:00", "seconds": 180}]
    assert len(r["teams"]) == 10 and r["teams"][0]["team"] == 100 and sum(p["you"] for p in r["teams"]) == 1


def test_recording_sharpens_gold_and_death_timers():
    match, timeline = make_game()
    snaps = [{"game_time": t, "gold": 400, "dead": False} for t in range(0, 32 * 60, 5)]
    for s in snaps:
        if 745 <= s["game_time"] < 772:
            s["gold"] = 2100       # held into the 12:30 death, spent after respawning
        if 750 <= s["game_time"] < 772:
            s["dead"] = True
    r = review_rift_game(match, timeline, "me-puuid", STATIC, {"snapshots": snaps})
    d = r["sections"][0]["deaths"][0]
    assert d["gold_held"] == 2100 and d["gold_source"] == "recorded"
    assert r["recorded"] and r["sections"][4]["idle_gold"] == []   # recorded gold never sat at 1500+ for long
    assert r["sections"][0]["deaths"][0]["dead_for"] == 25         # the recorded death timer (5 s samples)


def test_review_without_timeline_still_works():
    match, _ = make_game()
    r = review_rift_game(match, None, "me-puuid", STATIC)
    assert r["sections"][1]["points"][0]["code"] == "no_timeline" and r["sections"][0]["deaths"] == []


def test_trends():
    reviews = []
    for i in range(3):
        m, t = make_game(f"NA1_{i}")
        reviews.append(review_rift_game(m, t, "me-puuid", STATIC))
    tr = rift_trends(reviews)
    assert tr["games"] == 3 and tr["win_rate"] == 1.0 and tr["deaths_per_game"] == 2.0
    assert any(i["issue"] == "no_control_wards" and i["games"] == 3 for i in tr["recurring_issues"])
    assert tr["death_patterns"][0]["tag"] == "objective_lost" and tr["champions"][0]["games"] == 3
    assert rift_trends([]) == {"games": 0}


def test_static_data(tmp_path):
    assert patch_of("16.24.712.1") == "16.24" and patch_of("junk") is None
    assert pick_version("16.23.5.1", ["16.24.1", "16.23.1"]) == "16.23.1" and pick_version(None, ["16.24.1"]) == "16.24.1"
    items = {"3089": {"name": "Rabadon's Deathcap", "gold": {"total": 3600}, "from": ["1058"], "tags": []},
             "1058": {"name": "Large Rod", "gold": {"total": 1200}, "into": ["3089"], "tags": []},
             "3020": {"name": "Sorcerer's Shoes", "gold": {"total": 1100}, "from": ["1001"], "tags": ["Boots"]}}
    c = compact(items, {"Ahri": {"id": "Ahri", "name": "Ahri"}}, "16.24.1")
    assert c["items"]["3089"]["completed"] and not c["items"]["1058"]["completed"] and c["items"]["3020"]["boots"]
    calls = []

    def fetch(url):
        calls.append(url)
        if url.endswith("versions.json"):
            return ["16.24.1"]
        if url.endswith("item.json"):
            return {"data": items}
        return {"data": {"Ahri": {"id": "Ahri", "name": "Ahri"}}}

    st = RiftStatic(tmp_path, fetch)
    assert st.for_game("16.24.9.9")["items"]["3089"]["name"] == "Rabadon's Deathcap"
    assert RiftStatic(tmp_path, lambda u: 1 / 0).for_game("16.24.1.1")["version"] == "16.24.1"   # from the cache
    offline = RiftStatic(tmp_path / "x", lambda u: (_ for _ in ()).throw(OSError("offline")))
    assert offline.for_game("16.24.1.1")["items"] == {}


class FakeClient:
    def __init__(self, games):
        self.games = games

    def lol_match_ids(self, puuid, count=15):
        return list(self.games)

    def lol_match(self, mid):
        return self.games[mid][0]

    def lol_timeline(self, mid):
        return self.games[mid][1]


def test_sync_history_and_recordings(tmp_path):
    sr = make_game("NA1_1")
    aram = make_game("NA1_2")
    aram[0]["info"]["mapId"] = 12
    client = FakeClient({"NA1_1": sr, "NA1_2": aram})
    hist = RiftHistory(tmp_path / "lol.sqlite")
    sync = RiftSync(hist, lambda: Settings(api_key="RGAPI-x", data_dir=tmp_path), lambda c: "me-puuid",
                    client_factory=lambda s: client)
    assert sync.sync()["new"] == 1
    assert sync.sync()["new"] == 0          # the ARAM game is remembered, not fetched again
    assert [g["match_id"] for g in hist.list("me-puuid")] == ["NA1_1"]
    start = sr[0]["info"]["gameStartTimestamp"] / 1000
    hist.save_recording(start + 20, start + 32 * 60 + 30, "Me#NA1", {"snapshots": [{"game_time": 1, "gold": 500}]})
    assert hist.recording_for(sr[0])["snapshots"][0]["gold"] == 500
    coach = RiftCoach(hist, sync, RiftStatic(tmp_path, lambda u: {"data": {}} if "cdn" in u else []), lambda: "me-puuid")
    data = coach.games()
    assert data["games"][0]["champion_name"] == "Ahri" and data["trends"]["games"] == 1
    assert coach.review("NA1_1")["recorded"] is True
    assert coach.tool_review()["match_id"] == "NA1_1" and "diff" not in coach.tool_review()["sections"][1]
    assert coach.writeup("NA1_1") == {"status": "off"}


def test_after_game_fetches_and_writes(tmp_path):
    sr = make_game("NA1_7")
    client = FakeClient({})
    hist = RiftHistory(tmp_path / "lol.sqlite")
    sync = RiftSync(hist, lambda: Settings(api_key="RGAPI-x", data_dir=tmp_path), lambda c: "me-puuid",
                    client_factory=lambda s: client)
    slept = []

    def sleep(s):
        slept.append(s)
        if len(slept) == 2:
            client.games["NA1_7"] = sr     # Riot publishes the game on the second try

    coach = RiftCoach(hist, sync, RiftStatic(tmp_path, lambda u: []), lambda: "me-puuid", sleep=sleep)
    coach.writer = lambda review: "### Deaths\n- - died"
    coach.after_game({"game": "lol", "started_at": 1, "ended_at": 2, "riot_id": "Me#NA1",
                      "snapshots": [{"game_time": 5, "gold": 500}], "events": [{"EventName": "GameStart"}]})
    import time
    for _ in range(100):
        if coach.history.writeup("NA1_7"):
            break
        time.sleep(0.02)
    assert coach.new_review == "NA1_7" and coach.history.writeup("NA1_7").startswith("### Deaths")


def test_lol_snapshot():
    data = {"activePlayer": {"riotId": "Me#NA1", "currentGold": 1234.5, "level": 9},
            "allPlayers": [{"riotId": "Other#1", "isDead": False},
                           {"riotId": "Me#NA1", "isDead": True, "respawnTimer": 12.25,
                            "scores": {"kills": 3, "deaths": 2, "assists": 4, "creepScore": 110, "wardScore": 9.5},
                            "items": [{"itemID": 3020}, {"itemID": 1058}]}],
            "gameData": {"gameTime": 845.123}}
    s = lol_snapshot(data)
    assert s == {"game_time": 845.1, "gold": 1234.5, "level": 9, "dead": True, "respawn": 12.2, "kills": 3,
                 "deaths": 2, "assists": 4, "cs": 110, "ward_score": 9.5, "items": [3020, 1058]}


def test_rift_endpoints(kb, tmp_path):  # noqa: F811
    from iris.assistant import Iris
    from iris.server import serve
    hist = RiftHistory(tmp_path / "lol.sqlite")
    m, t = make_game("NA1_5")
    hist.add(m, t, "me-puuid")
    sync = RiftSync(hist, lambda: Settings(api_key="", data_dir=tmp_path), lambda c: "me-puuid")
    coach = RiftCoach(hist, sync, RiftStatic(tmp_path, lambda u: []), lambda: "me-puuid")
    srv = serve(Iris(kb), port=0, open_browser=False, rift=coach)
    import threading
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        games = json.loads(opener.open(base + "/api/rift/games").read())
        assert games["games"][0]["match_id"] == "NA1_5"
        r = json.loads(opener.open(base + "/api/rift/games/NA1_5").read())
        assert r["champion"] == "Ahri" and r["writeup"]["status"] == "off" and len(r["sections"]) == 5
        st = json.loads(opener.open(base + "/api/status").read())
        assert st["new_rift_review"] is None
    finally:
        srv.shutdown()
