import json
from types import SimpleNamespace
import threading
import urllib.request

import pytest

from iris.app import auto_update, build
from iris.appconfig import ConfigStore
from iris.assistant import NO_KEY_MESSAGE, Iris
from iris.server import serve
from iris.updater import Updater
from meta_engine.config import Settings
from meta_engine.riot_client import RiotAuthError

from .test_iris import kb  # noqa: F401  (fixture)

KEY = "sk-ant-api03-abcdefghijklmnopqrstuvwxyz"


@pytest.fixture
def store(tmp_path):
    return ConfigStore(tmp_path / "settings.json")


def test_config_persists_and_masks(store, tmp_path):
    changed = store.update({"anthropic_api_key": f"  {KEY} ", "platform": "euw1", "riot_api_key": ""})
    assert changed == ["anthropic_api_key", "platform"]
    again = ConfigStore(tmp_path / "settings.json")
    assert again.config.anthropic_api_key == KEY and again.config.platform == "euw1"
    pub = again.public()
    assert KEY not in json.dumps(pub) and pub["anthropic_api_key"].startswith("sk-ant")
    with pytest.raises(ValueError):
        again.update({"platform": "mars1"})
    s = again.meta_settings(Settings(api_key=None))
    assert s.platform == "euw1" and s.region == "europe"


def test_updater_runs_and_reports(tmp_path):
    calls = []
    release = threading.Event()

    def fake_run(settings, log):
        log("step one")
        calls.append(settings.api_key)
        release.wait(5)

    up = Updater(lambda: Settings(api_key="RGAPI-x"), run=fake_run)
    assert up.start()
    assert not up.start()  # refused while one is running
    release.set()
    up.wait(5)
    st = up.status()
    assert not st["running"] and st["error"] is None and "step one" in st["log"] and calls == ["RGAPI-x"]

    def failing(settings, log):
        raise RiotAuthError("Riot API refused the key (401: Unknown apikey).")

    up = Updater(lambda: Settings(api_key="RGAPI-x"), run=failing)
    up.start(); up.wait(5)
    assert "Unknown apikey" in up.status()["error"]

    up = Updater(lambda: Settings(api_key=None), run=fake_run)
    up.start(); up.wait(5)
    assert "Riot API key" in up.status()["error"]


def test_updater_staleness():
    import time
    up = Updater(lambda: Settings())
    assert up.needs_update(None) and up.needs_update(time.time() - 25 * 3600)
    assert not up.needs_update(time.time() - 3600)


def test_no_key_gives_friendly_message(kb):  # noqa: F811
    iris = Iris(kb, client_factory=lambda: None)
    events = list(iris.chat("hello"))
    assert events == [{"type": "error", "message": NO_KEY_MESSAGE}] and iris.messages == []


def test_app_build_uses_saved_key(store, monkeypatch, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("TFT_DATA_DIR", str(tmp_path / "data"))
    iris = build(store).iris
    assert iris.client is None
    store.update({"anthropic_api_key": KEY})
    iris.credentials_changed()
    assert iris.client.api_key == KEY


def test_auto_update_decisions(store, kb):  # noqa: F811
    started, synced = [], []
    up = Updater(lambda: Settings())
    up.start = lambda static_only=False: started.append(static_only) or True
    iris = Iris(kb, client_factory=lambda: None)
    app = SimpleNamespace(iris=iris, updater=up, config=store,
                          coach=SimpleNamespace(sync_in_background=lambda: synced.append(1)))
    auto_update(app)                      # has data, no Riot key: nothing to do
    assert started == [] and synced == []
    store.update({"riot_api_key": "RGAPI-x"})
    kb._meta.get()["generated_at"] = 0     # stale
    auto_update(app)
    assert started == [False] and synced == []
    store.update({"riot_id": "Someone#NA1"})
    auto_update(app)
    assert synced == [1]


def test_settings_endpoints(kb, store):  # noqa: F811
    iris = Iris(kb, client_factory=lambda: None)
    up = Updater(lambda: store.meta_settings(), run=lambda settings, log: log("ran"))
    server = serve(iris, port=0, open_browser=False, config=store, updater=up)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def post(path, body):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        return json.load(opener.open(req))

    try:
        status = json.load(opener.open(base + "/api/status"))
        assert status["app"] and status["needs_setup"] is not None
        out = post("/api/settings", {"anthropic_api_key": KEY, "riot_api_key": "RGAPI-1234567890abcdef"})
        assert set(out["changed"]) == {"anthropic_api_key", "riot_api_key"}
        raw = opener.open(base + "/api/settings").read().decode()
        assert KEY not in raw and "RGAPI-1234567890abcdef" not in raw
        assert not json.load(opener.open(base + "/api/status"))["needs_setup"]
        assert post("/api/update", {})["started"]
        up.wait(5)
        assert "ran" in json.load(opener.open(base + "/api/update"))["log"]
    finally:
        server.shutdown()
