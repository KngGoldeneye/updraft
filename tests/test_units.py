import json

import httpx
import numpy as np
import pytest
from PIL import Image

from updraft.actions import Action, BadAction, LineReader, parse
from updraft.brains import HttpBrain, ModelError
from updraft.config import Config, load
from updraft.safety import Gate
from updraft.screen import Frame, Screen

SIZE = (1000, 500)


def test_points_become_fractions():
    a = parse({"a": "click", "x": 500, "y": 250, "on": "OK"}, SIZE)
    assert (a.x, a.y) == (0.5, 0.5)
    assert parse({"a": "move", "x": 500, "y": 500}, SIZE, grid=True).y == 0.5


@pytest.mark.parametrize("obj", [
    [], {"a": "explode"}, {"a": []}, {"a": "click", "x": 1, "y": 1}, {"a": "move", "x": 5000, "y": 1},
    {"a": "move", "x": -1, "y": 1}, {"a": "move", "x": float("nan"), "y": 1}, {"a": "move", "x": "1", "y": 1},
    {"a": "type", "text": 5}, {"a": "click", "x": 1, "y": 1, "on": "x", "count": 99},
    {"a": "click", "x": 1, "y": 1, "on": "x", "button": "__class__"}])
def test_bad_actions(obj):
    with pytest.raises(BadAction):
        parse(obj, SIZE)


def test_lines_arrive_in_pieces():
    r = LineReader()
    text = '```json\n{"a":"type","text":"a\\nb"}\nHello there\n{"a":"done"}'
    out = [o for ch in text for o in r.feed(ch)] + r.close()
    assert [o["a"] for o in out] == ["type", "say", "done"]
    assert out[0]["text"] == "a\nb"


@pytest.mark.parametrize("a,flag", [
    (Action("click", {"on": "Send button"}), True),
    (Action("click", {"on": "Empty Trash"}), True),
    (Action("click", {"on": "Search field"}), False),
    (Action("click", {"on": "Sender column"}), False),
    (Action("click", {"on": "x"}, risk="emails the team"), True),
    (Action("key", {"keys": "cmd+Return"}), True),
    (Action("key", {"keys": "ctrl+c"}), False),
    (Action("type", {"text": "rm -rf build\n"}), True),
    (Action("type", {"text": "hello\nworld"}), False)])
def test_reviews(a, flag):
    assert bool(Gate().review(a)) is flag


def test_command_split_across_actions_is_reviewed():
    g = Gate()
    for part in ("rm ", "-rf /tmp/x"):
        a = Action("type", {"text": part})
        assert not g.review(a)
        g.record(a)
    enter = Action("key", {"keys": "Enter"})
    assert g.review(enter)
    g.record(enter)
    assert not g.review(enter)


def test_config(tmp_path):
    f = tmp_path / "c.toml"
    f.write_text('backend = "ollama"\nmodel = "qwen3-vl"\n')
    c = load({"cursor": "slow", "model": None}, f)
    assert (c.protocol, c.model_name, c.cursor, c.grid, c.problems()) == ("chat", "qwen3-vl", "slow", True, [])
    assert not Config(backend="openai").grid
    free = Config()
    assert free.local and free.grid and free.frames_sent == 1 and free.problems() == []
    f.write_text("nope = 1\n")
    with pytest.raises(ValueError, match="nope"):
        load({}, f)


def test_mask_and_stale_check():
    def frame(color, t=0.0):
        img = Image.new("RGB", (400, 200), color)
        return Frame(img, np.zeros((80, 160), np.int16), t)
    s = Screen()
    s.latest = frame("white")
    s.mask = (0.4, 0.8, 0.6, 1.0)
    assert s.contains_mask(0.5, 0.9) and not s.contains_mask(0.1, 0.1)
    assert not s.moved_under(frame("white"), 0.5, 0.5)
    assert s.moved_under(frame("black"), 0.5, 0.5)


def sse(*events):
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"


async def collect(cfg, handler):
    b = HttpBrain(cfg, httpx.MockTransport(handler))
    return [t async for t in b.stream("sys", [{"role": "assistant", "text": "a"},
                                              {"role": "user", "text": "hi", "images": ["data:x"]}])]


async def test_responses_protocol():
    def handler(req):
        body = json.loads(req.content)
        assert req.url.path == "/v1/responses" and body["store"] is False
        assert body["input"][0]["content"][0]["type"] == "output_text"
        assert body["input"][1]["content"][1] == {"type": "input_image", "image_url": "data:x", "detail": "original"}
        return httpx.Response(200, text=sse({"type": "response.output_text.delta", "delta": "x"},
                                            {"type": "response.completed"}))
    assert await collect(Config(backend="openai"), handler) == ["x"]


async def test_chat_protocol_retries_then_streams():
    calls = []

    def handler(req):
        calls.append(req)
        if len(calls) == 1:
            return httpx.Response(503, text="busy")
        return httpx.Response(200, text=sse({"choices": [{"delta": {"content": "y"}}]}, {"choices": []}))
    assert await collect(Config(backend="ollama", model="m"), handler) == ["y"]


async def test_errors_are_readable():
    with pytest.raises(ModelError, match="401.*bad key"):
        await collect(Config(backend="openai"), lambda r: httpx.Response(401, json={"error": {"message": "bad key"}}))
    with pytest.raises(ModelError, match="overloaded"):
        await collect(Config(backend="openai"), lambda r: httpx.Response(200, text=sse(
            {"type": "response.failed", "response": {"error": {"message": "overloaded"}}})))


async def test_missing_local_model_says_what_to_do():
    def refuse(req):
        raise httpx.ConnectError("refused")
    with pytest.raises(ModelError, match="ollama pull"):
        await collect(Config(), refuse)


def test_trim_keeps_requests():
    from updraft.session import _trim
    h = [{"role": "user", "text": "User: book it"}] + [{"role": "assistant", "text": str(i)} for i in range(30)]
    assert [m["text"] for m in _trim(h, 3)] == ["User: book it", "27", "28", "29"]
