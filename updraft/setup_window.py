"""First run. The download is drawn as a climb: the ribbon is the trail, the horizon falls away."""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from .look import CLOUD, DUSK, HAZE, NAVY, Button, calm, font, paint_ribbon


class Climb(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(230)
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


class SetupWindow(QDialog):
    def __init__(self, total: int):
        super().__init__(None, Qt.WindowType.WindowCloseButtonHint | Qt.WindowType.WindowTitleHint)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.total = total
        self.setWindowTitle("Updraft")
        self.setFixedWidth(560)
        self.setStyleSheet(f"QDialog {{ background: {HAZE}; }}")
        self.climb = Climb()
        self.title = QLabel("Getting ready", wordWrap=True)
        self.title.setFont(font(24, bold=True))
        self.title.setStyleSheet(f"color: {NAVY};")
        self.amount = QLabel("")
        self.amount.setFont(font(15))
        self.amount.setStyleSheet(f"color: {NAVY};")
        self.detail = QLabel("", wordWrap=True)
        self.detail.setFont(font(14))
        self.detail.setStyleSheet(f"color: {DUSK};")
        self.detail.setMinimumHeight(40)
        self.detail.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.again = Button("Try again", kind="fill")
        self.cancel = Button("Cancel")
        self.cancel.clicked.connect(self.reject)
        self.setFocus()          # no ring on Cancel until someone uses Tab

        words = QVBoxLayout()
        words.setContentsMargins(28, 22, 28, 24)
        words.setSpacing(6)
        top = QHBoxLayout()
        top.addWidget(self.title, 1)
        top.addWidget(self.amount, 0, Qt.AlignmentFlag.AlignBottom)
        words.addLayout(top)
        words.addWidget(self.detail)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch()
        row.addWidget(self.cancel)
        row.addWidget(self.again)
        words.addSpacing(8)
        words.addLayout(row)
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        col.addWidget(self.climb)
        col.addLayout(words)

    def working(self):
        self.again.hide()
        self.climb.live = True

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
        self.amount.setText(f"{self.climb.part * self.total / 1e9:.1f} of {self.total / 1e9:.1f} GB")

    def failed(self, text: str):
        self.say("Setup stopped", text)
        self.amount.setText("")
        self.climb.live = False
        self.again.show()
