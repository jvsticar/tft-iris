import random

from meta_engine import ddragon, pipeline, static_data
from meta_engine.analysis import infer
from meta_engine.config import Settings
from meta_engine.storage import Board

from .test_coach import fake_raw


def fake_dd():
    champs = {"DA_Jinx20": ("Jinx", 4), "DA_20_Vi": ("Vi", 1), "DA_Ekko20": ("Ekko", 2), "DA_Lux20": ("Lux", 3),
              "DA_Garen20": ("Garen", 1), "DA_Ahri20": ("Ahri", 5), "DA_Summon20": ("Pet", 8)}
    return {
        "version": "99.1.1",
        "tft-champion": {k: {"id": k, "name": n, "cost": c, "image": {"full": k + "_Splash.png", "icon": k + ".png"}}
                         for k, (n, c) in champs.items()},
        "tft-trait": {"DA_Rebel20": {"name": "Rebel", "image": {"full": "r.png"}},
                      "DA_Mage20": {"name": "Mage", "image": {"full": "m.png"}},
                      "DA_Bruiser20": {"name": "Bruiser", "image": {"full": "b.png"}},
                      "DA_Old18": {"name": "Old", "image": {"full": "o.png"}}},
        "tft-item": {"DA_Component_RecurveBow": {"name": "Recurve Bow", "image": {"full": "x.png"}},
                     "DA_Component_NeedlesslyLargeRod": {"name": "Needlessly Large Rod", "image": {"full": "x.png"}},
                     "DA_GuinsoosRageblade": {"name": "Guinsoo's Rageblade", "image": {"full": "g.png"}},
                     "DA_Rebel20_Emblem": {"name": "Rebel Emblem", "image": {"full": "e.png"}}},
        "tft-augments": {"DA_20_Aug": {"name": "Aug", "description": "Does things", "image": {"full": "a.png"}}},
    }


RECIPES = {
    "TFT_Item_RecurveBow": {"name": "Recurve Bow", "kind": "component", "composition": []},
    "TFT_Item_NeedlesslyLargeRod": {"name": "Needlessly Large Rod", "kind": "component", "composition": []},
    "TFT_Item_GuinsoosRageblade": {"name": "Guinsoo's Rageblade", "kind": "completed",
                                   "composition": ["TFT_Item_RecurveBow", "TFT_Item_NeedlesslyLargeRod"]},
}


def test_build_static_from_data_dragon():
    dd = fake_dd()
    assert ddragon.newest_set(dd) == 20
    st = ddragon.build_static(dd, RECIPES)
    assert st["set"] == "TFTSet20" and st["source"] == "ddragon" and not st["traits_inferred"]
    assert set(st["champions"]) == {"DA_Jinx20", "DA_20_Vi", "DA_Ekko20", "DA_Lux20", "DA_Garen20", "DA_Ahri20"}
    assert "DA_Old18" not in st["traits"]
    assert st["champions"]["DA_Jinx20"]["icon"].endswith("/99.1.1/img/tft-champion/DA_Jinx20.png")
    gr = st["items"]["DA_GuinsoosRageblade"]
    assert gr["kind"] == "completed" and gr["composition"] == ["DA_Component_RecurveBow", "DA_Component_NeedlesslyLargeRod"]
    assert st["items"]["DA_Rebel20_Emblem"]["kind"] == "emblem"
    assert st["augments"]["DA_20_Aug"]["desc"] == "Does things"
    # Inferred traits survive a refresh of the same set.
    st["champions"]["DA_Jinx20"]["traits"] = ["Rebel"]
    st["traits"]["DA_Rebel20"]["breakpoints"] = [{"min": 2, "max": 25000, "style": 1}]
    st["traits_inferred"] = True
    again = ddragon.build_static(dd, RECIPES, previous=st)
    assert again["champions"]["DA_Jinx20"]["traits"] == ["Rebel"] and again["traits_inferred"]
    assert again["traits"]["DA_Rebel20"]["breakpoints"]


TRUTH = {"DA_Jinx20": ["DA_Rebel20"], "DA_20_Vi": ["DA_Rebel20", "DA_Bruiser20"], "DA_Ekko20": ["DA_Rebel20", "DA_Mage20"],
         "DA_Lux20": ["DA_Mage20"], "DA_Garen20": ["DA_Bruiser20"], "DA_Ahri20": ["DA_Mage20"]}
BPS = {"DA_Rebel20": [2, 3], "DA_Mage20": [2, 3], "DA_Bruiser20": [2]}


def synth_boards(n=400, seed=1):
    rng = random.Random(seed)
    boards = []
    for i in range(n):
        units = rng.sample(sorted(TRUTH), rng.randint(3, 5))
        counts = {}
        for u in units:
            for t in TRUTH[u]:
                counts[t] = counts.get(t, 0) + 1
        traits = []
        for t, c in counts.items():
            tier = sum(c >= b for b in BPS[t])
            traits.append({"id": t, "units": c, "style": tier, "tier": tier, "tiers": len(BPS[t])})
        boards.append(Board(f"m{i}", f"p{i}", 1, 8, 30, 0, [], [t for t in traits if t["tier"]],
                            [{"id": u, "star": 2, "items": []} for u in units], traits))
    return boards


def test_infer_recovers_traits_and_breakpoints():
    st = ddragon.build_static(fake_dd(), RECIPES)
    res = infer.infer(synth_boards(), st)
    assert res["champion_traits"] == {u: sorted(ts) for u, ts in TRUTH.items()}
    assert [b["min"] for b in res["breakpoints"]["DA_Rebel20"]] == [2, 3]
    assert [b["min"] for b in res["breakpoints"]["DA_Bruiser20"]] == [2]
    infer.apply(st, res)
    assert sorted(st["champions"]["DA_20_Vi"]["traits"]) == ["Bruiser", "Rebel"] and st["traits_inferred"]


def test_infer_drops_always_paired_false_trait():
    # Vi is always played with Lux: Mage is on every Vi board, but Vi isn't a Mage.
    st = ddragon.build_static(fake_dd(), RECIPES)
    boards = [b for b in synth_boards(800, 2)
              if ("DA_20_Vi" in {u["id"] for u in b.units}) <= ("DA_Lux20" in {u["id"] for u in b.units})]
    res = infer.infer(boards, st)
    assert "DA_Mage20" not in res["champion_traits"]["DA_20_Vi"]


def test_refresh_static_prefers_newer_data_dragon_set(tmp_path, monkeypatch):
    monkeypatch.setattr(static_data, "download_raw", lambda channel="latest": fake_raw())
    s = Settings(api_key=None)
    s.data_dir = tmp_path
    st = pipeline.refresh_static(s, log=lambda *_: None, dd_download=fake_dd)
    assert st["set"] == "TFTSet20" and st["source"] == "ddragon"
    s.game_set = "TFTSet19"   # Community Dragon set still selectable
    assert pipeline.refresh_static(s, log=lambda *_: None, dd_download=fake_dd)["set"] == "TFTSet19"


def test_unreadable_patch_does_not_break_the_build(tmp_path):
    from meta_engine.export import choose_patches
    from meta_engine.storage import Store, parse_patch
    assert parse_patch("Linux Version 16.24.733.4524 (Dec 01 2026)") == "16.24"
    assert parse_patch("Releases/19.1-something") == "19.1"
    assert parse_patch(None) == "unknown"
    db = tmp_path / "m.sqlite"
    store = Store(db)  # games saved by an older IRIS with no patch
    store.db.execute("INSERT INTO matches VALUES ('A', 1, NULL, 19, 'TFTSet19', 1100)")
    store.db.execute("INSERT INTO matches VALUES ('B', 2, '19.1', 19, 'TFTSet19', 1100)")
    store.db.commit(); store.close()
    store = Store(db)
    assert [p for p, _ in store.patch_counts("TFTSet19")] == ["unknown", "19.1"]
    assert choose_patches(store, "TFTSet19", None) == ["19.1", "unknown"]
