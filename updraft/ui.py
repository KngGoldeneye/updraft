"""The control bar, and the see-through layer the agent draws on."""
from __future__ import annotations

import math
import sys
import time

from PySide6.QtCore import QObject, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QMenu, QVBoxLayout, QWidget

from .look import CLOUD, DUSK, HAZE, NAVY, RIBBON, SKY, Button, Ribbon, calm, font, paint_ribbon

TOP = (Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)


class Bus(QObject):
    """Carries events from the agent's thread to the UI thread."""
    event = Signal(str, dict)


def can_overlay() -> bool:
    """A see-through window needs a compositor; without one on X11 it would hide the desktop."""
    if QGuiApplication.platformName() != "xcb":
        return QGuiApplication.platformName() in ("windows", "cocoa")
    try:
        from Xlib import display
        d = display.Display()
        try:
            return bool(d.get_selection_owner(d.intern_atom("_NET_WM_CM_S0")))
        finally:
            d.close()
    except Exception:
        return False


def screen_for(monitor: dict):
    """The Qt screen showing the captured monitor."""
    screens = QGuiApplication.screens()
    for s in screens:
        g, r = s.geometry(), s.devicePixelRatio()
        if (g.x(), g.y()) == (monitor["left"], monitor["top"]) or \
           (round(g.x() * r), round(g.y() * r)) == (monitor["left"], monitor["top"]):
            return s
    return screens[0]


DRAW_TIME = 0.32      # seconds for a mark to be drawn on


class Overlay(QWidget):
    def __init__(self, screen):
        super().__init__(None, TOP | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.WindowDoesNotAcceptFocus
                         | (Qt.WindowType.X11BypassWindowManagerHint if sys.platform.startswith("linux") else Qt.WindowType.Widget))
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setGeometry(screen.geometry())
        self.marks: list = []                 # (action, when it was drawn)
        self.avoid: QRectF | None = None      # where the control bar is
        self.caption, self.fg, self.bg = "", QColor(NAVY), QColor(CLOUD)
        self.fade = QTimer(self, singleShot=True, timeout=lambda: self.say(""))
        self.pen = QTimer(self, interval=16, timeout=self._draw_on)

    def say(self, text: str):
        self.caption = text
        self.fade.start(3000 + 60 * len(text))
        self.update()

    def clear(self):
        self.marks.clear()
        self.say("")

    def draw(self, a):
        if a.kind == "clear":
            self.marks.clear()
        elif a.kind == "style":
            for name, attr in (("color", "fg"), ("background", "bg")):
                value = getattr(a, name)
                if value and (c := QColor(value)).isValid():
                    setattr(self, attr, c)
        else:
            self.marks = [*self.marks, (a, 0.0 if calm() else time.monotonic())][-20:]
            self.pen.start()
        self.update()

    def _draw_on(self):
        self.update()
        if not self.marks or time.monotonic() - self.marks[-1][1] > DRAW_TIME:
            self.pen.stop()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        for a, began in self.marks:
            t = min(1.0, (time.monotonic() - began) / DRAW_TIME)
            label = self._mark(p, a, 1 - (1 - t) ** 3, w, h)
            if a.text and t == 1:
                self._tag(p, a.text, label, 15, w, h)
        if self.caption:
            self._tag(p, self.caption, QPointF(w / 2, h * 0.80), 19, w, h, self.avoid)

    def _mark(self, p, a, t, w, h) -> QPointF:
        at = QPointF(a.x * w, a.y * h)
        if a.kind == "circle":
            # One stroke of the ribbon, passing its own start the way a hand-drawn ring does.
            r = max(16, (a.r or 0.025) * w)
            turn = lambda i: math.radians(-70 + 392 * t * i / 72)
            ring = [at + QPointF(math.cos(turn(i)) * r * (1 + 0.045 * i / 72), math.sin(turn(i)) * r * (0.97 + 0.045 * i / 72))
                    for i in range(73)]
            self._strand(p, ring, 6)
            return at + QPointF(0, r + 14)
        to = QPointF(a.x2 * w, a.y2 * h)
        if a.kind == "box":
            box = QRectF(at, to).normalized()
            path = QPainterPath()
            path.addRoundedRect(box, 9, 9)
            for color, width in ((CLOUD, 9), (RIBBON, 4.5)):
                p.setPen(QPen(QColor(color), width))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setOpacity(t)
                p.drawPath(path)
            p.setOpacity(1)
            return QPointF(box.center().x(), box.bottom() + 14)
        # An arrow: the strand bows as it goes, and lands on its point.
        d = to - at
        size = math.hypot(d.x(), d.y()) or 1
        bow = QPointF(-d.y(), d.x()) * (0.16 if d.x() < 0 else -0.16)
        mid = (at + to) / 2 + bow
        curve = lambda k: at * (1 - k) ** 2 + mid * 2 * k * (1 - k) + to * k * k
        end = t * max(0.0, 1 - 16 / size)
        line = [curve(end * i / 40) for i in range(41)]
        aim = curve(min(1, end + 16 / size)) - line[-1]
        angle = math.atan2(aim.y(), aim.x())
        tip = line[-1] + QPointF(math.cos(angle), math.sin(angle)) * 16
        head = QPainterPath(tip)
        for spread in (2.62, -2.62):
            head.lineTo(tip + QPointF(math.cos(angle + spread), math.sin(angle + spread)) * 24)
        head.closeSubpath()
        p.setBrush(QColor(CLOUD))
        p.setPen(QPen(QColor(CLOUD), 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPath(head)
        self._strand(p, line[::-1], 6, 0.4)
        p.setBrush(QColor(RIBBON))
        p.setPen(QPen(QColor(RIBBON), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPath(head)
        return at + QPointF(0, 14 if to.y() < at.y() else -44)

    @staticmethod
    def _strand(p, points, width, tail=0.45):
        paint_ribbon(p, points, width + 5, CLOUD, tail + 0.25)     # a pale edge keeps it visible on anything
        paint_ribbon(p, points, width, RIBBON, tail)

    def _tag(self, p, text, top, size, w, h, avoid=None):
        p.setFont(font(size))
        p.setPen(self.fg)       # Qt measures text as empty without a pen
        flags = int(Qt.AlignmentFlag.AlignCenter) | int(Qt.TextFlag.TextWordWrap)
        r = p.boundingRect(QRectF(0, 0, min(w * 0.6, 760), 400), flags, text).adjusted(-size, -size * 0.6, size, size * 0.6)
        r.moveTo(min(max(8, top.x() - r.width() / 2), w - r.width() - 8), min(max(8, top.y()), h - r.height() - 8))
        if avoid and r.intersects(avoid):
            above = avoid.top() - 10 - r.height()
            r.moveTop(above if above > 8 else avoid.bottom() + 10)
        round_ = min(20, r.height() / 2)
        _shadow(p, r, round_, 6)
        p.setBrush(self.bg)
        p.drawRoundedRect(r, round_, round_)
        p.setPen(self.fg)
        p.drawText(r, flags, text)


def _shadow(p, r: QRectF, radius: float, spread: int):
    """Navy, not grey: the colour a pale thing casts under a clear sky."""
    p.setPen(Qt.PenStyle.NoPen)
    for i in range(spread, 0, -1):
        c = QColor(NAVY)
        c.setAlpha(int(17 * (1 - i / (spread + 1)) ** 1.6) + 1)
        p.setBrush(c)
        p.drawRoundedRect(r.adjusted(-i, -i + 2, i, i + 2), radius + i, radius + i)


class Bar(QWidget):
    """Always on top. The agent cannot see it (it is masked out of the capture) or click it."""
    submitted = Signal(str)
    answered = Signal(bool)
    stop = Signal()
    mic = Signal(bool)
    moved = Signal()
    models = Signal()
    voice = Signal()
    EDGE = 14            # room for the shadow
    PROMPT = "What should I do?"

    def __init__(self, screen, has_mic: bool, see_through: bool = True, can_change_model: bool = False):
        super().__init__(None, TOP)
        self.see_through = see_through
        self.setWindowTitle("Updraft")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        if see_through:
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedWidth(620 + 2 * self.EDGE)
        self.busy, self._asking = False, False

        self.ribbon = Ribbon()
        self.entry = QLineEdit(placeholderText=self.PROMPT)
        self.entry.setAccessibleName("Request")
        self.entry.setFont(font(16))
        self.entry.setFrame(False)
        self.entry.setStyleSheet(f"background: transparent; color: {NAVY}; selection-background-color: {NAVY}; selection-color: {CLOUD};"
                                 f"placeholder-text-color: {DUSK};")
        self.entry.returnPressed.connect(self._submit)
        self.entry.textChanged.connect(self._refresh)
        self.go = self._button("", self._submit, kind="fill", icon="go", tip="Start")
        self.stop_btn = self._button("Stop", self.stop.emit, kind="fill", icon="stop", tip="Stop (or press Esc twice)", color=RIBBON)
        self.mic_btn = self._button("", None, kind="bare", icon="mic", tip="Listen")
        self.mic_btn.setCheckable(True)
        self.mic_btn.setVisible(has_mic)
        self.has_mic = has_mic
        self.mic_btn.toggled.connect(self._mic)
        self.more_btn = self._button("", self._menu, kind="bare", icon="models", tip="Settings", color=DUSK)
        self.can_change_model = can_change_model
        self.more_btn.setVisible(can_change_model or has_mic)
        close = self._button("", self.close, kind="bare", icon="close", tip="Quit Updraft", color=DUSK)

        row = QHBoxLayout()
        row.setSpacing(6)
        for item in (self.ribbon, self.entry, self.mic_btn, self.go, self.stop_btn, self.more_btn, close):
            row.addWidget(item)

        self.review = QWidget()
        self.what = QLabel(wordWrap=True)
        self.what.setFont(font(19, bold=True))
        self.what.setStyleSheet(f"color: {NAVY};")
        self.why = QLabel(wordWrap=True)
        self.why.setFont(font(14))
        self.why.setStyleSheet(f"color: {DUSK};")
        words = QVBoxLayout()
        words.setSpacing(4)
        words.addWidget(self.what)
        words.addWidget(self.why)
        self.deny = self._button("Don’t", lambda: self._answer(False))
        self.allow = self._button("Allow", lambda: self._answer(True), kind="fill")
        rr = QHBoxLayout(self.review)
        rr.setContentsMargins(16, 8, 8, 20)
        rr.setSpacing(8)
        rr.addLayout(words, 1)
        rr.addWidget(self.deny, 0, Qt.AlignmentFlag.AlignVCenter)
        rr.addWidget(self.allow, 0, Qt.AlignmentFlag.AlignVCenter)
        self.review.hide()

        box = QVBoxLayout(self)
        e = self.EDGE
        box.setContentsMargins(e + 10, e + 8, e + 10, e + 8)
        box.setSpacing(0)
        box.addWidget(self.review)
        box.addLayout(row)

        self.countdown = QTimer(self, interval=1000, timeout=self._tick)
        self._left, self._grab, self._where, self._then = 0, None, screen, None
        self._refresh()
        self.adjustSize()
        g = screen.availableGeometry()
        self.move(g.center().x() - self.width() // 2, g.bottom() - self.height() - 10)

    def _button(self, text, action, **look):
        b = Button(text, **look)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)     # keys the agent types can never press these
        if action:
            b.clicked.connect(lambda *_: action())
        return b

    def _menu(self):
        menu = QMenu(self)
        menu.setFont(font(15))
        menu.setStyleSheet(f"QMenu {{ background: {CLOUD}; color: {NAVY}; border: 1px solid {SKY}; padding: 6px; }}"
                           f"QMenu::item {{ padding: 9px 26px 9px 16px; }} QMenu::item:selected {{ background: {HAZE}; }}")
        if self.can_change_model:
            menu.addAction("AI model…", self.models.emit)
        if self.has_mic:
            menu.addAction("Voice…", self.voice.emit)
        size = menu.sizeHint()
        menu.popup(self.more_btn.mapToGlobal(QPoint(self.more_btn.width() - size.width(), -size.height() - 6)))

    # --- what it shows
    def status(self, text: str, state: str = "", keep_end=False):
        """Shown in the empty text field, so there is one place to look and to type."""
        self.setToolTip(text)
        space = max(120, self.entry.width() - 12)
        self.entry.setPlaceholderText(self.entry.fontMetrics().elidedText(
            text, Qt.TextElideMode.ElideLeft if keep_end else Qt.TextElideMode.ElideRight, space))
        if state and not self._asking:
            self.ribbon.set(state)

    def set_busy(self, busy: bool):
        self.busy = busy
        if not self._asking:
            self.ribbon.set("work" if busy else "listen" if self.mic_btn.isChecked() else "idle")
        self._refresh()

    def _refresh(self):
        typing = bool(self.entry.text().strip())
        self.stop_btn.setVisible(self.busy and not typing)
        listening = self.mic_btn.isChecked()
        self.go.setVisible(typing or not (self.busy or listening))
        self.go.setEnabled(typing)

    def _mic(self, on: bool):
        tip = "Stop listening" if on else "Listen"
        self.mic_btn.setToolTip(tip)
        self.mic_btn.setAccessibleName(tip)
        self._refresh()
        self.layout().activate()        # so the text below is fitted to the room there now is
        if not self.busy:
            self.status("Getting ready to listen…" if on else self.PROMPT, "listen" if on else "idle")
        self.mic.emit(on)

    def _submit(self):
        text = self.entry.text().strip()
        self.entry.clear()
        if text:
            self.release_focus()
            self.submitted.emit(text)

    def _answer(self, allow):
        then, self._then = self._then, None
        self.end_review()
        self.release_focus()
        if then:
            then(allow)
        else:
            self.answered.emit(allow)

    def confirm(self, title, detail, no, yes, then):
        """A question of the app's own, rather than about something the agent wants to do."""
        self._then = then
        self.deny.setText(no)
        self.allow.setText(yes)
        self._show_question(title, detail)
        self.status("Waiting for your answer")

    def release_focus(self):
        """Hand the keyboard back to the app the user was in."""
        if self.isActiveWindow():
            self.entry.clearFocus()
            self.hide()
            self.show()

    def ask(self, what, why, seconds):
        self._then = None
        self.deny.setText("Don’t")
        self.allow.setText("Allow")
        self._why = why[0].upper() + why[1:]
        self._left = int(seconds)
        self._show_question(what[0].upper() + what[1:] + "?", "")
        self._tick()
        self.status("Waiting for your answer")
        self._refit()
        self.countdown.start()

    def _show_question(self, title, detail):
        self.what.setText(_esc(title))
        self.why.setText(_esc(detail))
        for b in (self.deny, self.allow):
            b.updateGeometry()
        self.review.show()
        self.ribbon.set("ask")
        self._asking = True
        self._refit()

    def _tick(self):
        self.why.setText(f"{_esc(self._why)}.<br>No answer in {max(0, self._left)} seconds means no.")
        self._left -= 1

    def end_review(self):
        self.countdown.stop()
        if self._asking:
            self._asking = False
            self.review.hide()
            self.set_busy(self.busy)
            QTimer.singleShot(0, self._refit)

    # --- window
    def body(self) -> QRectF:
        return QRectF(self.rect()).adjusted(self.EDGE, self.EDGE, -self.EDGE, -self.EDGE)

    def _refit(self):
        """Resize from the bottom edge, so the bar never grows off the screen."""
        bottom = self.geometry().bottom()
        self.layout().activate()
        width = self.width()
        self.resize(width, max(self.layout().totalHeightForWidth(width), self.minimumSizeHint().height()))
        room = self._where.availableGeometry()
        self.move(self.x(), max(room.top(), min(bottom, room.bottom() - 4) - self.height() + 1))

    def dodge(self):
        """Out of the way of something underneath: to the other end of the screen."""
        room = self._where.availableGeometry()
        low = self.geometry().center().y() > room.center().y()
        self.move(self.x(), room.top() + 4 if low else room.bottom() - self.height() - 4)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self.body()
        if self.see_through:
            _shadow(p, r, 30, self.EDGE - 3)
        else:
            p.fillRect(self.rect(), QColor(HAZE))
        p.setPen(QPen(QColor(CLOUD), 1.5))
        p.setBrush(QColor(HAZE))
        p.drawRoundedRect(r, 30, 30)
        if self._asking:
            # The question sits on a brighter panel; what you can type stays below it.
            top = QRectF(r.left() + 6, r.top() + 6, r.width() - 12, self.review.height() - 6)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(CLOUD))
            p.drawRoundedRect(top, 24, 24)

    def mousePressEvent(self, e):
        self._grab = e.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, e):
        if self._grab:
            self.move(e.globalPosition().toPoint() - self._grab)

    def showEvent(self, _):
        QTimer.singleShot(0, self._refit)     # the real height is known only once shown

    def moveEvent(self, _):
        self.moved.emit()

    def resizeEvent(self, _):
        self.moved.emit()


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;")
