import json
import threading
import urllib.error
import urllib.request

import pytest

from iris import planner
from iris.assistant import Iris
from iris.custom_comps import CompError, CustomComps, clean_comp
from iris.knowledge import ToolError, run_tool
from iris.library import CompLibrary
from iris.server import serve

from . import fixtures
from .test_iris import kb  # noqa: F401  (fixture)

STATIC = fixtures.static()


# ---------------------------------------------------------------- planner

def test_active_traits_counts_each_champion_once_and_emblems():
    t = {x["name"]: x for x in planner.active_traits(["TFT99_Jinx", "TFT99_Jinx", "TFT99_Vi", "TFT99_Ekko"], STATIC)}
    assert t["Rebel"]["count"] == 3 and t["Rebel"]["active"] == 2 and t["Rebel"]["next"] == 4
    assert t["Gunner"]["style"] == "inactive" and t["Gunner"]["active"] is None
    t = {x["name"]: x for x in planner.active_traits(["TFT99_Jinx", "TFT99_Vi", "TFT99_Ekko"], STATIC, ["Rebel"])}
    assert t["Rebel"]["count"] == 4 and t["Rebel"]["style"] == "silver"


def test_first_buyable_level():
    assert planner.first_buyable_level(1) == 1
    assert planner.first_buyable_level(3) == 4
    assert planner.first_buyable_level(4) == 7
    assert planner.first_buyable_level(5) == 9


def test_level_plan_follows_priority_and_shop_odds():
    units = ["TFT99_Kayle", "TFT99_Ahri", "TFT99_Jinx", "TFT99_Vi", "TFT99_Ekko", "TFT99_Garen", "TFT99_Lux",
             "TFT99_Caitlyn"]
    plan = planner.level_plan(units, STATIC, priority=["TFT99_Ahri"], style="fast-8")
    by = {lv["level"]: lv for lv in plan}
    assert "TFT99_Ahri" not in by[6]["units"] and by[7]["units"][0] == "TFT99_Ahri"
    assert "TFT99_Kayle" not in by[8]["units"] and "TFT99_Kayle" in by[9]["units"]
    assert all(len(lv["units"]) <= lv["level"] for lv in plan)
    assert by[8]["hint"] and by[7]["new"] == ["TFT99_Ahri"]
    # A cheap unit pushed off the board by a stronger one is reported as out.
    two_fours = ["TFT99_Ahri", "TFT99_Braum", "TFT99_Garen", "TFT99_Vi", "TFT99_Caitlyn", "TFT99_Jinx",
                 "TFT99_Lux", "TFT99_Tristana"]
    swap = planner.level_plan(two_fours, STATIC, levels=(6, 7))
    assert swap[1]["new"] == ["TFT99_Ahri", "TFT99_Braum"] and swap[1]["out"] == ["TFT99_Tristana"]


# ----------------------------------------------------------- custom comps

def good_comp(**kw):
    return {"name": "Rebels", "style": "fast-8", "units": [
        {"unit": "TFT99_Jinx", "items": ["TFT_Item_GuinsoosRageblade"], "star": 2, "pos": [3, 3], "carry": True},
        {"unit": "TFT99_Vi", "items": ["TFT99_Item_RebelEmblemItem"], "pos": [0, 3]},
    ], **kw}


def test_clean_comp_validates():
    c = clean_comp(good_comp(extra="ignored"), STATIC)
    assert c["units"][1]["star"] == 2 and "extra" not in c
    for bad in (good_comp(name=""), good_comp(units=[]),
                good_comp(units=[{"unit": "TFT99_Nobody"}]),
                good_comp(units=[{"unit": "TFT99_Jinx", "items": ["a", "b", "c", "d"]}]),
                good_comp(units=[{"unit": "TFT99_Jinx", "pos": [4, 0]}]),
                good_comp(units=[{"unit": "TFT99_Jinx", "pos": [0, 0]}, {"unit": "TFT99_Vi", "pos": [0, 0]}]),
                good_comp(units=[{"unit": "TFT99_Jinx", "items": ["TFT_Item_Nope"]}])):
        with pytest.raises(CompError):
            clean_comp(bad, STATIC)


def test_custom_comps_save_update_delete(tmp_path):
    store = CustomComps(tmp_path / "comps.json")
    saved = store.save(good_comp(), STATIC)
    assert saved["id"].startswith("my-") and store.get(saved["id"])["name"] == "Rebels"
    store.save({**good_comp(name="Rebels v2"), "id": saved["id"]}, STATIC)
    assert [c["name"] for c in store.all()] == ["Rebels v2"]
    assert store.delete(saved["id"]) and not store.delete(saved["id"]) and store.all() == []


# ---------------------------------------------------------------- library

def test_library_lists_and_details(kb, tmp_path):  # noqa: F811
    lib = CompLibrary(kb, CustomComps(tmp_path / "comps.json"))
    gd = lib.game_data()
    assert {i["kind"] for i in gd["items"]} >= {"component", "completed", "emblem"}
    lst = lib.list()
    assert lst["meta"][0]["name"] == "Rebel Jinx" and lst["custom"] == []
    d = lib.detail(lst["meta"][0]["id"])
    assert d["plan"]["levels"] and d["augment_stats"] and d["board"]
    assert any(u["carry"] for u in d["board"])
    kb.in_game = True
    assert "augment_stats" not in lib.detail(lst["meta"][0]["id"])

    saved = lib.save(good_comp(base=lst["meta"][0]["id"]))
    assert saved["base_name"] == "Rebel Jinx"
    rebel = next(t for t in saved["traits"] if t["name"] == "Rebel")
    assert rebel["count"] == 3  # Jinx + Vi + Rebel Emblem
    mine = lib.detail(saved["id"])
    assert mine["board"][0]["pos"] == [3, 3] and mine["plan"]["levels"][0]["units"][0] == "TFT99_Jinx"
    with pytest.raises(ToolError):
        lib.detail("my-missing")

    # IRIS can read the saved comps.
    out = run_tool(kb, "my_comps", {})
    assert out["comps"][0]["units"][1]["items"] == ["Rebel Emblem"]
    assert run_tool(kb, "my_comps", {"comp": "rebels"})["name"] == "Rebels"
    with pytest.raises(ToolError):
        run_tool(kb, "my_comps", {"comp": "nothing like it"})


# ----------------------------------------------------------------- server

def test_comp_endpoints(kb, tmp_path):  # noqa: F811
    lib = CompLibrary(kb, CustomComps(tmp_path / "comps.json"))
    server = serve(Iris(kb), port=0, open_browser=False, library=lib)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    urllib.request.install_opener(urllib.request.build_opener(urllib.request.ProxyHandler({})))

    def get(path):
        return json.load(urllib.request.urlopen(base + path))

    def post(path, body):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        return json.load(urllib.request.urlopen(req))

    try:
        assert get("/api/gamedata")["set"] == "TFTSet99"
        comps = get("/api/comps")
        assert get("/api/comps/" + comps["meta"][0]["id"])["plan"]["levels"]
        plan = post("/api/plan", {"units": good_comp()["units"], "style": "fast-8"})
        assert any(t["name"] == "Rebel" and t["count"] == 3 for t in plan["traits"])
        saved = post("/api/comps/save", good_comp())
        assert get("/api/comps")["custom"][0]["id"] == saved["id"]
        with pytest.raises(urllib.error.HTTPError) as e:
            post("/api/comps/save", good_comp(name=""))
        assert e.value.code == 400
        assert post("/api/comps/delete", {"id": saved["id"]})["deleted"]
        with pytest.raises(urllib.error.HTTPError) as e:
            get("/api/comps/" + saved["id"])
        assert e.value.code == 404
        assert b"showView" in urllib.request.urlopen(base + "/comps.js").read()
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(base + "/server.py")
    finally:
        server.shutdown()
