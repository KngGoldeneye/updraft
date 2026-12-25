"""The text-reading loop on a real X display and a real app, with a scripted model."""
import asyncio
import json
import os
import sys

import pytest

if not (sys.platform.startswith("linux") and os.environ.get("DISPLAY")):
    pytest.skip("needs an X display", allow_module_level=True)

from test_desktop import Desk, human

from updraft.config import Config
from updraft.reader import Element, lay_out
from updraft.text_session import TextSession


def J(a, **kw):
    return json.dumps({"a": a, **kw}) + "\n"


class Eyes:
    """Stands in for UI Automation: the test app's real layout and what it currently says."""

    def __init__(self, desk):
        self.desk, self.opened, self.extra, self.covered = desk, [], [], False

    def read(self):
        x, y = self.desk.origin
        at = lambda l, t, r, b: (x + l, y + t, x + r, y + b)
        return lay_out("Target", [Element("edit", "Message", at(50, 50, 450, 90), self.desk.state["text"]),
                                  Element("button", "Apply", at(50, 120, 170, 160)),
                                  Element("button", "Send", at(200, 120, 320, 160)), *self.extra])

    def reachable(self, x, y):
        return not self.covered

    async def knows(self, name):
        return name == "Paint"

    def knows_now(self, name):
        return name == "Paint"

    async def open(self, name):
        self.opened.append(name)
        return ""


class Model:
    def __init__(self, *turns):
        self.turns, self.asked = list(turns), []

    async def stream(self, system, history, extra=None):
        if history[-1]["text"].endswith(("User: wait", "User: ")):
            return          # warming up, or reading ahead
        self.asked.append(history[-1]["text"])
        assert "grammar" in extra
        for line in (self.turns.pop(0) if self.turns else [J("done", text="end")]):
            await asyncio.sleep(0)
            yield line

    async def close(self):
        pass


@pytest.fixture
def desk(monkeypatch):
    made = []

    def make(*turns, **cfg):
        import updraft.session as plain
        d = object.__new__(Desk)
        d.origin = (0, 0)
        # Desk builds the picture-based session; swap in this one before it starts.
        def session(c, screen, hands, emit):
            d.model = Model(*turns)
            d.eyes = Eyes(d)
            return TextSession(c, screen, hands, emit, d.eyes, d.model)
        monkeypatch.setattr(plain, "Session", session)
        Desk.__init__(d, Config(hotkey="", **cfg))
        made.append(d)
        return d
    yield make
    for d in made:
        d.engine.quit()
        d.proc.kill()


def said(d):
    return [e["action"].text for e in d.seen("say")]


def test_types_and_clicks_by_name(desk):
    d = desk([J("type", **{"in": "Message"}, text="Zoë"), J("click", on="Apply")], [J("done", text="Applied")])
    d.engine.submit("write Zoë, apply it")
    d.finish()
    assert (d.state["text"], d.state["clicks"], said(d)) == ("Zoë", ["Apply"], ["Applied"])
    assert "Already done: type “Zoë” in “Message”; click “Apply”" in d.model.asked[1]


def test_typing_replaces_what_was_there(desk):
    d = desk([J("type", **{"in": "Message"}, text="one")], [J("type", **{"in": "Message"}, text="two")])
    d.engine.submit("one or two")
    d.finish()
    assert d.state["text"] == "two"


def test_does_not_do_the_same_thing_twice_unless_asked(desk):
    turns = [[J("click", on="Apply")]] * 3
    d = desk(*turns)
    d.engine.submit("make it apply")
    d.finish()
    assert d.state["clicks"] == ["Apply"] and said(d) == ["Done: click “Apply”."]


def test_names_from_windows_decide_what_needs_approval(desk):
    d = desk([J("click", on="Send")])
    d.engine.submit("send it")
    d.until(lambda: d.seen("review"))
    assert d.state["clicks"] == []
    d.engine.answer(False)
    d.finish()
    assert d.state["clicks"] == [] and said(d) == ["Okay, I left that alone."]


def test_enter_in_a_message_box_needs_approval(desk):
    d = desk([J("type", **{"in": "Message"}, text="on my way\n")])
    d.engine.submit("tell them I am on my way")
    d.until(lambda: d.seen("review"))
    assert "sends it" in d.seen("review")[0]["why"] and d.state["text"] == ""
    d.engine.answer(True)
    d.finish()
    assert d.state["text"] == "on my way"


def test_opens_programs_but_prefers_what_is_in_the_window(desk):
    d = desk([J("open", name="apply")], [J("open", name="Calculator")])
    d.engine.submit("go")
    d.finish()
    assert d.state["clicks"] == ["Apply"] and d.eyes.opened == ["Calculator"]


def test_gives_up_rather_than_guess(desk):
    d = desk(*[[J("click", on="Nowhere")]] * 5)
    d.engine.submit("go")
    d.finish()
    assert d.state["clicks"] == [] and "stuck" in said(d)[0]


def test_user_still_comes_first(desk):
    d = desk([J("type", **{"in": "Message"}, text="a" * 300)], [J("click", on="Apply")])
    d.engine.submit("type")
    d.until(lambda: len(d.state["text"]) > 20)
    human("mousemove", 700, 450)
    d.finish()
    assert d.seen("yield") and len(d.state["text"]) < 300 and d.state["clicks"] == ["Apply"]


def test_a_named_button_needs_no_model(desk):
    d = desk()
    d.engine.submit("Press the Apply button")
    d.finish()
    assert d.state["clicks"] == ["Apply"] and d.model.asked == [] and said(d) == ["Done: click “Apply”."]


def test_a_named_send_button_still_needs_approval(desk):
    d = desk()
    d.engine.submit("click send")
    d.until(lambda: d.seen("review"))
    d.engine.answer(False)
    d.finish()
    assert d.state["clicks"] == []


def test_never_clicks_a_window_in_the_way(desk):
    d = desk()
    d.eyes.covered = True
    d.engine.submit("press Apply")
    d.finish()
    assert d.state["clicks"] == [] and "covered" in said(d)[0]


def test_opens_a_known_program_without_the_model(desk):
    d = desk()
    d.engine.submit("open Paint")
    d.finish()
    assert d.eyes.opened == ["Paint"] and d.model.asked == []


def test_does_not_make_up_a_shortcut_for_a_missing_button(desk):
    d = desk([J("key", keys="ctrl+7")], [J("key", keys="ctrl+7")])
    d.engine.submit("press Seven")
    d.finish()
    assert "“Seven” is not in this window" in said(d)[0]


def test_steps_run_in_order(desk):
    d = desk([J("type", **{"in": "Message"}, text="hi")], [J("done", text="Typed it")])
    d.engine.submit("open Paint and type hi, then press Apply")
    d.finish()
    assert d.eyes.opened == ["Paint"] and (d.state["text"], d.state["clicks"]) == ("hi", ["Apply"])
    assert said(d) == ["Done: click “Apply”."]          # only the end is announced
    assert all(a.rsplit("User: ")[-1].startswith("type hi") for a in d.model.asked)


def test_steps_can_arrive_while_the_first_is_running(desk):
    d = desk([J("type", **{"in": "Message"}, text="a" * 150)], [J("done", text="ok")])
    d.engine._call("add", "write a lot")
    d.until(lambda: len(d.state["text"]) > 20)
    d.engine._call("add", "press Apply")
    d.finish()
    assert len(d.state["text"]) == 150 and d.state["clicks"] == ["Apply"]


def test_a_failed_step_drops_the_rest(desk):
    d = desk([J("click", on="Nowhere")], [J("click", on="Nowhere")])
    d.engine.submit("click the thing, then press Apply")
    d.finish()
    assert d.state["clicks"] == [] and "skipped the last step" in said(d)[0]


def test_no_means_do_this_instead(desk):
    d = desk([J("type", **{"in": "Message"}, text="a" * 400)])
    d.engine.submit("write a lot, then press Send")
    d.until(lambda: len(d.state["text"]) > 20)
    d.engine.submit("No, press Apply instead")
    d.finish()
    assert len(d.state["text"]) < 400 and d.state["clicks"] == ["Apply"]


def test_stop_clears_what_was_to_come(desk):
    d = desk([J("type", **{"in": "Message"}, text="a" * 400)])
    d.engine.submit("write a lot, then press Apply")
    d.until(lambda: len(d.state["text"]) > 20)
    d.engine.stop()
    d.until(lambda: d.seen("stopped"))
    import time
    time.sleep(1)
    assert d.state["clicks"] == [] and not d.engine.session.waiting


def test_knows_a_whole_command_when_it_hears_one(desk):
    d = desk()
    d.engine._call("look_ahead")
    d.until(lambda: d.engine.session.page)
    whole = d.engine.session.complete
    assert whole("press apply") and whole("Open Paint") and whole("write hi and then press Apply")
    assert not whole("press") and not whole("open") and not whole("type hello") and not whole("press the")
