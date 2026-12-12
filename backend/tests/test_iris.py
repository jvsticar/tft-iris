import json
import random
import threading
import urllib.request
from types import SimpleNamespace as NS

import anthropic
import pytest

from iris.assistant import Iris
from iris.knowledge import Knowledge, ToolError, clean_text, run_tool, validate_input
from iris.server import serve
from meta_engine import export, static_data
from meta_engine.config import Settings
from meta_engine.storage import Store

from . import fixtures


@pytest.fixture
def kb(tmp_path):
    s = Settings(api_key="x")
    s.data_dir = tmp_path
    static = fixtures.static()
    static_data.save(static, s.static_path)
    store = Store(s.db_path)
    rng = random.Random(11)
    for i in range(400):
        store.add_match(fixtures.make_match(f"NA1_{i}", rng))
    store.commit()
    export.save(export.build_meta(store, static, s, log=lambda *_: None), s.meta_path)
    store.close()
    return Knowledge(s)


# ----------------------------------------------------------------- tools

def test_tier_list_and_comp_guide(kb):
    tl = kb.tier_list(limit=2)
    assert len(tl["comps"]) == 2 and tl["comps"][0]["name"] == "Rebel Jinx"
    guide = kb.get_comp("jinx")
    assert guide["final_board"][0] in {"Vi", "Jinx", "Garen", "Caitlyn"}
    assert "augment_stats" in guide and guide["common_augments"][0].endswith("Augment")


def test_in_game_hides_augment_stats(kb):
    kb.in_game = True
    guide = kb.get_comp("Rebel Jinx")
    assert "augment_stats" not in guide and "augments_out_of_game_only" not in guide
    aug = kb.lookup("Good Augment", "augment")
    assert "stats_by_comp" not in aug and aug["common_in_comps"]
    kb.in_game = False
    assert kb.lookup("Good Augment", "augment")["stats_by_comp"]


def test_emblem_search(kb):
    res = kb.search_comps(item="rebel emblem")
    assert res["emblem"]["trait"] == "Rebel"
    jinx = next(c for c in res["comps"] if c["name"] == "Rebel Jinx")
    # Rebels already in the comp can't usefully hold it
    assert "Jinx" not in jinx["emblem_holder_options"] and "Garen" in jinx["emblem_holder_options"]


def test_lookup_and_item_stats(kb):
    glove = kb.lookup("sparring gloves")
    assert glove["type"] == "component" and any("Last Whisper" in b for b in glove["builds_into"])
    assert kb.lookup("Jinx")["cost"] == 2
    assert kb.lookup("rebel")["kind"] == "trait"
    stats = kb.item_stats("jinx", ["guinsoo", "glove"])
    assert stats["component_completions"]["Sparring Gloves"][0]["name"] == "Last Whisper"
    with pytest.raises(ToolError):
        kb.item_stats("nobody")


def test_validate_input():
    assert validate_input("get_comp", {"comp": "x"}) is None
    assert "Missing" in validate_input("get_comp", {})
    assert validate_input("tier_list", {"limit": "5"})
    assert validate_input("tier_list", {"tier": "Z"})
    assert validate_input("item_stats", {"champion": "a", "held_items": [1]})
    assert validate_input("nope", {})


def test_clean_text():
    assert clean_text("Deal <magicDamage>@Damage*100@%</magicDamage> (%i:scaleAP%)<br>Next") == "Deal [Damage]% ( AP)\nNext"


def test_missing_meta_is_a_tool_error(tmp_path):
    s = Settings(api_key="x"); s.data_dir = tmp_path
    with pytest.raises(ToolError, match="update"):
        Knowledge(s).tier_list()


# ------------------------------------------------------- conversation loop

def text_block(t):
    return NS(type="text", text=t)


def tool_block(id_, name, inp):
    return NS(type="tool_use", id=id_, name=name, input=inp)


class FakeStream:
    def __init__(self, blocks, stop_reason):
        self.blocks, self.stop_reason = blocks, stop_reason

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        for b in self.blocks:
            if b.type == "text":
                yield NS(type="text", text=b.text)
            else:
                yield NS(type="content_block_start", content_block=b)

    def get_final_message(self):
        return NS(content=self.blocks, stop_reason=self.stop_reason)


class FakeClient:
    """Plays back scripted turns and records every request."""

    def __init__(self, turns):
        self.turns = list(turns)
        self.requests = []
        self.beta = NS(messages=NS(stream=self._stream))

    def _stream(self, **kw):
        self.requests.append({**kw, "messages": list(kw["messages"])})
        turn = self.turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        return FakeStream(*turn)


def test_chat_runs_tools_and_streams(kb):
    client = FakeClient([
        ([text_block("Let me check. "), tool_block("t1", "tier_list", {"limit": 3})], "tool_use"),
        ([text_block("Rebel Jinx is the top comp.")], "end_turn"),
    ])
    iris = Iris(kb, client)
    events = list(iris.chat("best comps?"))
    assert [e["type"] for e in events] == ["text", "tool", "text", "done"]
    # Tool result went back to the model, and the request had the expected settings
    second = client.requests[1]
    result = second["messages"][-1]["content"][0]
    assert result["tool_use_id"] == "t1" and "Rebel Jinx" in result["content"]
    assert second["model"] == "claude-opus-5-5" and second["fallbacks"] == "default"
    assert all(t["eager_input_streaming"] for t in second["tools"])
    assert "thinking" not in second  # Opus 5.5: adaptive by default


def test_invalid_tool_input_returns_error_result(kb):
    client = FakeClient([
        ([tool_block("t1", "get_comp", {"wrong": 1})], "tool_use"),
        ([text_block("ok")], "end_turn"),
    ])
    list(Iris(kb, client).chat("hi"))
    res = client.requests[1]["messages"][-1]["content"][0]
    assert res["is_error"] and "INVALID_INPUT" in res["content"]


def test_mode_switch_sends_system_note_once(kb):
    client = FakeClient([([text_block("a")], "end_turn"), ([text_block("b")], "end_turn")])
    iris = Iris(kb, client)
    iris.set_in_game(True)
    list(iris.chat("q1"))
    list(iris.chat("q2"))
    first, second = client.requests
    assert first["messages"][-1] == {"role": "system", "content": iris_note(first)}
    assert sum(m["role"] == "system" for m in second["messages"]) == 1
    assert kb.in_game


def iris_note(req):
    return next(m["content"] for m in req["messages"] if m["role"] == "system")


def test_failed_request_rolls_back_and_keeps_note(kb):
    err = anthropic.APIConnectionError(request=NS(method="POST", url="x"))
    client = FakeClient([err, ([text_block("back")], "end_turn")])
    iris = Iris(kb, client)
    iris.set_in_game(True)
    events = list(iris.chat("q1"))
    assert events[-1]["type"] == "error" and iris.messages == []
    list(iris.chat("q2"))
    msgs = client.requests[1]["messages"]
    assert msgs[0] == {"role": "user", "content": "q2"} and msgs[1]["role"] == "system"


def test_refusal_and_truncation(kb):
    client = FakeClient([([text_block("")], "refusal")])
    events = list(Iris(kb, client).chat("x"))
    assert any(e["type"] == "error" for e in events)
    client = FakeClient([([tool_block("t1", "lookup", {"name": "Ji"})], "max_tokens")])
    iris = Iris(kb, client)
    events = list(iris.chat("x"))
    assert any(e["type"] == "error" for e in events)
    assert iris.messages[-1]["content"][0]["is_error"]  # history stays valid


# ------------------------------------------------------------- web server

def test_server_streams_chat(kb):
    client = FakeClient([([text_block("Hello "), text_block("there")], "end_turn")])
    server = serve(Iris(kb, client), port=0, open_browser=False)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    # Talk to it directly even when the machine has an HTTP proxy configured.
    urllib.request.install_opener(urllib.request.build_opener(urllib.request.ProxyHandler({})))
    try:
        status = json.load(urllib.request.urlopen(base + "/api/status"))
        assert status["name"] == "IRIS" and status["comps"] == 3
        assert b"<title>IRIS</title>" in urllib.request.urlopen(base + "/").read()
        req = urllib.request.Request(base + "/api/chat", data=json.dumps({"message": "hi"}).encode(),
                                     headers={"Content-Type": "application/json"})
        body = urllib.request.urlopen(req).read().decode()
        events = [json.loads(l[6:]) for l in body.split("\n\n") if l.startswith("data: ")]
        assert "".join(e.get("text", "") for e in events) == "Hello there"
        # Cross-site posts are refused
        bad = urllib.request.Request(base + "/api/reset", data=b"{}", headers={"Origin": "http://evil.example"})
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(bad)
        assert e.value.code == 403
    finally:
        server.shutdown()
