"""What Updraft does with the words it hears. No microphone or speech model needed."""
import time
from types import SimpleNamespace

import pytest

from updraft import app
from updraft.reader import Element, find, lay_out
from updraft.voice import FILLER, NO, STOP, YES, plain, tidy


@pytest.mark.parametrize("said,which", [
    ("Stop.", STOP), ("Wait, stop!", STOP), ("okay stop it", STOP), ("Cancel that.", STOP),
    ("Yes.", YES), ("Yeah, go ahead.", YES), ("Allow it.", YES), ("No.", NO), ("Don’t do that.", NO),
    ("Um, okay.", FILLER), ("Thank you.", FILLER)])
def test_small_words(said, which):
    assert which.match(plain(said))


@pytest.mark.parametrize("said", ["Stop the music.", "Cancel my booking.", "Say yes to Ana.", "Don't save.", "Okay, open Notepad.", "No, the other one."])
def test_requests_are_not_mistaken_for_small_words(said):
    assert not any(r.match(plain(said)) for r in (STOP, YES, NO, FILLER))


def test_tidy():
    assert tidy("Go to example dot com.") == "Go to example.com"
    assert tidy(" Type  hello, how are you? ") == "Type hello, how are you?"


def test_misheard_names_still_find_their_button():
    page = lay_out("x", [Element("checkbox", n, (0, i * 40, 80, i * 40 + 20)) for i, n in enumerate(("Night light", "Airplane mode", "Save", "Save as"))])
    assert find(page, "nightlight", exact=True) == "Night light" and find(page, "air plane mode", exact=True) == "Airplane mode"
    assert find(page, "save", exact=True) == "Save" and find(page, "savings", exact=True) is None


@pytest.fixture
def engine():
    e = object.__new__(app.Engine)
    e.did = []
    e.speaker = SimpleNamespace(speaking=False, hush=lambda: e.did.append("hush"), say=lambda t: e.did.append(("say", t)))
    e.heard_at = e.stopped_at = e.asking_since = 0.0
    e.mic, e.talk_back = SimpleNamespace(on=True), True
    e.emit = lambda k, **d: None
    e.submit = lambda t: e.did.append(("submit", t))
    e.answer = lambda yes: e.did.append(("answer", yes))
    e.sent, e.session = 0, SimpleNamespace(add=None, complete=lambda t: False, look_ahead=None)
    e._call = lambda name, *a: e.did.append((name, *a))
    e.stop = lambda keep_listening=False: e.did.append("stop")
    return e


def test_a_request_is_passed_on(engine):
    engine.phrase("Open Notepad.")
    engine.phrase("Um.")
    engine.phrase("Yes.")           # nobody asked
    assert engine.did == [("submit", "Open Notepad")]


def test_stop_works_mid_phrase_and_counts_once(engine):
    engine.heard("Stop")
    engine.phrase("Stop.")
    assert engine.did == ["hush", "stop"]


def test_stop_works_while_it_is_talking_but_it_ignores_itself(engine):
    engine.speaker.speaking = True
    engine.phrase("Calculator is open.")
    assert engine.did == []
    engine.phrase("Stop.")
    assert "stop" in engine.did


def test_answers_only_count_after_the_question(engine):
    engine.asking_since = time.monotonic()
    engine.phrase("Yes.")
    assert engine.did == []         # said before the question could have been read
    engine.asking_since -= 2
    engine.phrase("Open Notepad.")
    assert engine.did == []         # neither yes nor no: keep waiting
    engine.phrase("Yes, go ahead.")
    assert engine.did[0] == ("answer", True)


def test_replies_are_spoken_only_while_listening(engine):
    engine.reply("Done: click “Apply”.")
    engine.mic.on = False
    engine.reply("Hello")
    assert engine.did == [("say", "Done.")]


def test_finished_steps_start_while_the_next_is_being_said(engine):
    engine.speech_began()
    for so_far in ("Open", "Open Notepad", "Open Notepad and type", "Open Notepad and type hello every"):
        engine.heard(so_far)
    assert engine.did == [("look_ahead",), ("add", "Open Notepad")]
    engine.phrase("Open Notepad and type hello everyone.")
    assert engine.did[2:] == [("add", "type hello everyone")]


def test_the_next_phrase_starts_afresh(engine):
    engine.heard("Open Notepad and type hi")
    engine.phrase("Open Notepad and type hi.")
    engine.did.clear()
    engine.speech_began()
    engine.phrase("Press Save.")
    assert engine.did == [("look_ahead",), ("submit", "Press Save")]


def test_nothing_starts_early_during_a_correction_or_a_question(engine):
    engine.heard("No, open Paint and type")
    engine.asking_since = 1
    engine.heard("Open Notepad and type hello")
    assert engine.did == []


def test_short_answers_need_no_pause(engine):
    assert engine.complete("Stop.") and not engine.complete("Yes.")
    engine.asking_since = 1
    assert engine.complete("Yes.")
