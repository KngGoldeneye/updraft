"""The live loop: look, stream actions, run them as they arrive, look again."""
from __future__ import annotations

import asyncio
import json
import time

from .actions import DRAW, FINAL, INPUT, Action, BadAction, LineReader, parse
from .brains import HttpBrain, ModelError
from .config import Config
from .control import UserTookOver
from .prompt import line_prompt
from .safety import Gate
from .screen import differs

IDLE_AFTER_HUMAN = 1.2     # seconds of quiet before the agent resumes
KEEP, KEEP_LOCAL = 60, 14  # history messages sent; local models have little room


class Replan(Exception):
    """The rest of this batch no longer makes sense; look at the screen again."""


class Declined(Replan):
    """The user said no, or did not answer."""


def same_click(a: dict, b: dict) -> bool:
    """The same target, allowing for a model that aims a few pixels away the second time."""
    return (a["on"].lower() == b["on"].lower() and abs(a["x"] - b["x"]) < 0.03 and abs(a["y"] - b["y"]) < 0.03
            and all(a.get(k) == b.get(k) for k in ("button", "count", "hold")))


class Runner:
    """Runs one action at a time behind the guard, the stale-screen check and the review gate."""

    def __init__(self, cfg: Config, screen, hands, emit):
        self.cfg, self.screen, self.hands, self.emit = cfg, screen, hands, emit
        self.gate = Gate()
        self.bar_focused = lambda: False     # set by the UI
        self._review: asyncio.Future | None = None

    def answer(self, allow: bool):
        if self._review and not self._review.done():
            self._review.set_result(allow)

    async def _approve(self, a: Action, why: str) -> bool:
        self._review = asyncio.get_running_loop().create_future()
        self.emit("review", action=a, why=why, seconds=self.cfg.review_seconds)
        try:
            return await asyncio.wait_for(self._review, self.cfg.review_seconds)
        except TimeoutError:
            return False
        finally:
            self._review = None
            self.emit("review_over")

    async def step(self, a: Action, seen) -> str:
        """Returns a note for the model, or '' when there is nothing to report."""
        if a.kind in DRAW or a.kind == "say" or a.kind in FINAL:
            self.emit("draw" if a.kind in DRAW else "say", action=a)
            return ""
        if a.kind == "wait":
            await asyncio.sleep(min(10, max(0, a.s if a.s is not None else 1)))
            return ""
        if a.kind not in INPUT:
            return ""
        self.hands.check()
        points = [(a.x, a.y)] if a.x is not None else []
        if a.x2 is not None:
            points.append((a.x2, a.y2))
        if any(self.screen.contains_mask(*p) for p in points):
            return f"{a.kind}: refused, that is the user's own control bar"
        if why := self.gate.review(a):
            if self.cfg.dry_run:
                self.emit("act", action=a)
                return f"dry run: would have asked the user to approve: {a.brief()}"
            if not await self._approve(a, why):
                raise Declined(f"the user did not approve: {a.brief()}. Do not attempt it another way.")
            await self._quiet(0.4, 3)      # let the hand that clicked Allow leave the mouse
            self.hands.arm()
        if a.kind in ("click", "drag") and self.screen.moved_under(seen, a.x, a.y):
            raise Replan(f"skipped {a.brief()}: the screen changed there after you looked")
        self.emit("act", action=a)
        if self.cfg.dry_run:
            await asyncio.sleep(0.4)
            return f"dry run: not performed: {a.brief()}"
        if a.kind in ("type", "key") and self.bar_focused():
            self.emit("release_focus")
            await asyncio.sleep(0.15)
            if self.bar_focused():
                raise Replan("typing skipped: no app has keyboard focus. Click where the text should go first.")
        try:
            await self.hands.run(a)
        except ValueError as e:
            return f"{a.kind} failed: {e}"
        self.gate.record(a)
        return ""

    async def _quiet(self, seconds: float, limit: float = 1e9):
        began = time.monotonic()
        while (now := time.monotonic()) - self.hands.guard.last_human < seconds and now - began < limit:
            await asyncio.sleep(0.05)

    async def user_idle(self, seconds: float = IDLE_AFTER_HUMAN):
        await self._quiet(seconds)

    async def settle(self, since: float):
        """Wait briefly for the screen to react to what was just done, then to hold still."""
        await asyncio.sleep(0.08)
        limit = since + 0.7
        while (now := time.monotonic()) < limit:
            if self.screen.changed_at > since and now - self.screen.changed_at > 0.15:
                return
            if self.screen.changed_at <= since and now - since > 0.35:
                return
            await asyncio.sleep(0.02)


class Session:
    """Drives an HTTP model. `submit` works at any time, including mid-task."""

    def __init__(self, cfg: Config, screen, hands, emit, brain=None):
        self.cfg, self.screen, self.hands, self.emit = cfg, screen, hands, emit
        self.runner = Runner(cfg, screen, hands, emit)
        self.brain = brain or HttpBrain(cfg)
        self.history: list[dict] = []
        self.busy = False
        self._wake = asyncio.Event()
        self._turn: asyncio.Task | None = None
        self._seen_at = 0.0
        self._turns = 0
        self._did: list[str] = []      # carried out for the current request
        self._last: list[str] = []     # the previous turn's lines, to notice a model going in circles
        self._again = 0
        self._click: tuple | None = None   # the last input, if a click, and the screen just before it

    # --- controls, all called on the session's event loop
    def submit(self, text: str):
        """A new request, or a change of direction for the current one."""
        text = text.strip()
        if not text:
            return
        self.history.append({"role": "user", "text": f"User: {text}"})
        self._turns = self._again = 0
        self._did, self._last, self._click = [], [], None
        self.busy = True
        if self._turn:
            self._turn.cancel()
        self._wake.set()

    def stop(self):
        if self.busy:
            self.history.append({"role": "user", "text": "User pressed stop. Do nothing more until they ask."})
        self.busy = False
        self._wake.clear()
        if self._turn:
            self._turn.cancel()
        self.emit("stopped")

    def answer(self, allow: bool):
        self.runner.answer(allow)

    def failed(self):
        """Something went wrong with the current request."""

    async def close(self):
        await self.brain.close()

    async def run(self):
        while True:
            if not self.busy:
                self._wake.clear()
                self.emit("idle")
                await self._wake.wait()
            self.emit("busy")
            self._turn = asyncio.create_task(self._one_turn())
            try:
                await asyncio.wait([self._turn])
                if not self._turn.cancelled() and (e := self._turn.exception()):
                    self.busy = False
                    self.failed()
                    self.emit("error", text=str(e) if isinstance(e, (ModelError, RuntimeError)) else repr(e))
            except asyncio.CancelledError:
                self._turn.cancel()
                raise
            finally:
                self._turn = None

    async def _one_turn(self):
        self._turns += 1
        if self._turns > self.cfg.max_turns:
            self.busy = False
            self.emit("say", action=Action("say", {"text": f"I stopped after {self.cfg.max_turns} steps. Tell me to keep going."}))
            return
        await self.runner.user_idle()
        self.hands.arm()
        frames = self.screen.since(self._seen_at, self.cfg.frames_sent)
        seen, self._seen_at = frames[-1], frames[-1].at
        label = "The screen now." if len(frames) == 1 else f"The screen as it changed; image {len(frames)} is now."
        if self._did:
            label += (" You have already done: " + "; ".join(self._did[-12:]) + ". Do not repeat these. "
                      "Some apps show no change after a click. If the request is complete, reply with done.")
        sent = _trim(self.history, KEEP_LOCAL if self.cfg.local else KEEP) + [{"role": "user", "text": label, "images": [f.data_url() for f in frames]}]

        lines: list[str] = []      # what was actually carried out, for the history
        notes: list[str] = []
        final = acted = False
        queue: asyncio.Queue = asyncio.Queue()

        async def read():
            reader = LineReader()
            try:
                async for text in self.brain.stream(line_prompt(seen.size, self.cfg.grid), sent):
                    for obj in reader.feed(text):
                        queue.put_nowait(obj)
                for obj in reader.close():
                    queue.put_nowait(obj)
                queue.put_nowait(None)
            except Exception as e:
                queue.put_nowait(e)

        reading = asyncio.create_task(read())
        last_input = time.monotonic()
        try:
            while (obj := await queue.get()) is not None:
                if isinstance(obj, Exception) and not isinstance(obj, json.JSONDecodeError):
                    raise obj
                try:
                    if isinstance(obj, Exception):
                        raise BadAction("a line was not valid JSON")
                    action = parse(obj, seen.size, self.cfg.grid)
                except BadAction as e:
                    # Later lines may rely on this one, so do not run them.
                    raise Replan(f"stopped: {e}") from None
                if action.kind == "look":
                    acted = True
                    break
                if action.kind == "click":
                    now = self.screen.look()
                    if self._click and same_click(self._click[0], action.args) and not differs(self._click[1].thumb, now.thumb):
                        # Clicking again could order or send something twice.
                        self._again += 1
                        raise Replan(f"not repeated: you already did {action.brief()} and the screen did not change. "
                                     "If the request is complete, reply with done. Otherwise do something different")
                lines.append(json.dumps(obj, ensure_ascii=False))
                if action.kind in INPUT:
                    self._click = (action.args, self.screen.look()) if action.kind == "click" else None
                if note := await self.runner.step(action, seen):
                    notes.append(note)
                if action.kind in INPUT and not note:
                    self._did.append(action.brief())
                acted |= action.kind in INPUT or action.kind == "wait"
                last_input = time.monotonic()
                if action.kind in FINAL:
                    final = True
                    break
        except Declined as e:
            notes.append(str(e))
            final = True               # a no ends the request; the model does not get to ask again
            self.emit("say", action=Action("say", {"text": "Okay, I left that alone."}))
        except Replan as e:
            notes.append(str(e))
            acted = True
        except UserTookOver:
            notes.append("the user took the mouse or keyboard, so the rest was skipped")
            self.emit("yield")
            acted = True
        finally:
            reading.cancel()
            if lines:
                self.history.append({"role": "assistant", "text": "\n".join(lines)})
            if notes:
                self.history.append({"role": "user", "text": "Note: " + "; ".join(notes)})
        if final or not acted:
            self.busy = False
            return
        if lines:
            self._again = self._again + 1 if lines == self._last else 0
            self._last = lines
        if self._again >= 2:
            self.busy = False
            self.emit("say", action=Action("say", {"text": f"Stopping here. My last step was: {self._did[-1] if self._did else 'none'}. Please check it, or tell me what is next."}))
            return
        await self.runner.settle(last_input)


def _trim(history: list[dict], keep: int = KEEP) -> list[dict]:
    """Recent history, always keeping what the user asked for."""
    old, recent = history[:-keep], history[-keep:]
    return [m for m in old if m["text"].startswith("User: ")][-5:] + recent
