"""Wires the screen, hands, model, voice and UI together."""
from __future__ import annotations

import asyncio
import sys
import threading
import time

from .config import Config
from .control import Guard, Hands
from .screen import Screen


QUIET_FOR = 180           # seconds without a word before the microphone turns itself off
CHANGE_MODEL = 77        # run_ui's answer when the user wants the model picker


class Engine:
    """Runs the session on its own event loop thread. Public methods are safe from any thread."""

    def __init__(self, cfg: Config, emit, on_hotkey=None, brain=None):
        self.cfg, self.emit, self.brain = cfg, emit, brain
        if brain:
            brain.tell = lambda text: emit("caption", text=text)
        self.loop = asyncio.new_event_loop()
        self.screen = Screen(cfg.monitor, cfg.fps, cfg.max_side)
        self.guard = Guard(self.stop, on_hotkey, cfg.hotkey)
        self.mic = None
        self.session = None
        from .voice import Speaker
        self.speaker, self.talk_back = Speaker(), False
        self.heard_at = self.stopped_at = self.asking_since = 0.0
        self.sent = 0           # steps of the phrase being said that are already under way

    def start(self):
        self.screen.start()
        self.guard.start()
        hands = Hands(self.screen, self.guard, self.cfg.cursor)
        if self.cfg.protocol == "realtime":
            from .realtime import RATE, RealtimeSession
            player = None
            if self.cfg.speak:
                from .voice import Player
                player = Player(RATE)
            self.session = RealtimeSession(self.cfg, self.screen, hands, self.emit, player)
        elif self.cfg.read:
            from .text_session import TextSession
            from .windows import Eyes
            self.session = TextSession(self.cfg, self.screen, hands, self.emit, Eyes(), self.brain)
        else:
            from .session import Session
            self.session = Session(self.cfg, self.screen, hands, self.emit)
        if self.cfg.voice:
            self._start_voice()
        threading.Thread(target=self._run, name="agent", daemon=True).start()
        return self

    def _run(self):
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self.session.run())
        except RuntimeError:
            pass        # loop stopped by quit()

    def _start_voice(self):
        from . import voice
        if self.cfg.protocol == "realtime":
            self.mic = voice.Mic(24000, lambda pcm: self._call("audio", pcm))
            return
        import numpy as np
        rec = voice.Recognizer(voice.ensure_model(lambda t: self.emit("caption", text=t)), self.heard, self.phrase,
                               self.complete, self.speech_began)
        self.mic = voice.Mic(16000, lambda pcm: rec.feed(np.frombuffer(pcm, np.int16).astype(np.float32) / 32768))

    # --- what the recogniser hears, on the microphone's thread
    def speech_began(self):
        self.sent = 0
        if hasattr(self.session, "look_ahead") and not (self.speaker.speaking or self.asking_since):
            self._call("look_ahead")

    def heard(self, text: str):
        """Words so far, while the user is still talking. Every step but the last is finished."""
        from .spoken import correction, steps
        from .voice import STOP, plain, tidy
        self.heard_at = time.monotonic()
        if STOP.match(plain(text)):
            self._voice_stop()              # do not wait for the pause at the end of the phrase
        elif not self.speaker.speaking:     # otherwise it is probably hearing itself
            self.emit("partial", text=text)
            if not self.asking_since and hasattr(self.session, "add") and not correction(tidy(text)):
                for step in steps(tidy(text))[self.sent:-1]:
                    self.sent += 1
                    self._call("add", step)

    def complete(self, text: str) -> bool:
        """After the shortest of quiets: is this plainly all there is?"""
        from .voice import NO, STOP, YES, plain, tidy
        words = plain(text)
        if STOP.match(words) or (self.asking_since and (YES.match(words) or NO.match(words))):
            return True
        return hasattr(self.session, "complete") and self.session.complete(tidy(text))

    def phrase(self, text: str):
        from .spoken import steps
        from .voice import FILLER, NO, STOP, YES, plain, tidy
        words, sent, self.sent = plain(text), self.sent, 0
        self.heard_at = time.monotonic()
        if STOP.match(words):
            self._voice_stop()
        elif self.asking_since:
            # Only an answer given after the question was on screen counts.
            if self.heard_at - self.asking_since > 0.8 and (YES.match(words) or NO.match(words)):
                self.answer(bool(YES.match(words)))
                self.speaker.hush()
        elif self.speaker.speaking:
            pass
        elif sent:
            for step in steps(tidy(text))[sent:]:
                self._call("add", step)
        elif words and not FILLER.match(words) and not YES.match(words) and not NO.match(words):
            self.emit("partial", text=text)
            self.submit(tidy(text))

    def _voice_stop(self):
        now = time.monotonic()
        if now - self.stopped_at > 1.5:     # the same "stop" arrives twice: as it is said, and at the pause
            self.stopped_at = now
            self.speaker.hush()
            self.stop(keep_listening=True)

    def reply(self, text: str):
        if self.talk_back and self.mic and self.mic.on:
            self.speaker.say("Done." if text.startswith("Done:") else text)

    def _call(self, method, *args):
        self.loop.call_soon_threadsafe(getattr(self.session, method), *args)

    def submit(self, text: str):
        self._call("submit", text)

    def answer(self, allow: bool):
        self._call("answer", allow)

    def stop(self, keep_listening=False):
        self.speaker.hush()
        if self.session:
            self.keep_listening = keep_listening
            self._call("stop")

    def listen(self, on: bool):
        if on and self.talk_back:
            threading.Thread(target=self.speaker.warm, daemon=True).start()
        if not on:
            self.speaker.hush()
        if self.mic:
            self.mic.on = on
            self.heard_at = time.monotonic()
            if on:
                self.emit("listening")
        elif on:
            threading.Thread(target=self._first_listen, daemon=True).start()

    def _first_listen(self):
        """Voice is set up, and downloaded if need be, only once someone wants to talk."""
        try:
            self._start_voice()
            self.mic.on = True
            self.heard_at = time.monotonic()
            self.emit("listening")
        except Exception as e:
            self.emit("no_voice", text=str(e))

    def can_listen(self) -> bool:
        from .voice import available
        return bool(self.mic) or (self.cfg.protocol != "realtime" and available())

    def quit(self):
        self.listen(False)
        self.stop()
        self.guard.stop()
        self.screen.stop()
        if self.mic:
            self.mic.close()
        self.speaker.close()


def run_ui(cfg: Config, request: str = "", can_change_model: bool = False, brain=None) -> int:
    from PySide6.QtCore import QRectF, QTimer
    from PySide6.QtWidgets import QApplication

    from . import models
    from .ui import Bar, Bus, Overlay, can_overlay, screen_for

    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("Updraft")
    bus = Bus()
    engine = Engine(cfg, lambda kind, **d: bus.event.emit(kind, d), lambda: bus.event.emit("hotkey", {}), brain)
    engine.start()
    where = screen_for(engine.screen.monitor)
    layered = can_overlay()
    bar = Bar(where, engine.can_listen(), layered, can_change_model)
    overlay = Overlay(where) if layered else None
    if overlay:
        overlay.show()
    else:
        print("updraft: no compositor is running, so drawings are off and captions show in the bar.", file=sys.stderr)

    focused = threading.Event()
    app.focusChanged.connect(lambda _, now: focused.set() if now else focused.clear())
    engine.session.runner.bar_focused = focused.is_set

    def mask():
        g, b = where.geometry(), bar.body().toRect().translated(bar.pos())
        engine.screen.mask = tuple((v - o) / s for v, o, s in (
            (b.left() - 2, g.x(), g.width()), (b.top() - 2, g.y(), g.height()),
            (b.right() + 2, g.x(), g.width()), (b.bottom() + 2, g.y(), g.height())))

        if overlay:
            overlay.avoid = QRectF(b.translated(-g.topLeft()))
            overlay.update()

    def caption(text):
        bar.status(text)
        if overlay:
            overlay.say(text)

    engine.talk_back = engine.speaker.available() and bool(models.settings().get("speak", True))
    bar.speak_btn.setChecked(engine.talk_back)
    bar.can_speak = engine.speaker.available()

    def on_event(kind, d):
        a = d.get("action")
        if kind in ("say", "error"):
            engine.reply(a.text if a else d["text"])
        if kind == "busy":
            bar.set_busy(True)
            bar.status("Looking at your screen…")
        elif kind == "idle":
            bar.set_busy(False)
        elif kind == "stopped":
            engine.asking_since = 0.0
            if not getattr(engine, "keep_listening", False):
                bar.mic_btn.setChecked(False)
            bar.end_review()
            bar.set_busy(False)
            if overlay:
                overlay.clear()
            bar.status("Stopped. What next?")
        elif kind == "act":
            text = a.brief()
            bar.status("Practice run: would " + text if cfg.dry_run else text[0].upper() + text[1:], "work")
        elif kind == "say":
            if a.text:
                caption(a.text)
        elif kind == "error":
            bar.set_busy(False)
            caption(d["text"])
        elif kind in ("caption", "step"):
            caption(d["text"])
        elif kind == "partial":
            bar.status(d["text"], "listen", keep_end=True)
        elif kind in ("hearing", "listening"):
            bar.status("Listening. Say “stop” to stop me.", "listen")
        elif kind == "yield":
            bar.status("You have the mouse. I’ll wait.", "wait")
        elif kind == "no_voice":
            bar.mic_btn.setChecked(False)
            caption(d["text"])          # in full above the bar, which has room for only a few words
        elif kind == "draw" and overlay:
            overlay.draw(a)
        elif kind == "review":
            bar.ask(a.brief(), d["why"], d["seconds"])
            engine.reply(f"{a.brief()}. Is that all right?")       # without the words that would answer it
            engine.asking_since = time.monotonic()
        elif kind == "review_over":
            engine.asking_since = 0.0
            bar.end_review()
        elif kind == "release_focus":
            bar.release_focus()
        elif kind == "hotkey":
            if bar.busy or bar.mic_btn.isChecked():
                engine.stop()
            else:
                from .voice import have_model
                bar.raise_()
                if bar.has_mic and (engine.mic or have_model()):
                    bar.mic_btn.setChecked(True)        # and leave the keyboard with the app in use
                else:
                    bar.activateWindow()
                    bar.entry.setFocus()

    bus.event.connect(on_event)
    bar.submitted.connect(engine.submit)
    bar.answered.connect(engine.answer)
    bar.stop.connect(engine.stop)

    def listen(on):
        from . import voice
        if not on or engine.mic or voice.have_model():
            engine.listen(on)
            return
        bar.mic_btn.setChecked(False)

        def answer(yes):
            if yes:
                bar.mic_btn.blockSignals(True)
                bar.mic_btn.setChecked(True)
                bar.mic_btn.blockSignals(False)
                engine.listen(True)
        bar.confirm("Download speech recognition?", "57 MB, once. It understands English and runs on this computer, "
                    "so your voice stays here.", "Not now", "Download", answer)

    bar.mic.connect(listen)

    def speak(on):
        engine.talk_back = on
        models.remember(speak=on)
        if on:
            threading.Thread(target=engine.speaker.warm, daemon=True).start()
        else:
            engine.speaker.hush()

    bar.speak_btn.toggled.connect(speak)

    def quiet():
        if engine.mic and engine.mic.on and not bar.busy and time.monotonic() - engine.heard_at > QUIET_FOR:
            bar.mic_btn.setChecked(False)
            bar.status("I stopped listening, as it was quiet. What next?")

    hush = QTimer(bar, interval=5000, timeout=quiet)
    hush.start()
    bar.models.connect(lambda: app.exit(CHANGE_MODEL))
    bar.moved.connect(mask)
    bar.show()
    mask()
    app.setQuitOnLastWindowClosed(False)
    bar.closeEvent = lambda e: app.quit()
    if request:
        engine.submit(request)
    code = app.exec()
    bus.event.disconnect(on_event)
    engine.quit()
    for window in (bar, overlay):
        if window:
            window.hide()
            window.deleteLater()
    return code


def run_terminal(cfg: Config, request: str) -> int:
    """One request, no windows. Reviews are answered at the prompt."""
    over = threading.Event()
    failed = []
    engine = None

    def emit(kind, **d):
        a = d.get("action")
        if kind == "act":
            print("·", a.brief(), flush=True)
        elif kind == "say" and a.text:
            print(">", a.text, flush=True)
        elif kind in ("caption", "error"):
            print(">" if kind == "caption" else "error:", d["text"], flush=True)
            if kind == "error":
                failed.append(d["text"])
                over.set()
        elif kind == "yield":
            print("· paused: you are using the computer", flush=True)
        elif kind == "stopped":
            print("· stopped", flush=True)
            over.set()
        elif kind == "idle" and started.is_set():
            over.set()
        elif kind == "busy":
            started.set()
        elif kind == "review":
            def ask():
                try:
                    said = input(f"? {a.brief()}: {d['why']}. Allow? [y/N] ")
                except EOFError:
                    said = ""
                engine.answer(said.strip().lower() in ("y", "yes"))
            threading.Thread(target=ask, daemon=True).start()

    started = threading.Event()
    engine = Engine(cfg, emit).start()
    engine.submit(request)
    try:
        while not over.wait(0.2):
            pass
    except KeyboardInterrupt:
        failed.append("interrupted")
    engine.quit()
    return 1 if failed else 0
