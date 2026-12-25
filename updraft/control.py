"""Mouse and keyboard: moving them for the agent, and noticing when the user does."""
from __future__ import annotations

import asyncio
import math
import threading
import time
from collections import deque

from .actions import Action
from .config import CURSOR_SPEEDS

ESC_WINDOW = 0.6      # two presses of Esc within this many seconds stop everything


class UserTookOver(Exception):
    """The user touched the mouse or keyboard; the agent yields at once."""


class Guard:
    """Watches real input. User input always wins, and Esc twice always stops."""

    def __init__(self, on_stop, on_hotkey=None, hotkey: str = ""):
        self.on_stop = on_stop
        self.last_human = 0.0
        self._ours: deque = deque(maxlen=600)     # (time, x, y) points we moved to
        self._our_clicks: deque = deque()         # when; Windows does not report every one back
        self._keys_until = 0.0
        self._our_esc: deque = deque()
        self._last: tuple | None = None           # where the pointer was last known to be
        self._from: tuple | None = None           # where the user's hand was when it began to move
        self._esc_at = 0.0
        self._esc_heard = 0.0
        self._lock = threading.Lock()
        self._hotkey_spec, self._on_hotkey = hotkey, on_hotkey
        self._listeners = []

    def start(self):
        from pynput import keyboard, mouse
        self._kb = keyboard
        self._hotkey = None
        if self._hotkey_spec and self._on_hotkey:
            self._hotkey = keyboard.HotKey(keyboard.HotKey.parse(self._hotkey_spec), self._on_hotkey)
        kl = keyboard.Listener(on_press=self._press, on_release=self._release)
        ml = mouse.Listener(on_move=self._move, on_click=self._click)
        self._listeners = [kl, ml]
        for listener in self._listeners:
            listener.start()
            listener.wait()

    def stop(self):
        for listener in self._listeners:
            listener.stop()

    # --- called by Hands just before it injects something
    def will_move(self, x, y):
        self._ours.append((time.monotonic(), x, y))

    def will_click(self):
        with self._lock:
            self._our_clicks.append(time.monotonic())

    def will_key(self, is_esc=False):
        self._keys_until = time.monotonic() + 0.3
        if is_esc:
            with self._lock:
                self._our_esc.append(time.monotonic())

    # --- listener callbacks
    def _move(self, x, y, *_):
        now = time.monotonic()
        if any(now - t < 1.5 and abs(x - px) <= 3 and abs(y - py) <= 3 for t, px, py in reversed(list(self._ours))):
            self._last = (x, y)
            return
        # A nudged table or a jittery touchpad is not somebody taking over.
        if not self._from or now - self._from[0] > 0.6:
            self._from = (now, *(self._last or (x, y)))
        self._last = (x, y)
        if abs(x - self._from[1]) + abs(y - self._from[2]) < 12:
            return
        self._from = (now, x, y)
        self.last_human = now

    @staticmethod
    def _was_ours(recent: deque) -> bool:
        while recent and time.monotonic() - recent[0] > 1.5:
            recent.popleft()
        if recent:
            recent.popleft()
            return True
        return False

    def _click(self, x, y, button, pressed, *_):
        if not pressed:
            return
        with self._lock:
            if self._was_ours(self._our_clicks):
                return
        self.last_human = time.monotonic()

    def _press(self, key, *_):
        now = time.monotonic()
        if key == self._kb.Key.esc:
            # X11 can report one press twice, a millisecond or so apart.
            echo, self._esc_heard = now - self._esc_heard < 0.04, now
            if echo:
                return
            with self._lock:
                if self._was_ours(self._our_esc):
                    return
            if now - self._esc_at < ESC_WINDOW:
                self._esc_at = 0.0
                self.on_stop()
            else:
                self._esc_at = now
            self.last_human = now
            return
        if now < self._keys_until:
            return
        self.last_human = now
        if self._hotkey:
            self._hotkey.press(self._listeners[0].canonical(key))

    def _release(self, key, *_):
        if self._hotkey:
            self._hotkey.release(self._listeners[0].canonical(key))


class Hands:
    """Injects input. Every step checks the guard, so the user can cut in mid-word or mid-drag."""

    def __init__(self, screen, guard: Guard, cursor: str = "fast"):
        from pynput import keyboard, mouse
        self.screen, self.guard, self.cursor = screen, guard, cursor
        self._k, self._m = keyboard, mouse
        self.kb, self.mouse = keyboard.Controller(), mouse.Controller()
        self.armed_at = 0.0

    def arm(self):
        """Start of a turn: only input from here on counts as an interruption."""
        self.armed_at = time.monotonic()

    def check(self):
        if self.guard.last_human > self.armed_at:
            raise UserTookOver

    def _abs(self, fx, fy):
        m = self.screen.monitor
        return (m["left"] + min(fx * m["width"], m["width"] - 1),
                m["top"] + min(fy * m["height"], m["height"] - 1))

    async def _put(self, x, y):
        self.check()
        x, y = round(x), round(y)
        self.guard.will_move(x, y)
        self.mouse.position = (x, y)

    async def glide(self, fx, fy):
        x1, y1 = self._abs(fx, fy)
        speed = CURSOR_SPEEDS[self.cursor]
        x0, y0 = self.mouse.position
        dist = math.hypot(x1 - x0, y1 - y0)
        if speed and dist > 4:
            began, total = time.monotonic(), dist / speed
            while (t := (time.monotonic() - began) / total) < 1:
                e = t * t * (3 - 2 * t)
                await self._put(x0 + (x1 - x0) * e, y0 + (y1 - y0) * e)
                await asyncio.sleep(0.008)
        await self._put(x1, y1)
        await asyncio.sleep(0.012)

    def _key(self, name: str):
        K = self._k.Key
        alias = {"ctrl": K.ctrl, "control": K.ctrl, "alt": K.alt, "option": K.alt, "shift": K.shift,
                 "cmd": K.cmd, "command": K.cmd, "super": K.cmd, "win": K.cmd, "meta": K.cmd,
                 "return": K.enter, "escape": K.esc, "del": K.delete, "pageup": K.page_up,
                 "pagedown": K.page_down, "arrowup": K.up, "arrowdown": K.down,
                 "arrowleft": K.left, "arrowright": K.right, "volume_up": K.media_volume_up,
                 "volume_down": K.media_volume_down, "volume_mute": K.media_volume_mute, "media_play_pause": K.media_play_pause,
                 "media_next": K.media_next, "media_previous": K.media_previous}
        name = name.strip()
        low = name.lower()
        if low in alias:
            return alias[low]
        if len(low) > 1 and hasattr(K, low):
            return getattr(K, low)
        if len(name) == 1:
            return self._k.KeyCode.from_char(low)
        raise ValueError(f"unknown key {name!r}")

    async def press(self, combo: str):
        names = ["+"] if combo.strip() == "+" else [p for p in combo.split("+") if p.strip()]
        keys = [self._key(n) for n in names]
        if not keys:
            raise ValueError("no key given")
        self.check()
        down = []
        try:
            for k in keys:
                self.guard.will_key(k == self._k.Key.esc)
                self.kb.press(k)
                down.append(k)
                await asyncio.sleep(0.004)
        finally:
            for k in reversed(down):
                self.kb.release(k)
            self.guard.will_key()

    async def press_all(self, combo: str):
        """"volume_up*5" is five presses; anything else is one."""
        keys, _, times = combo.partition("*")
        for _ in range(int(times) if times.isdigit() else 1):
            await self.press(keys)
            await asyncio.sleep(0.03)

    async def type(self, text: str):
        for ch in text.replace("\r\n", "\n"):
            self.check()
            self.guard.will_key()
            self.kb.tap({"\n": self._k.Key.enter, "\t": self._k.Key.tab}.get(ch, ch))
            await asyncio.sleep(0.003)

    async def run(self, a: Action):
        B = self._m.Button
        if a.kind == "move":
            await self.glide(a.x, a.y)
        elif a.kind == "click":
            await self.glide(a.x, a.y)
            held = [self._key(n) for n in (a.hold or "").split("+") if n.strip()]
            button = getattr(B, a.button or "left")
            try:
                for k in held:
                    self.guard.will_key()
                    self.kb.press(k)
                for _ in range(int(a.count or 1)):
                    self.guard.will_click()
                    self.mouse.press(button)
                    self.mouse.release(button)
            finally:
                for k in reversed(held):
                    self.kb.release(k)
        elif a.kind == "drag":
            await self.glide(a.x, a.y)
            self.guard.will_click()
            self.mouse.press(B.left)
            try:
                await asyncio.sleep(0.04)
                await self.glide(a.x2, a.y2)
                await asyncio.sleep(0.04)
            finally:
                self.mouse.release(B.left)
        elif a.kind == "scroll":
            await self.glide(a.x, a.y)
            # The model speaks "positive dy = further down the page"; pynput is the reverse.
            dx, dy = int(a.dx or 0), int(a.dy or 0)
            for _ in range(min(50, max(abs(dx), abs(dy)))):
                self.check()
                sx, sy = (dx > 0) - (dx < 0), (dy > 0) - (dy < 0)
                self.mouse.scroll(sx if dx else 0, -sy if dy else 0)
                dx -= sx
                dy -= sy
                await asyncio.sleep(0.006)
        elif a.kind == "type":
            await self.type(a.text)
        elif a.kind == "key":
            await self.press_all(a.keys)
