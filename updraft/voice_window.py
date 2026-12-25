"""Who it listens to, what it is called, and whether it talks back."""
from __future__ import annotations

import threading

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QDialog, QHBoxLayout, QLabel, QLineEdit, QStackedLayout, QVBoxLayout, QWidget

from . import models
from .look import CLOUD, DUSK, HAZE, NAVY, SKY, Button, font
from .voice import Careful


def _label(text, size, color, bold=False) -> QLabel:
    label = QLabel(text, wordWrap=True)
    label.setFont(font(size, bold))
    label.setStyleSheet(f"color: {color};")
    return label


class Switch(QAbstractButton):
    def __init__(self, name: str):
        super().__init__()
        self.setCheckable(True)
        self.setAccessibleName(name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def sizeHint(self):
        return QSize(52, 30)

    minimumSizeHint = sizeHint

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        on = self.isChecked()
        p.setOpacity(1 if self.isEnabled() else 0.4)
        p.setPen(QPen(QColor(SKY if self.hasFocus() else NAVY if on else DUSK), 2.5 if self.hasFocus() else 1.5))
        p.setBrush(QColor(NAVY if on else CLOUD))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(CLOUD if on else DUSK))
        d = r.height() - 8
        p.drawEllipse(QRectF(r.right() - d - 4 if on else r.left() + 4, r.top() + 4, d, d))


class VoiceWindow(QDialog):
    LINES = ("{name}, open my email.", "{name}, find the letter I wrote last week.",
             "{name}, scroll down and read me the news.", "{name}, what a lovely day it is to be outside.")
    _heard = Signal(str, object)
    _learnt = Signal(str)
    _news = Signal(str)
    _hearing = Signal(str)

    def __init__(self, engine, start_listening):
        super().__init__(None, Qt.WindowType.WindowCloseButtonHint | Qt.WindowType.WindowTitleHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.engine, self.start_listening = engine, start_listening
        self.setWindowTitle("Updraft voice")
        self.setFixedWidth(540)
        self.setStyleSheet(f"QDialog {{ background: {HAZE}; }}")
        self.pages = QStackedLayout(self)
        self.pages.addWidget(self._choices())
        self.pages.addWidget(self._teaching())
        self._heard.connect(self._on_phrase)
        self._learnt.connect(self._on_learnt)
        self._news.connect(lambda text: (self.hint if self.pages.currentIndex() else self.better_hint).setText(text))
        self.refresh()

    def _choices(self) -> QWidget:
        page = QWidget()
        col = QVBoxLayout(page)
        col.setContentsMargins(28, 22, 28, 24)
        col.setSpacing(16)
        col.addWidget(_label("Voice", 24, NAVY, True))

        self.named = Switch("Only listen when I say its name")
        self.name = QLineEdit(maxLength=24)
        self.name.setAccessibleName("Its name")
        self.name.setFont(font(15))
        self.name.setFixedWidth(170)
        self.name.setStyleSheet(f"QLineEdit {{ background: {CLOUD}; color: {NAVY}; border: 1.5px solid {SKY}; border-radius: 10px; "
                                f"padding: 7px 12px; }} QLineEdit:focus {{ border-color: {NAVY}; }}")
        self.name_hint = _label("", 14, DUSK)
        col.addLayout(self._row(self.named, "Only listen when I say its name", self.name_hint, self.name))

        self.me = Switch("Only listen to my voice")
        self.me_hint = _label("", 14, DUSK)
        self.teach = Button("Teach it my voice")
        self.teach.clicked.connect(self._teach)
        col.addLayout(self._row(self.me, "Only listen to my voice", self.me_hint, self.teach))

        self.better = Switch("Understand me better")
        self.better_hint = _label("", 14, DUSK)
        col.addLayout(self._row(self.better, "Understand me better", self.better_hint))

        self.aloud = Switch("Read replies aloud")
        col.addLayout(self._row(self.aloud, "Read replies aloud", _label("With the voice built into Windows.", 14, DUSK)))
        col.addWidget(_label("“Stop” always works, from anyone, whatever you choose here.", 14, NAVY))

        self.named.toggled.connect(self._save)
        self.me.toggled.connect(self._save)
        self.aloud.toggled.connect(self._save)
        self.better.toggled.connect(self._hear_better)
        self._hearing.connect(self._on_hearing)
        self.name.editingFinished.connect(self._save)
        return page

    @staticmethod
    def _row(switch, title, hint, extra=None):
        row = QHBoxLayout()
        row.setSpacing(14)
        row.addWidget(switch, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(4)
        words.addWidget(_label(title, 16, NAVY, True))
        words.addWidget(hint)
        if extra:
            words.addSpacing(4)
            words.addWidget(extra, 0, Qt.AlignmentFlag.AlignLeft)
        row.addLayout(words, 1)
        return row

    def refresh(self):
        kept = models.settings()
        taught = self.engine.voiceprint.mine is not None
        for switch, on in ((self.named, kept.get("only_named")), (self.me, kept.get("only_me") and taught),
                           (self.aloud, self.engine.talk_back), (self.better, kept.get("hear_better"))):
            switch.blockSignals(True)
            switch.setChecked(bool(on))
            switch.blockSignals(False)
        self.aloud.setEnabled(self.engine.speaker.available())
        self.name.setText(kept.get("name") or "Updraft")
        self.me.setEnabled(taught)
        self.name_hint.setText(f"For example, “{self.name.text()}, open Notepad”. Pick a word you don’t say much, two syllables or more.")
        self.me_hint.setText("It ignores other people and the TV. Nearly always right, but not a lock." if taught else
                             "Read four short lines aloud, so it can tell you from other people. Needs a 40 MB download, once.")
        self.better_hint.setText("Goes over each phrase with a larger model, and makes about half the mistakes. "
                                 + ("Uses about 1 GB of memory." if Careful.here() else "480 MB download, and about 1 GB of memory."))
        self.teach.setText("Teach it again" if taught else "Teach it my voice")
        self.teach.updateGeometry()

    def _save(self, *_):
        name = " ".join(self.name.text().split()) or "Updraft"
        changes = {"only_named": self.named.isChecked(), "only_me": self.me.isChecked(), "speak": self.aloud.isChecked(), "name": name}
        if name != (models.settings().get("name") or "Updraft"):
            changes["heard_as"] = []            # those were for the old name
        models.remember(**changes)
        self.engine.talk_back = self.aloud.isChecked() and self.engine.speaker.available()
        if self.me.isChecked():
            threading.Thread(target=self._prepare, daemon=True).start()
        self.engine.set_attention()
        self.refresh()

    def _hear_better(self, on: bool):
        models.remember(hear_better=on)
        self.better_hint.setText("Getting it ready…" if on else "Off.")

        def work():
            try:
                if on and not Careful.here():
                    Careful(self._news.emit)
                self.engine.set_hearing()
                self._hearing.emit("")
            except Exception as e:
                models.remember(hear_better=False)
                self._hearing.emit(str(e))
        threading.Thread(target=work, daemon=True).start()

    def _on_hearing(self, problem: str):
        self.refresh()
        if problem:
            self.better_hint.setText(problem)

    def _prepare(self):
        try:
            self.engine.voiceprint.prepare()
        except Exception:
            pass            # it says so when next needed

    # --- teaching
    def _teaching(self) -> QWidget:
        page = QWidget()
        col = QVBoxLayout(page)
        col.setContentsMargins(28, 22, 28, 24)
        col.setSpacing(12)
        self.count = _label("", 15, DUSK)
        self.line = _label("", 26, NAVY, True)
        self.line.setMinimumHeight(110)
        self.line.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.hint = _label("", 14, DUSK)
        self.hint.setMinimumHeight(40)
        cancel = Button("Cancel")
        cancel.clicked.connect(self._back)
        col.addWidget(self.count)
        col.addWidget(self.line)
        col.addWidget(self.hint)
        col.addStretch()
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(cancel)
        col.addLayout(row)
        return page

    def _teach(self):
        from .voice import have_model
        if not have_model():
            self.me_hint.setText("Press the microphone in the bar first, so it can set up speech recognition.")
            return
        self._save()
        self.sounds, self.misheard = [], []
        self.pages.setCurrentIndex(1)
        self.engine.learning = lambda text, sound: self._heard.emit(text, sound)
        self._show_line()
        self.start_listening()

        def prepare():
            try:
                self.engine.voiceprint.prepare(self._news.emit)
                self._news.emit("Speak the way you normally would.")
            except Exception as e:
                self._learnt.emit(str(e))
        threading.Thread(target=prepare, daemon=True).start()

    def _show_line(self):
        n = len(self.sounds)
        self.count.setText(f"Read this aloud, {n + 1} of {len(self.LINES)}")
        self.line.setText(self.LINES[n].format(name=self.name.text()))

    def _on_phrase(self, text: str, sound):
        if self.pages.currentIndex() != 1 or len(self.sounds) >= len(self.LINES):
            return
        if len(sound) < 1.2 * 16000 or len(text.split()) < 3:
            self.hint.setText("I didn’t catch all of that. Please read the line again.")
            return
        # How the name comes out when this person says it, in case that is not how it is spelt.
        size = len(self.name.text().split())
        self.misheard.append(" ".join(text.replace(",", " ").split()[:size]))
        self.sounds.append(sound)
        if len(self.sounds) < len(self.LINES):
            self.hint.setText("Got it.")
            self._show_line()
            return
        self.engine.learning = lambda *_: None          # nothing said now is a request
        self.count.setText("")
        self.line.setText("One moment…")

        def learn():
            try:
                self.engine.voiceprint.learn(self.sounds)
                self._learnt.emit("")
            except Exception as e:
                self._learnt.emit(str(e))
        threading.Thread(target=learn, daemon=True).start()

    def _on_learnt(self, problem: str):
        if not problem:
            from .attention import address
            name = self.name.text()
            seen = {m for m in self.misheard if len(m) > 3 and self.misheard.count(m) > 1 and address(m, [name]) is None}
            models.remember(only_me=True, heard_as=sorted(seen))
        self._back()
        if problem:
            self.me_hint.setText(problem)

    def _back(self):
        self.engine.learning = None
        self.engine.set_attention()
        self.pages.setCurrentIndex(0)
        self.refresh()

    def closeEvent(self, e):
        self._save()
        if self.pages.currentIndex():
            self._back()
        super().closeEvent(e)
