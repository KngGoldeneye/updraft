"""Updraft's look: colours, type, and the ribbon.

Glider pilots tape a strand of red yarn to the canopy to see what the air is doing. Here it
shows what the agent is doing: hanging when idle, streaming when at work, taut when it needs you.
"""
from __future__ import annotations

import math
import sys
import time
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QAbstractButton, QWidget

NAVY, HAZE, CLOUD, SKY, DUSK, RIBBON = "#12305a", "#e4f0f8", "#fbfdff", "#8cc4e8", "#55718f", "#d7263d"


def font(px: int, bold=False) -> QFont:
    if not getattr(font, "family", None):
        families = []
        for name in ("B612-Regular.ttf", "B612-Bold.ttf"):
            n = QFontDatabase.addApplicationFont(str(Path(__file__).with_name("assets") / name))
            families += QFontDatabase.applicationFontFamilies(n) if n >= 0 else []
        font.family = families[0] if families else QFont().family()
    f = QFont(font.family)
    f.setPixelSize(px)
    f.setBold(bold)
    return f


def icon():
    from PySide6.QtGui import QIcon
    return QIcon(str(Path(__file__).with_name("assets") / "icon.png"))


def calm() -> bool:
    """True when the user has turned animations off in Windows."""
    if sys.platform != "win32":
        return False
    import ctypes
    on = ctypes.c_int(1)
    ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)
    return not on.value


def paint_ribbon(p: QPainter, points: list[QPointF], width: float, color=RIBBON, tail=0.25):
    """A strand along `points`, full width at the start and narrowing towards its end."""
    left, right = [], []
    n = len(points)
    for i, q in enumerate(points):
        a, b = points[max(0, i - 1)], points[min(n - 1, i + 1)]
        dx, dy = b.x() - a.x(), b.y() - a.y()
        size = math.hypot(dx, dy) or 1
        half = width / 2 * (1 - (1 - tail) * (i / max(1, n - 1)) ** 1.5)
        off = QPointF(-dy / size * half, dx / size * half)
        left.append(q + off)
        right.append(q - off)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawPolygon(QPolygonF(left + right[::-1]), Qt.FillRule.WindingFill)
    p.drawEllipse(points[0], width / 2, width / 2)


class Ribbon(QWidget):
    # state: (lift 0 hanging..1 flying, wave size, speed)
    STATES = {"idle": (0.0, 0.0, 0.0), "work": (1.0, 1.0, 7.0), "listen": (0.72, 0.55, 3.5),
              "ask": (1.08, 0.0, 0.0), "wait": (0.35, 0.25, 1.5)}
    WORDS = {"idle": "Ready", "work": "Working", "listen": "Listening", "ask": "Needs your answer", "wait": "Paused"}

    def __init__(self):
        super().__init__()
        self.setFixedSize(66, 44)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.still = calm()
        self.lift = self.wave = self.speed = self.phase = 0.0
        self.at = time.monotonic()
        self.timer = QTimer(self, interval=33, timeout=self._tick)
        self.set("idle")

    def set(self, state: str):
        self.goal = self.STATES[state]
        self.setAccessibleName(self.WORDS[state])
        if self.still:
            self.lift, self.wave, self.speed = self.goal
            self.update()
        else:
            self.at = time.monotonic()
            self.timer.start()

    def _tick(self):
        now = time.monotonic()
        dt, self.at = min(0.1, now - self.at), now
        k = 1 - math.exp(-6 * dt)
        self.lift += (self.goal[0] - self.lift) * k
        self.wave += (self.goal[1] - self.wave) * k
        self.speed += (self.goal[2] - self.speed) * k
        self.phase += self.speed * dt
        if self.goal[1] == 0 and abs(self.goal[0] - self.lift) + self.wave < 0.01:
            self.timer.stop()       # nothing moves, so nothing repaints
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Follow the strand from its tape: it leaves level, then bends by how much lift there is.
        rest, fly = math.radians(82), math.radians(-14)
        x, y, step, n = 9.0, 13 + 10 * min(1, self.lift), 1.95, 24
        points = [QPointF(x, y)]
        for i in range(n):
            t = (i + 1) / n
            bend = (rest + (fly - rest) * self.lift) * min(1, t * 2.4)
            angle = bend + self.wave * 0.75 * t ** 0.6 * math.sin(self.phase - t * 6.2)
            x += math.cos(angle) * step
            y += math.sin(angle) * step
            points.append(QPointF(x, y))
        paint_ribbon(p, points, 5.5)
        p.setBrush(QColor(NAVY))            # the piece of tape that holds it
        p.translate(points[0])
        p.drawRoundedRect(QRectF(-4.5, -6, 7, 12), 1.5, 1.5)


class Button(QAbstractButton):
    """`fill` is for the one main action, `line` for the others, `bare` for a lone icon,
    `quiet` for one that shows its state in the icon alone."""

    def __init__(self, text="", kind="line", icon="", tip="", color=NAVY):
        super().__init__()
        self.kind, self.icon_name, self.color = kind, icon, QColor(color)
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.setText(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFont(font(14, bold=True))

    def setText(self, text: str):
        super().setText(text)
        if text:
            self.setAccessibleName(text)        # screen readers say what the button shows

    def sizeHint(self):
        if not self.text():
            return QSize(40, 40)
        return QSize(self.fontMetrics().horizontalAdvance(self.text()) + (58 if self.icon_name else 36), 40)

    minimumSizeHint = sizeHint

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        ink = QColor(self.color)
        on = self.kind == "fill" or (self.isChecked() and self.kind != "quiet")
        if not self.isEnabled():
            p.setOpacity(0.35)
        if on:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ink.lighter(125) if self.underMouse() and self.isEnabled() else ink)
            ink = QColor(CLOUD)
        else:
            wash = QColor(self.color)
            wash.setAlpha(26 if self.underMouse() and self.isEnabled() else 0)
            p.setBrush(wash)
            line = QColor(self.color)
            line.setAlpha(90)
            p.setPen(QPen(line, 1.3) if self.kind == "line" else Qt.PenStyle.NoPen)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        if self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(SKY), 2.5))
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        box = QRectF(self.rect())
        if self.icon_name:
            c = QPointF(20 if self.text() else box.center().x(), box.center().y())
            self._icon(p, c, ink)
            box.setLeft(20)
        p.setPen(ink)
        p.setFont(self.font())
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, self.text())

    def _icon(self, p, c, ink):
        p.save()
        p.translate(c)
        pen = QPen(ink, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        if self.icon_name == "go":
            p.drawPolyline(QPolygonF([QPointF(-5.5, -1), QPointF(0, -6.5), QPointF(5.5, -1)]))
            p.drawLine(QPointF(0, -6), QPointF(0, 7))
        elif self.icon_name == "stop":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ink)
            p.drawRoundedRect(QRectF(-5, -5, 10, 10), 2, 2)
        elif self.icon_name == "close":
            p.drawLine(QPointF(-4.5, -4.5), QPointF(4.5, 4.5))
            p.drawLine(QPointF(4.5, -4.5), QPointF(-4.5, 4.5))
        elif self.icon_name == "models":          # two sliders: a choice between settings
            for y, knob in ((-4, 3), (4, -3)):
                p.drawLine(QPointF(-7.5, y), QPointF(7.5, y))
                p.setBrush(ink)
                p.drawEllipse(QPointF(knob, y), 2.4, 2.4)
        elif self.icon_name == "speaker":
            p.drawPolygon(QPolygonF([QPointF(-8, -3), QPointF(-4.5, -3), QPointF(0, -7), QPointF(0, 7), QPointF(-4.5, 3), QPointF(-8, 3)]))
            if self.isChecked():
                for r in (4, 8):
                    p.drawArc(QRectF(1 - r, -r, 2 * r, 2 * r), -50 * 16, 100 * 16)
            else:
                p.drawLine(QPointF(4, -3), QPointF(9, 3))
                p.drawLine(QPointF(9, -3), QPointF(4, 3))
        elif self.icon_name == "mic":
            p.drawRoundedRect(QRectF(-3.2, -8.5, 6.4, 11), 3.2, 3.2)
            arc = QPainterPath(QPointF(-6.5, -1))
            arc.cubicTo(-6.5, 7.5, 6.5, 7.5, 6.5, -1)
            p.drawPath(arc)
            p.drawLine(QPointF(0, 5.5), QPointF(0, 8.5))
        p.restore()

    def enterEvent(self, _):
        self.update()

    def leaveEvent(self, _):
        self.update()
