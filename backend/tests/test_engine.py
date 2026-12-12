import json
import random

import pytest

from meta_engine import export, static_data
from meta_engine.analysis.items import item_options, unit_item_tables
from meta_engine.config import Settings
from meta_engine.crawler import crawl_matches, refresh_players
from meta_engine.riot_client import RateLimiter, RiotAuthError, RiotClient
from meta_engine.storage import Store, parse_patch

from . import fixtures


@pytest.fixture
def static():
    return fixtures.static()


@pytest.fixture
def store():
    rng = random.Random(7)
    s = Store(":memory:")
    for i in range(400):
        s.add_match(fixtures.make_match(f"NA1_{i}", rng))
    s.commit()
    return s


def settings(**kw):
    s = Settings(api_key="test", platform="na1")
    s.min_comp_games = kw.get("min_games", 30)
    return s


def test_parse_patch():
    assert parse_patch("Linux Version 16.24.733.4524 (Dec 03 2025/10:01:37) [PUBLIC]") == "16.24"
    assert parse_patch(None) == "unknown"


def test_comps_are_found_and_ranked(store, static):
    meta = export.build_meta(store, static, settings(), log=lambda *_: None)
    names = [c["name"] for c in meta["comps"]]
    assert len(meta["comps"]) == 3, names
    best = meta["comps"][0]
    assert "Jinx" in best["name"] and best["tier"] in ("S", "A")
    assert meta["comps"][-1]["name"].endswith("Garen")
    # Named after the carry's own trait, not the frontline's
    assert "Mage Ahri" in names and "Rebel Jinx" in names
    # Ordered best to worst by score
    scores = [c["score"] for c in meta["comps"]]
    assert scores == sorted(scores)
    # Jinx is the carry, Vi/Ekko core; the summon is never counted as a unit
    assert [c["unit"] for c in best["carries"]] == ["TFT99_Jinx"]
    assert [h["unit"] for h in best["item_holders"]] == ["TFT99_Vi"]
    core = {u["unit"] for u in best["core_units"]}
    assert {"TFT99_Jinx", "TFT99_Vi", "TFT99_Ekko"} <= core
    assert "TFT99_Summon_Turret" not in best["final_board"]
    assert {u["unit"] for u in best["flex_units"]} >= {"TFT99_Sion", "TFT99_Braum"}
    # Augment stats stay in the out-of-game field only
    assert "avg_placement" not in json.dumps(best["common_augments"])


def test_item_explorer_components_and_completed(store, static):
    jinx = static_data.find_champion(static, "jinx")
    guinsoo = static_data.find_item(static, "guinsoo")
    glove = static_data.find_item(static, "glove")
    assert (jinx, guinsoo, glove) == ("TFT99_Jinx", "TFT_Item_GuinsoosRageblade", "TFT_Item_SparringGloves")

    res = item_options(store.boards(), static, jinx, [guinsoo, glove], min_games=5)
    assert res["matching_games"] > 0
    # Glove is used up by Infinity Edge or Last Whisper; the remaining item is the suggestion.
    best = res["best_items"][0]
    assert best["item"] == "TFT_Item_LastWhisper", res["best_items"]
    # Guinsoo's itself is held, so it is not suggested again
    assert guinsoo not in {i["item"] for i in res["best_items"]}
    # What the glove should become: Last Whisper beats Infinity Edge
    glove_paths = res["component_completions"][glove]
    assert glove_paths[0]["item"] == "TFT_Item_LastWhisper"
    assert "TFT_Item_GiantSlayer" not in {i["item"] for i in glove_paths}  # not built from a glove


def test_unit_item_tables_match_item_options(store, static):
    boards = list(store.boards())
    tables = unit_item_tables(boards, static, 30.0)
    direct = item_options(boards, static, "TFT99_Jinx", [], 30.0, 10, 15)
    assert tables["TFT99_Jinx"]["unit_games"] == direct["unit_games"]
    assert {i["item"] for i in tables["TFT99_Jinx"]["best_items"]} == {i["item"] for i in direct["best_items"]}


def test_patch_selection_prefers_newest(static):
    rng = random.Random(1)
    s = Store(":memory:")
    for i in range(50):
        s.add_match(fixtures.make_match(f"A{i}", rng, patch="99.1"))
    for i in range(400):
        s.add_match(fixtures.make_match(f"B{i}", rng, patch="99.2"))
    assert export.choose_patches(s, "TFTSet99", None) == ["99.2"]
    s2 = Store(":memory:")
    for i in range(400):
        s2.add_match(fixtures.make_match(f"A{i}", rng, patch="99.1"))
    for i in range(20):
        s2.add_match(fixtures.make_match(f"B{i}", rng, patch="99.2"))
    # Too few games on the new patch: previous one is mixed in
    assert export.choose_patches(s2, "TFTSet99", None) == ["99.2", "99.1"]


def test_rate_limiter_waits():
    t = [0.0]
    slept = []

    def sleep(d):
        slept.append(d)
        t[0] += d

    lim = RateLimiter([(2, 1.0), (3, 10.0)], clock=lambda: t[0], sleep=sleep)
    for _ in range(4):
        lim.acquire()
    # 3rd call waits for the 1 s window, 4th for the 10 s window
    assert len(slept) == 2 and t[0] >= 10.0


class FakeRiot:
    def __init__(self, matches):
        self.matches = matches
        self.calls = []

    def __call__(self, url, headers):
        self.calls.append(url)
        assert headers["X-Riot-Token"] == "test"
        if "/league/v1/challenger" in url:
            return 200, {}, json.dumps({"entries": [{"puuid": "P1", "leaguePoints": 900},
                                                    {"summonerId": "S2", "leaguePoints": 800}]}).encode()
        if "/league/v1/" in url:
            return 200, {}, json.dumps({"entries": []}).encode()
        if "/summoner/v1/summoners/S2" in url:
            return 200, {}, json.dumps({"puuid": "P2"}).encode()
        if "/by-puuid/" in url:
            return 200, {}, json.dumps(list(self.matches)).encode()
        mid = url.rsplit("/", 1)[-1]
        if mid == "RATE":
            self.matches.pop("RATE")
            return 429, {"Retry-After": "1"}, b""
        return (200, {}, json.dumps(self.matches[mid]).encode()) if mid in self.matches else (404, {}, b"")


def test_crawler_end_to_end():
    rng = random.Random(3)
    matches = {"NA1_1": fixtures.make_match("NA1_1", rng),
               "NA1_2": fixtures.make_match("NA1_2", rng, queue=1090),  # normal game: skipped
               "NA1_3": fixtures.make_match("NA1_3", rng)}
    fake = FakeRiot(matches)
    s = settings()
    client = RiotClient(s, transport=fake, sleep=lambda d: None)
    store = Store(":memory:")
    assert refresh_players(client, store, s, log=lambda *_: None) == 2
    stats = crawl_matches(client, store, s, log=lambda *_: None)
    assert stats["new_matches"] == 2 and stats["skipped"] == 1
    # Second player sees the same match ids but doesn't refetch them
    match_fetches = [u for u in fake.calls if "/matches/NA1_" in u]
    assert len(match_fetches) == 3
    assert store.counts()["boards"] == 16
    # Regional routing for matches, platform routing for league
    assert any(u.startswith("https://americas.api.riotgames.com/tft/match") for u in fake.calls)
    assert any(u.startswith("https://na1.api.riotgames.com/tft/league") for u in fake.calls)


def test_auth_error_is_clear():
    client = RiotClient(settings(), transport=lambda u, h: (403, {}, b""), sleep=lambda d: None)
    with pytest.raises(RiotAuthError, match="expire"):
        client.league_entries("challenger")


def test_retry_after_429():
    responses = [(429, {"Retry-After": "2"}, b""), (200, {}, b'{"entries": []}')]
    slept = []
    client = RiotClient(settings(), transport=lambda u, h: responses.pop(0), sleep=slept.append)
    assert client.league_entries("master") == []
    assert 2.0 in slept


def test_comp_threshold_scales_with_data():
    from meta_engine.config import Settings
    from meta_engine.export import comp_min_games
    s = Settings()
    assert comp_min_games(191 * 8, s) == 10
    assert comp_min_games(400, s) == 8
    assert comp_min_games(50_000, s) == 30


def test_plat_plus_players_and_rank_order():
    from meta_engine.config import Settings
    from meta_engine.crawler import refresh_players, tiers_below_master

    assert tiers_below_master("master") == ()
    assert tiers_below_master("emerald") == ("diamond", "emerald")
    assert tiers_below_master("platinum") == ("diamond", "emerald", "platinum")

    class Client:
        def __init__(self):
            self.pages = []

        def league_entries(self, tier):
            return [{"puuid": f"{tier}-1", "leaguePoints": 10}] if tier == "master" else []

        def league_entries_page(self, tier, division, page):
            self.pages.append((tier, division, page))
            return [{"puuid": f"{tier}{division}{page}", "leaguePoints": 90}] if page == 1 else []

    s = Settings(); s.min_rank = "platinum"
    client, store = Client(), Store(":memory:")
    assert refresh_players(client, store, s, log=lambda m: None) == 13  # 1 master + 3 tiers x 4 divisions
    assert ("PLATINUM", "IV", 1) in client.pages
    order = store.players_to_crawl(6)
    assert order[0] == "master-1" and order[1] == "DIAMONDI1" and order[-1] == "PLATINUMIV1"
