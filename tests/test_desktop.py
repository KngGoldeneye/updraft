"""End-to-end on a real X display: real capture, real input, a real app; only the model is scripted.

    xvfb-run -s "-screen 0 1000x600x24" pytest tests/test_desktop.py
"""
import asyncio
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

if not (sys.platform.startswith("linux") and os.environ.get("DISPLAY")):
    pytest.skip("needs an X display", allow_module_level=True)

import websockets

from updraft.app import Engine
from updraft.config import Config

FIELD, APPLY, SEND = (200, 70), (110, 140), (260, 140)


def L(a, xy=None, **kw):
    if xy:
        kw["x"], kw["y"] = xy
    return json.dumps({"a": a, **kw}) + "\n"


class Script:
    """Plays one list of chunks per turn; numbers are pauses. Records what it was sent."""

    def __init__(self, *turns):
        self.turns, self.sent = list(turns), []

    async def stream(self, system, history):
        self.sent.append(history)
        for c in (self.turns.pop(0) if self.turns else [L("done", text="end")]):
            if isinstance(c, (int, float)):
                await asyncio.sleep(c)
            else:
                yield c

    async def close(self):
        pass

    def text(self):
        return "\n".join(m["text"] for m in self.sent[-1])


class Desk:
    def __init__(self, cfg, *args):
        self.lines, self.events = [], []
        self.proc = subprocess.Popen([sys.executable, Path(__file__).with_name("target.py"), *args],
                                     stdout=subprocess.PIPE, text=True, env={**os.environ, "QT_QPA_PLATFORM": "xcb"})
        threading.Thread(target=lambda: [self.lines.append(json.loads(x)) for x in self.proc.stdout], daemon=True).start()
        self.until(lambda: self.lines or self.proc.poll() is not None)
        assert self.lines, "the target app did not start"
        self.engine = Engine(cfg, lambda k, **d: self.events.append((k, d))).start()

    def play(self, *turns):
        self.brain = self.engine.session.brain = Script(*turns)
        return self

    def until(self, test, limit=8):
        end = time.time() + limit
        while not test():
            assert time.time() < end, f"timed out; state={self.state if self.lines else None} events={[k for k, _ in self.events]}"
            time.sleep(0.01)

    @property
    def state(self):
        return self.lines[-1]

    def seen(self, kind):
        return [d for k, d in self.events if k == kind]

    def finish(self):
        def last():
            return next((k for k, _ in reversed(self.events) if k in ("busy", "idle")), None)
        self.until(lambda: self.seen("busy") and last() == "idle")
        time.sleep(0.1)


@pytest.fixture
def desk():
    made = []

    def make(*args, **cfg):
        made.append(Desk(Config(**{"hotkey": "", "max_side": 2000, "coords": "pixel", **cfg}), *args))
        return made[-1]
    yield make
    for d in made:
        d.engine.quit()
        d.proc.kill()


def human(*args):
    subprocess.run(["xdotool", *map(str, args)], check=True)


def test_acts_while_the_model_is_still_writing(desk):
    d = desk().play([L("click", FIELD, on="text field"), L("type", text="Hello, Zoë! x+1"), 1.5, L("click", APPLY, on="Apply button")])
    d.engine.submit("fill it in")
    d.until(lambda: d.state["text"] == "Hello, Zoë! x+1", 3)
    assert d.state["clicks"] == []
    d.finish()
    assert d.state["clicks"] == ["Apply"]
    assert not d.seen("yield"), "mistook its own input for the user's"


def test_drag_scroll_and_keys(desk):
    d = desk().play([L("drag", (56, 215), x2=300, y2=215, on="slider"), L("scroll", (600, 200), dy=5),
                     L("click", FIELD, on="field"), L("type", text="abc"), L("key", keys="ctrl+a"), L("key", keys="Backspace")])
    d.engine.submit("go")
    d.finish()
    assert d.state["slider"] > 40 and d.state["scroll"] > 0 and d.state["text"] == ""
    assert not d.seen("yield")


def test_user_takes_over_then_it_resumes(desk):
    d = desk().play([L("click", FIELD, on="field"), L("type", text="a" * 400), L("click", APPLY, on="Apply")])
    d.engine.submit("type a lot")
    d.until(lambda: len(d.state["text"]) > 20)
    human("mousemove", 700, 450)
    d.until(lambda: d.seen("yield"), 1)
    d.finish()
    assert len(d.state["text"]) < 400 and d.state["clicks"] == []
    assert "user took the mouse" in d.brain.text()


def test_escape_twice_stops_mid_word(desk):
    d = desk().play([L("click", FIELD, on="field"), L("type", text="b" * 800)])
    d.engine.submit("type a lot")
    d.until(lambda: len(d.state["text"]) > 20)
    human("key", "--delay", "120", "Escape", "Escape")
    d.until(lambda: d.seen("stopped"), 1)
    n = len(d.state["text"])
    time.sleep(0.5)
    assert len(d.state["text"]) <= n + 3 and n < 800 and not d.engine.session.busy


def test_escape_once_only_pauses(desk):
    d = desk().play([L("click", FIELD, on="field"), L("type", text="b" * 400)], [L("click", APPLY, on="Apply")])
    d.engine.submit("type a lot")
    d.until(lambda: len(d.state["text"]) > 20)
    human("key", "Escape")
    d.finish()
    assert d.seen("yield") and not d.seen("stopped") and d.state["clicks"] == ["Apply"]


def test_its_own_escape_is_not_a_stop(desk):
    d = desk().play([L("key", keys="Escape"), L("key", keys="Escape"), L("click", APPLY, on="Apply")])
    d.engine.submit("close it")
    d.finish()
    assert d.state["clicks"] == ["Apply"] and not d.seen("stopped")


@pytest.mark.parametrize("allow", [True, False])
def test_send_waits_for_approval(desk, allow):
    d = desk().play([L("click", SEND, on="Send button"), L("click", APPLY, on="Apply")])
    d.engine.submit("send it")
    d.until(lambda: d.seen("review"))
    time.sleep(0.3)
    assert d.state["clicks"] == []
    d.engine.answer(allow)
    d.finish()
    assert d.state["clicks"] == (["Send", "Apply"] if allow else [])
    if not allow:
        assert len(d.brain.sent) == 1 and "did not approve" in d.engine.session.history[-1]["text"]


def test_unanswered_review_is_declined(desk):
    d = desk(review_seconds=0.5).play([L("click", SEND, on="Send button")])
    d.engine.submit("send it")
    d.finish()
    assert d.seen("review") and d.state["clicks"] == []


def test_does_not_click_what_has_changed(desk):
    d = desk("--cover").play([1.8, L("click", APPLY, on="Apply")])
    d.engine.submit("apply")
    d.finish()
    assert d.state["clicks"] == [] and "changed there after you looked" in d.brain.text()


def test_change_of_direction_mid_task(desk):
    d = desk().play([L("click", FIELD, on="field"), L("type", text="c" * 400)], [L("click", APPLY, on="Apply")])
    d.engine.submit("type c")
    d.until(lambda: len(d.state["text"]) > 10)
    d.engine.submit("actually just apply")
    d.until(lambda: d.state["clicks"] == ["Apply"])
    assert len(d.state["text"]) < 400 and "User: actually just apply" in d.brain.text()


def test_cannot_click_its_own_bar(desk):
    d = desk().play([L("click", APPLY, on="Apply")])
    d.engine.screen.mask = (0, 0.2, 0.3, 0.3)
    d.engine.submit("x")
    d.finish()
    assert d.state["clicks"] == [] and "control bar" in d.brain.text()


def test_dry_run_touches_nothing(desk):
    d = desk(dry_run=True).play([L("click", APPLY, on="Apply"), L("type", text="no")])
    d.engine.submit("x")
    d.finish()
    assert d.state["clicks"] == [] and d.state["text"] == "" and len(d.seen("act")) == 2


def test_bad_line_stops_the_batch(desk):
    d = desk().play([L("click", (9999, 1), on="nowhere"), L("click", APPLY, on="Apply")])
    d.engine.submit("x")
    d.finish()
    assert d.state["clicks"] == [] and "off screen" in d.brain.text()


def test_default_model_uses_the_1000_grid(desk):
    d = desk(coords="auto").play([L("click", (110, 233), on="Apply")])      # 110/1000 and 140/600 of the screen
    d.engine.submit("apply")
    d.finish()
    assert d.state["clicks"] == ["Apply"]


def test_never_repeats_a_click_that_changed_nothing(desk):
    d = desk().play(*[[L("click", (110 + i, 140), on="Apply")] for i in range(10)])
    d.engine.submit("apply")
    d.finish()
    assert d.state["clicks"] == ["Apply"] and len(d.brain.sent) == 3
    assert "you already did click “Apply”" in d.brain.text()


def test_can_repeat_a_click_that_works(desk):
    page = [L("click", (740, 330), on="list scroll bar")]         # each click pages down
    d = desk().play(page, page)
    d.engine.submit("scroll down two pages")
    d.finish()
    assert len({x["scroll"] for x in d.lines}) >= 3


def test_realtime_session(desk, monkeypatch):
    got, port = [], []

    async def server(ws):
        async def turn(output):
            await ws.send(json.dumps({"type": "response.created"}))
            await ws.send(json.dumps({"type": "response.done", "response": {"status": "completed", "output": output}}))

        def call(cid, *actions):
            return [{"type": "function_call", "call_id": cid, "name": "act",
                     "arguments": json.dumps({"actions": [json.loads(a) for a in actions]})}]
        n = 0
        async for raw in ws:
            e = json.loads(raw)
            got.append(e)
            if e["type"] == "response.create":
                n += 1
                if n == 1:
                    await turn(call("c1", L("click", FIELD, on="field"), L("type", text="d" * 600)))
                elif n == 2:
                    await turn(call("c2", L("click", APPLY, on="Apply")))
                else:
                    await ws.send(json.dumps({"type": "response.output_text.done", "text": "Applied"}))
                    await turn([])

    ready = threading.Event()

    def serve():
        async def go():
            async with websockets.serve(server, "127.0.0.1", 0, max_size=None) as s:
                port.append(s.sockets[0].getsockname()[1])
                ready.set()
                await asyncio.sleep(30)
        asyncio.run(go())
    threading.Thread(target=serve, daemon=True).start()
    ready.wait(5)
    d = desk(backend="realtime", base_url=f"ws://127.0.0.1:{port[0]}")
    d.engine.submit("type d")
    d.until(lambda: len(d.state["text"]) > 10)
    d.engine.submit("no, apply")            # arrives while the first batch is still typing
    d.until(lambda: d.state["clicks"] == ["Apply"])
    d.until(lambda: d.seen("caption"))
    d.finish()
    assert len(d.state["text"]) < 600
    results = {e["item"]["call_id"]: e["item"]["output"] for e in got
               if e.get("item", {}).get("type") == "function_call_output"}
    assert "interrupted" in results["c1"] and "performed" in results["c2"]
    assert got[0]["type"] == "session.update"
    assert not d.seen("error")
