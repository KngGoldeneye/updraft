"""A live view of the screen. Frames live only in memory and are never written to disk."""
from __future__ import annotations

import base64
import io
import threading
import time
from collections import deque
from dataclasses import dataclass

import mss
import numpy as np
from PIL import Image

THUMB = 160           # width of the thumbnail used to notice change
CHANGED = 0.0008      # share of thumbnail pixels that must differ


@dataclass
class Frame:
    image: Image.Image
    thumb: np.ndarray
    at: float

    @property
    def size(self):
        return self.image.size

    def data_url(self) -> str:
        buf = io.BytesIO()
        self.image.save(buf, "JPEG", quality=80)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()

    def patch(self, fx: float, fy: float, r: int = 18) -> np.ndarray:
        w, h = self.size
        x, y = int(fx * w), int(fy * h)
        return np.asarray(self.image.crop((x - r, y - r, x + r, y + r)).convert("L"), dtype=np.int16)


def differs(a: np.ndarray, b: np.ndarray) -> bool:
    return a.shape != b.shape or float((np.abs(a - b) > 14).mean()) > CHANGED


class Screen:
    """Captures continuously on its own thread and keeps the frames that changed."""

    def __init__(self, monitor: int = 1, fps: float = 10, max_side: int = 1440):
        self.monitor_index, self.period, self.max_side = monitor, 1 / fps, max_side
        self.latest: Frame | None = None
        self.changes: deque[Frame] = deque(maxlen=30)
        self.changed_at = 0.0
        self.monitor: dict = {}
        self.mask: tuple[float, float, float, float] | None = None   # our own control bar
        self.error: Exception | None = None
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, name="screen", daemon=True)

    def start(self):
        self._thread.start()
        self._ready.wait(8)
        if self.error or not self.latest:
            raise RuntimeError(f"cannot capture the screen: {self.error or 'no frame arrived'}")
        return self

    def stop(self):
        self._stop.set()

    def _run(self):
        try:
            with mss.mss() as grabber:
                if self.monitor_index >= len(grabber.monitors):
                    raise RuntimeError(f"no monitor {self.monitor_index}")
                self.monitor = dict(grabber.monitors[self.monitor_index])
                while not self._stop.is_set():
                    began = time.monotonic()
                    self._take(grabber, began)
                    self._ready.set()
                    self._stop.wait(max(0.005, self.period - (time.monotonic() - began)))
        except Exception as e:  # surfaced by start(), or by the session's next look
            self.error = e
            self._ready.set()

    def _take(self, grabber, now: float):
        shot = grabber.grab(self.monitor)
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        scale = self.max_side / max(img.size)
        if scale < 1:
            img = img.resize((round(img.width * scale), round(img.height * scale)), Image.BILINEAR)
        if self.mask:
            # The model must not see, or be able to aim at, its own approve button.
            w, h = img.size
            l, t, r, b = self.mask
            img.paste((40, 40, 40), (int(l * w), int(t * h), int(r * w) + 1, int(b * h) + 1))
        thumb = np.asarray(img.convert("L").resize((THUMB, round(THUMB * img.height / img.width))),
                           dtype=np.int16)
        frame = Frame(img, thumb, now)
        if self.latest is None or differs(self.latest.thumb, thumb):
            self.changed_at = now
            self.changes.append(frame)
        self.latest = frame

    def look(self) -> Frame:
        if self.error:
            raise RuntimeError(f"screen capture stopped: {self.error}")
        return self.latest

    def since(self, t: float, limit: int) -> list[Frame]:
        """Up to `limit` frames that changed after `t`, spread evenly, ending with the newest."""
        now = self.look()
        between = [f for f in list(self.changes) if t < f.at < now.at and differs(f.thumb, now.thumb)]
        room = limit - 1
        if len(between) > room:
            step = len(between) / room if room else 0
            between = [between[int(i * step)] for i in range(room)]
        return between + [now]

    def moved_under(self, seen: Frame, fx: float, fy: float) -> bool:
        """Has the spot the model aimed at changed since the frame it was looking at?"""
        now = self.look()
        if now.size != seen.size:
            return True
        return float(np.abs(now.patch(fx, fy) - seen.patch(fx, fy)).mean()) > 30

    def contains_mask(self, fx: float, fy: float) -> bool:
        m = self.mask
        return bool(m and m[0] <= fx <= m[2] and m[1] <= fy <= m[3])
