"""What Updraft does with the words it hears. No microphone or speech model needed."""
import time
from types import SimpleNamespace

import numpy as np
import pytest

from updraft import app, models
from updraft.attention import address, sounds_like_a_request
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


def test_numbers_find_digits():
    page = lay_out("Calculator", [Element("button", str(i), (i * 40, 0, i * 40 + 30, 30)) for i in range(10)])
    assert find(page, "seven", exact=True) == "7" and find(page, "7", exact=True) == "7" and find(page, "eleven", exact=True) is None


@pytest.fixture
def engine(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    e = object.__new__(app.Engine)
    e.did = []
    e.speaker = SimpleNamespace(speaking=False, hush=lambda: e.did.append("hush"), say=lambda t: e.did.append(("say", t)))
    e.heard_at = e.stopped_at = e.asking_since = 0.0
    e.mic, e.talk_back = SimpleNamespace(on=True), True
    e.shown = []
    e.emit = lambda k, **d: e.shown.append(k)
    e.submit = lambda t: e.did.append(("submit", t))
    e.answer = lambda yes: e.did.append(("answer", yes))
    e.only_named = e.only_me = False
    e.learning, e.is_me, e.called_at = None, None, 0.0
    e.ears = SimpleNamespace(heard_sound=lambda: np.zeros(20000))
    e.voiceprint = SimpleNamespace(is_me=lambda sound: e.voice_is_mine)
    e.voice_is_mine = True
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
    engine.reply("Clicked “Apply”.")
    engine.mic.on = False
    engine.reply("Hello")
    assert engine.did == [("say", "Clicked “Apply”.")]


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


@pytest.mark.parametrize("said,names,rest", [
    ("Updraft, open Notepad", ["Updraft"], "open Notepad"), ("Hey up draft, stop", ["Updraft"], "stop"),
    ("Open Notepad, Updraft", ["Updraft"], "Open Notepad"), ("Updraft", ["Updraft"], ""), ("Jarvas, scroll down", ["Jarvis"], "scroll down"),
    ("Siobhan, go back", ["Siobhan"], "go back"), ("Shivorn go back", ["Siobhan", "Shivorn"], "go back"),
    ("Open Notepad", ["Updraft"], None), ("The draft is ready", ["Updraft"], None), ("Max, go back", ["Max"], "go back"),
    ("Mix the colours", ["Max"], None), ("Okay computer, close this", ["Computer"], "close this")])
def test_its_name(said, names, rest):
    assert address(said, names) == rest


@pytest.mark.parametrize("said", ["Open Spotify", "Could you mute the sound", "Next page", "Type shut the door", "Search for coffee near me",
                                  "Please print two copies", "Go to example.com"])
def test_requests(said):
    assert sounds_like_a_request(said)


@pytest.mark.parametrize("said", ["It's raining again", "Go get your shoes", "Take the bins out", "She said close it", "What's for dinner",
                                  "Shut the door", "Open the window", "I think it opens at nine", "Turn left, it's on your right"])
def test_people_talking(said):
    assert not sounds_like_a_request(said)


def test_people_talking_does_nothing(engine):
    engine.heard("I told him we should open the window and close the door")
    engine.phrase("I told him we should open the window and close the door.")
    assert engine.did == [] and engine.shown == ["not_for_me"]


def test_with_its_name_required(engine):
    engine.only_named = True
    engine.phrase("Open Notepad.")
    assert engine.did == []
    engine.phrase("Updraft, open Notepad.")
    assert engine.did == [("submit", "open Notepad")]
    engine.phrase("Stop.")                              # always allowed
    assert engine.did[-1] == "stop"


def test_its_name_alone_then_the_request(engine):
    engine.only_named = True
    engine.phrase("Updraft.")
    assert engine.did == [] and engine.shown == ["called"]
    engine.phrase("The blue one.")                      # anything goes, having been called
    assert engine.did == [("submit", "The blue one")]
    engine.phrase("Open Notepad.")                      # but only the once
    assert len(engine.did) == 1


def test_steps_after_its_name_start_early(engine):
    engine.only_named = True
    engine.heard("Updraft, open Notepad and type hello")
    assert engine.did == [("add", "open Notepad")]
    engine.phrase("Updraft, open Notepad and type hello there.")
    assert engine.did[1:] == [("add", "type hello there")]


def test_somebody_else_is_ignored(engine):
    engine.only_me, engine.voice_is_mine = True, False
    engine.heard("Open Notepad and type hello")
    engine.phrase("Open Notepad and type hello.")
    engine.asking_since = 1
    engine.is_me = None
    engine.phrase("Yes.")                               # least of all may they approve something
    assert engine.did == []
    engine.phrase("Stop.")
    assert engine.did[-1] == "stop"


def test_waits_for_enough_sound_to_know_who_it_is(engine):
    engine.only_me = True
    engine.ears.heard_sound = lambda: np.zeros(8000)
    engine.heard("Open Notepad and type")
    assert engine.did == []
    engine.phrase("Open Notepad and type hi.")
    assert engine.did == [("submit", "Open Notepad and type hi")]


def test_while_learning_a_voice_nothing_is_a_request(engine):
    got = []
    engine.learning = lambda text, sound: got.append(text)
    engine.heard("Updraft, open my email and")
    engine.phrase("Updraft, open my email.")
    assert got == ["Updraft, open my email"] and engine.did == []


def test_the_voice_is_kept(engine):
    from updraft.attention import VoicePrint
    v = VoicePrint(np.arange(192, dtype=np.float32))
    v.save()
    models.remember(name="Jarvis")
    assert (VoicePrint.load().mine == v.mine).all() and VoicePrint().is_me(None)


def test_quiet_speech_is_turned_up_and_loud_left_alone():
    from updraft.voice import louder
    wave = np.sin(np.arange(16000) / 20).astype(np.float32)
    assert 0.35 < np.abs(louder(wave * 0.01)).max() < 0.45
    assert (louder(wave * 0.8) == wave * np.float32(0.8)).all() and len(louder(np.zeros(0, np.float32))) == 0


def test_a_second_hearing_does_not_repeat_or_drop_steps(engine):
    engine.speech_began()
    engine.heard("Open Notepad and type hello and")
    engine.ears.rough = "Open Notepad and type hello then."
    engine.phrase("Open Notepad and type hello there.")
    assert engine.did[-2:] == [("add", "Open Notepad"), ("add", "type hello there")]
    engine.did.clear()
    engine.speech_began()
    engine.heard("Open Notepad and press Save now")
    engine.ears.rough = "Open Notepad and press Save."
    engine.phrase("Open Notepad impress save.")         # heard as one step the second time
    assert engine.did[-1] == ("add", "press Save")
