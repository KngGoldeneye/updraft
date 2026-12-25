"""First run. The download is drawn as a climb: the ribbon is the trail, the horizon falls away."""
from __future__ import annotations

import math
import threading
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractButton, QButtonGroup, QDialog, QHBoxLayout, QLabel, QLineEdit, QStackedLayout, QVBoxLayout, QWidget

from . import models
from .look import CLOUD, DUSK, HAZE, NAVY, RIBBON, SKY, Button, calm, font, paint_ribbon


class Climb(QWidget):
    def __init__(self):
        super().__init__()
        self.part, self.shown, self.phase, self.live = 0.0, 0.0, 0.0, True
        self.at = time.monotonic()
        self.still = calm()
        self.timer = QTimer(self, interval=33, timeout=self._tick)
        self.timer.start()

    def _tick(self):
        now = time.monotonic()
        dt, self.at = min(0.1, now - self.at), now
        self.shown += (self.part - self.shown) * (1 - math.exp(-3 * dt))
        if self.live and not self.still:
            self.phase += 4.5 * dt
        self.update()

    def _path(self, t: float) -> QPointF:
        """Where the glider is after `t` of the climb: level at first, then steadily up."""
        w, h = self.width(), self.height()
        rise = t * t * (3 - 2 * t) * 0.55 + t * 0.45
        return QPointF(w * (0.13 + 0.76 * t), h * (0.80 - 0.60 * rise))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h, t = self.width(), self.height(), self.shown
        sky = QLinearGradient(0, 0, 0, h)
        sky.setColorAt(0, QColor("#5fa9da"))
        sky.setColorAt(0.75, QColor("#b9dcf1"))
        sky.setColorAt(1, QColor(HAZE))
        p.fillRect(self.rect(), sky)
        # Ridges sink as you climb, the near one faster.
        p.setPen(Qt.PenStyle.NoPen)
        for base, sink, size, color, seed in ((0.80, 0.10, 20, "#9cc3dc", 0.4), (0.89, 0.22, 26, "#6f9dbd", 2.1)):
            hill = QPainterPath(QPointF(0, h))
            for i in range(61):
                x = i / 60
                y = base + sink * t + (math.sin(x * 7 + seed) + 0.5 * math.sin(x * 17 + seed * 3)) * size / h / 2
                hill.lineTo(x * w, y * h)
            hill.lineTo(w, h)
            hill.closeSubpath()
            p.setBrush(QColor(color))
            p.drawPath(hill)

        n = 60
        trail = []
        for i in range(n + 1):
            k = i / n
            q = self._path(t * (1 - k))
            sway = math.sin(self.phase - k * 9) * 5 * min(1, k * 3) * (1 - k * 0.6)
            trail.append(q + QPointF(-k * 46 * (1 - t), sway + k * 10 * (1 - t)))
        paint_ribbon(p, trail, 10, CLOUD, 0.35)
        paint_ribbon(p, trail, 6, tail=0.25)

        here, ahead = self._path(t), self._path(min(1, t + 0.02))
        lean = math.degrees(math.atan2(ahead.y() - here.y(), ahead.x() - here.x())) if t < 0.98 else -14
        p.translate(here)
        p.rotate(lean)
        p.setBrush(QColor(CLOUD))
        for wing in ([(4, 0), (-3, -34), (-9, -34), (-8, 0)], [(4, 0), (-3, 26), (-9, 26), (-8, 0)]):
            shape = QPainterPath(QPointF(*wing[0]))
            for q in wing[1:]:
                shape.lineTo(QPointF(*q))
            p.setBrush(QColor(CLOUD if wing[1][1] < 0 else "#d3e6f3"))
            p.drawPath(shape)
        body = QPainterPath(QPointF(24, 0))
        body.cubicTo(18, -6, 2, -5.5, -28, -1.5)
        body.lineTo(-28, 1.5)
        body.cubicTo(2, 5.5, 18, 5, 24, 0)
        p.setBrush(QColor(CLOUD))
        p.drawPath(body)
        p.setBrush(QColor(NAVY))
        p.drawEllipse(QRectF(9, -3.6, 9, 4.4))
        p.setBrush(QColor(CLOUD))
        p.drawPolygon([QPointF(-28, 1), QPointF(-34, -10), QPointF(-29, -10), QPointF(-21, -1)])


def gigabytes(size: int) -> str:
    return f"{size / 1e9:.1f} GB"


class Choice(QAbstractButton):
    """One model: what it is like, and what it costs in space."""

    def __init__(self, model: models.Model):
        super().__init__()
        self.model = model
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(76)
        self.setAccessibleName(f"{model.name}: {model.about}")
        self.here = models.have(model)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        on = self.isChecked()
        p.setPen(QPen(QColor(NAVY if on else SKY), 2 if on else 1.2))
        p.setBrush(QColor(CLOUD if on or self.underMouse() else HAZE))
        p.drawRoundedRect(r, 16, 16)
        if self.hasFocus():
            p.setPen(QPen(QColor(SKY), 3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r.adjusted(-0.5, -0.5, 0.5, 0.5), 16, 16)
        if on:      # the ribbon, tied to the one you picked
            paint_ribbon(p, [QPointF(20 + i * 1.1, 27 + math.sin(i / 4.2) * 3.5 - i * 0.25) for i in range(24)], 6)
        p.setPen(QColor(NAVY))
        p.setFont(font(17, bold=True))
        p.drawText(QRectF(60, 11, 200, 26), Qt.AlignmentFlag.AlignVCenter, self.model.name)
        if self.model == models.ONLINE:
            side = "Ready" if self.here else "No download"
        else:
            side = "On this computer" if self.here else gigabytes(models.to_download(self.model)) + " download"
        p.setFont(font(14, bold=self.here))
        p.drawText(r.adjusted(0, 11, -18, 0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop, side)
        p.setPen(QColor(DUSK))
        p.setFont(font(14))
        p.drawText(QRectF(60, 38, r.width() - 76, 26), Qt.AlignmentFlag.AlignVCenter, self.model.about)

    def enterEvent(self, _):
        self.update()

    def leaveEvent(self, _):
        self.update()


def _label(text, size, color, bold=False) -> QLabel:
    label = QLabel(text, wordWrap=True)
    label.setFont(font(size, bold))
    label.setStyleSheet(f"color: {color};")
    return label


class SetupWindow(QDialog):
    picked = Signal(object)
    _checked = Signal(str, str)

    def __init__(self):
        super().__init__(None, Qt.WindowType.WindowCloseButtonHint | Qt.WindowType.WindowTitleHint)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setWindowTitle("Updraft")
        self.setFixedWidth(560)
        self.setStyleSheet(f"QDialog {{ background: {HAZE}; }}")
        self.model = models.suggested()
        self.climb = Climb()
        self.below = below = QWidget()
        self.pages = QStackedLayout(below)
        self.pages.addWidget(self._choices())
        self.pages.addWidget(self._progress())
        self.pages.addWidget(self._key())
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        col.addWidget(self.climb)
        col.addWidget(below)
        self._turn_to(0)
        self.setFocus()          # no ring on a button until someone uses Tab

    def _turn_to(self, number: int):
        """Both pages share one window size; the sky takes whatever the words leave."""
        tall = [self.pages.widget(i).sizeHint().height() for i in range(3)]
        self.pages.setCurrentIndex(number)
        self.below.setFixedHeight(tall[number])
        self.climb.setFixedHeight(150 + tall[0] - tall[number])

    # --- choosing
    def _choices(self) -> QWidget:
        page = QWidget()
        words = QVBoxLayout(page)
        words.setContentsMargins(28, 20, 28, 24)
        words.setSpacing(8)
        words.addWidget(_label("Choose your AI model", 24, NAVY, True))
        words.addWidget(_label("All of them are free. You can switch at any time.", 14, DUSK))
        words.addSpacing(4)
        self.group = QButtonGroup(self)
        self.rows = []
        for model in models.choices():
            row = Choice(model)
            self.rows.append(row)
            self.group.addButton(row)
            words.addWidget(row)
            row.toggled.connect(self._update)
        self.note = _label("", 13, DUSK)
        self.note.setMinimumHeight(40)
        self.note.setAlignment(Qt.AlignmentFlag.AlignTop)
        words.addWidget(self.note)
        line = QHBoxLayout()
        line.setSpacing(8)
        self.remove = Button("")
        self.remove.clicked.connect(self._remove)
        self.start = Button("Download", kind="fill")
        self.start.clicked.connect(self._go)
        line.addWidget(self.remove)
        line.addStretch()
        line.addWidget(self.start)
        words.addLayout(line)
        return page

    def pick(self, model: models.Model):
        self._turn_to(0)
        next(r for r in self.rows if r.model == model).setChecked(True)
        self._update()

    def selected(self) -> models.Model:
        return next((r.model for r in self.rows if r.isChecked()), models.suggested())

    def _go(self):
        model = self.selected()
        if model == models.ONLINE and not models.have(model):
            self._turn_to(2)
            self.key.setFocus()
        else:
            self.picked.emit(model)

    def _update(self, *_):
        for row in self.rows:
            row.here = models.have(row.model)
            row.update()
        model, need = self.selected(), models.to_download(self.selected())
        if model == models.ONLINE:
            ready = models.have(model)
            self.start.setText("Start" if ready else "Set up")
            self.start.setEnabled(True)
            self.start.updateGeometry()
            self.note.setText("Sends the words in the window you are using to Groq. Groq does not keep them by default, and may not "
                              "train on them. 100 free requests a day.")
            self.remove.setVisible(ready)
            self.remove.setText("Forget my key")
            self.remove.setToolTip("")
            self.remove.updateGeometry()
            return
        self.start.setText("Start" if models.have(model) else "Download and start")
        self.start.updateGeometry()
        free, memory = models.free_space(), models.total_memory()
        text = f"{gigabytes(free)} free on this computer."
        if memory and memory < model.memory + 2:
            text = f"This computer has {memory:.0f} GB of memory. {model.name} needs about {model.memory:.0f} GB, so it may be slow."
        if free < need + 500_000_000:
            text = f"Not enough space: {model.name} needs {gigabytes(need + 500_000_000)} and {gigabytes(free)} is free."
        self.note.setText(text)
        self.start.setEnabled(free >= need + 500_000_000)
        spare = self._spare()
        self.remove.setVisible(bool(spare))
        self.remove.setText(f"Free up {gigabytes(spare[1])}" if spare else "")
        self.remove.setToolTip(f"Delete {spare[0]}" if spare else "")
        self.remove.updateGeometry()

    def _spare(self) -> tuple[str, int] | None:
        """Something downloaded that the choice above does not need."""
        if old := models.old_files():
            return "the model from version 0.2, which is no longer used", sum(f.stat().st_size for f in old)
        for model in models.MODELS.values():
            if model != self.selected() and models.have(model):
                return f"the {model.name} model", model.size
        return None

    def _remove(self):
        if self.selected() == models.ONLINE:
            from .online import forget_key
            forget_key()
        elif old := models.old_files():
            for f in old:
                f.unlink(missing_ok=True)
        else:
            for model in models.MODELS.values():
                if model != self.selected() and models.have(model):
                    models.remove(model)
        self._update()

    # --- the key for the online model
    def _key(self) -> QWidget:
        from .online import KEY_PAGE
        page = QWidget()
        words = QVBoxLayout(page)
        words.setContentsMargins(28, 20, 28, 24)
        words.setSpacing(8)
        words.addWidget(_label("Get your free key", 24, NAVY, True))
        for n, text in enumerate(("Open Groq and sign up. It is free, and asks for no card.",
                                  "Press Create API Key, give it any name, and copy it.",
                                  "Paste it here. Only your Windows account can read it."), 1):
            words.addWidget(_label(f"{n}.  {text}", 14, NAVY))
        words.addSpacing(4)
        self.key = QLineEdit(placeholderText="gsk_…")
        self.key.setAccessibleName("Groq key")
        self.key.setFont(font(15))
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setStyleSheet(f"QLineEdit {{ background: {CLOUD}; color: {NAVY}; border: 1.5px solid {SKY}; border-radius: 12px; "
                               f"padding: 10px 14px; placeholder-text-color: {DUSK}; }} QLineEdit:focus {{ border-color: {NAVY}; }}")
        self.key.textChanged.connect(lambda t: (self.use.setEnabled(bool(t.strip())), self.wrong.setText("")))
        self.key.returnPressed.connect(self._check)
        words.addWidget(self.key)
        self.wrong = _label("", 13, RIBBON)
        self.wrong.setMinimumHeight(20)
        words.addWidget(self.wrong)
        line = QHBoxLayout()
        line.setSpacing(8)
        back, site = Button("Back"), Button("Open Groq")
        back.clicked.connect(lambda: self.pick(models.ONLINE))
        site.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(KEY_PAGE)))
        self.use = Button("Check and start", kind="fill")
        self.use.setEnabled(False)
        self.use.clicked.connect(self._check)
        line.addWidget(back)
        line.addStretch()
        line.addWidget(site)
        line.addWidget(self.use)
        words.addLayout(line)
        self._checked.connect(self._result)
        return page

    def _check(self):
        from .online import check_key
        key = self.key.text().strip()
        if not key or not self.use.isEnabled():
            return
        self.use.setEnabled(False)
        self.wrong.setText("")
        self.use.setText("Checking…")
        threading.Thread(target=lambda: self._checked.emit(key, check_key(key)), daemon=True).start()

    def _result(self, key: str, problem: str):
        from .online import save_key
        self.use.setText("Check and start")
        self.use.setEnabled(True)
        if problem:
            self.wrong.setText(problem)
            return
        save_key(key)
        self.key.clear()
        self.picked.emit(models.ONLINE)

    # --- working
    def _progress(self) -> QWidget:
        page = QWidget()
        words = QVBoxLayout(page)
        words.setContentsMargins(28, 22, 28, 24)
        words.setSpacing(6)
        self.title = _label("Getting ready", 24, NAVY, True)
        self.amount = _label("", 15, NAVY)
        self.amount.setWordWrap(False)
        self.detail = _label("", 14, DUSK)
        self.detail.setMinimumHeight(40)
        self.detail.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.again, self.other = Button("Try again", kind="fill"), Button("Choose another")
        self.cancel = Button("Cancel")
        self.cancel.clicked.connect(self.reject)
        self.again.clicked.connect(lambda: self.picked.emit(self.model))
        self.other.clicked.connect(lambda: self.pick(self.model))
        top = QHBoxLayout()
        top.addWidget(self.title, 1)
        top.addWidget(self.amount, 0, Qt.AlignmentFlag.AlignBottom)
        words.addLayout(top)
        words.addWidget(self.detail)
        words.addStretch()
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch()
        for b in (self.cancel, self.other, self.again):
            row.addWidget(b)
        words.addLayout(row)
        return page

    def work_on(self, model: models.Model):
        self.model = model
        self.climb.part, self.climb.live = 0.0, True
        self.again.hide()
        self.other.hide()
        self.cancel.show()
        self._turn_to(1)

    def say(self, title: str, detail: str):
        self.title.setText(title)
        if title.startswith("Starting"):
            self.climb.part = 1.0          # everything is here; the glider has arrived
        self.detail.setText(detail)

    def progress(self, thousandths: int):
        """-1 means at work on something that cannot be measured."""
        if thousandths < 0:
            self.amount.setText("")
            return
        self.climb.part = thousandths / 1000
        self.amount.setText(f"{self.climb.part * self.model.size / 1e9:.1f} of {gigabytes(self.model.size)}")

    def failed(self, text: str):
        self.say("Setup stopped", text)
        self.amount.setText("")
        self.climb.live = False
        self.again.show()
        self.other.show()
        self.cancel.hide()
