import json

import httpx
import pytest

from updraft import models, online
from updraft.brains import ModelError
from updraft.online import BoostBrain, GroqBrain, check_key

HISTORY = [{"role": "user", "text": "Window: A"}, {"role": "assistant", "text": '{"a":"click","on":"B"}'}, {"role": "user", "text": "Window: C"}]


def answer(*actions):
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"actions": list(actions)})}}]})


def groq(*replies, log=None):
    left = list(replies)

    def handler(req):
        if log is not None:
            log.append(json.loads(req.content))
        r = left.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    return GroqBrain("gsk_x", httpx.MockTransport(handler))


async def ask(brain):
    return "".join([t async for t in brain.stream("sys", HISTORY, {"grammar": "g"})])


async def test_answers_become_the_usual_lines():
    log = []
    got = await ask(groq(answer({"a": "click", "on": "B", "count": None, "text": None}, {"a": "key", "keys": "enter"}), log=log))
    assert got == '{"a": "click", "on": "B"}\n{"a": "key", "keys": "enter"}\n'
    body = log[0]
    example = json.loads(body["messages"][2]["content"])["actions"][0]
    assert (example["a"], example["on"], example["text"]) == ("click", "B", None) and list(example) == list(online.EMPTY)
    assert body["response_format"]["json_schema"]["strict"] and "grammar" not in body
    item = body["response_format"]["json_schema"]["schema"]["properties"]["actions"]["items"]
    assert set(item["required"]) == set(item["properties"])         # strict mode insists


async def test_an_answer_groq_turned_down_is_still_used():
    """As the real service replied on 25 December 2026."""
    refused = httpx.Response(400, json={"error": {"code": "json_validate_failed", "message": "Generated JSON does not match",
                                                  "failed_generation": '{"actions":[{"a":"click","on":"B"}]}'}})
    assert await ask(groq(refused)) == '{"a": "click", "on": "B"}\n'


async def test_a_short_wait_is_waited_out():
    assert "B" in await ask(groq(httpx.Response(429, headers={"retry-after": "0.01"}), answer({"a": "click", "on": "B"})))


class Local:
    def __init__(self):
        self.asked = 0

    async def stream(self, system, history, extra=None):
        self.asked += 1
        yield "local\n"

    async def close(self):
        pass


def boost(cloud, local=None):
    said, started = [], []

    async def start():
        started.append(1)
        return local
    return BoostBrain(cloud, start, said.append), said, started


@pytest.mark.parametrize("trouble,word", [
    (httpx.Response(429, headers={"retry-after": "3600"}), "used up"), (httpx.ConnectError("x"), "reach"), (httpx.Response(401), "key")])
async def test_falls_back_to_this_computer_and_stays_there_a_while(trouble, word):
    local = Local()
    brain, said, started = boost(groq(trouble), local)
    assert await ask(brain) == "local\n" and await ask(brain) == "local\n"      # the second does not try online
    assert word in said[0] and len(said) == 1 and len(started) == 1 and local.asked == 2


async def test_goes_back_online_afterwards():
    brain, said, _ = boost(groq(httpx.Response(429, headers={"retry-after": "3600"}), answer({"a": "click", "on": "B"})), Local())
    await ask(brain)
    brain.rest_until = 0
    assert "B" in await ask(brain)


async def test_without_a_local_model_it_says_when_to_come_back():
    brain, _, _ = boost(groq(httpx.Response(429, headers={"retry-after": "3600"})))
    with pytest.raises(ModelError, match="back around .*sliders"):
        await ask(brain)


async def test_local_engine_is_not_started_until_needed():
    brain, _, started = boost(groq(answer({"a": "click", "on": "B"})), Local())
    await ask(brain)
    assert not started and not brain.here


def test_check_key():
    def reply(r):
        return httpx.MockTransport(lambda req: r)
    good = httpx.Response(200, json={"data": [{"id": online.MODEL}]})
    assert check_key("gsk_abc", reply(good)) == ""
    assert "starts with" in check_key("sk-abc") and "did not accept" in check_key("gsk_abc", reply(httpx.Response(401)))
    assert "no longer" in check_key("gsk_abc", reply(httpx.Response(200, json={"data": []})))


def test_key_is_kept_and_forgotten(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert not models.have(models.ONLINE)
    online.save_key("gsk_secret")
    assert online.load_key() == "gsk_secret" and models.have(models.ONLINE)
    assert b"gsk_secret" not in (tmp_path / "Updraft" / "groq.key").read_bytes()
    online.forget_key()
    assert online.load_key() == ""


async def test_starting_up_uses_no_request():
    from updraft.text_session import TextSession
    brain, _, started = boost(groq())           # any request would fail: there is no reply to give
    session = object.__new__(TextSession)
    session.brain = brain
    session._ask = lambda *a: pytest.fail("asked")
    await session._warm()
    assert not started
