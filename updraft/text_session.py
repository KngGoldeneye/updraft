"""The quick loop: read the window as text, let a small model name what to use, use it, read again."""
from __future__ import annotations

import asyncio
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor

from .actions import Action, LineReader
from .brains import HttpBrain
from .control import UserTookOver
from .prompt_text import SYSTEM, grammar, messages
from .reader import TYPES_IN, Page, find
from .session import Declined, Replan, Session

REPEATS = re.compile(r"\b(twice|again|times|until|every|all|both|each|more|keep|next|two|three|four|five|\d+)\b", re.I)


SENDS = re.compile(r"\b(message|reply|comment|chat|post|tweet|send)\b", re.I)      # boxes where Enter sends


PLAIN = re.compile(r"^(?:please )?(press|click|click on|hit|tap|push|open|choose|select|go to) (?:the )?(.+?)"
                   r"(?: (?:button|tab|link|menu|box|page|file|folder))?[.!]?$", re.I)


LAUNCH = re.compile(r"^(?:please )?(?:open|start|launch|run|switch to|go to|bring up) (?:up )?(?:the |my )?(.+?)[.!]?$", re.I)
KEYS = re.compile(r"\b(ctrl|control|alt|shift|win|enter|return|esc|escape|tab|space|key|arrow|shortcut|f\d+)\b", re.I)


class TextSession(Session):
    """`eyes` has read() -> Page, reachable(x, y) and open(name) -> str (a note, or '')."""

    def __init__(self, cfg, screen, hands, emit, eyes, brain=None):
        super().__init__(cfg, screen, hands, emit, brain or HttpBrain(cfg))
        self.eyes = eyes
        self.thread = ThreadPoolExecutor(1, "reader")      # UI Automation wants one thread to itself
        self.request = ""
        self._before: tuple | None = None       # the last action and the window as it was then
        self._stuck = 0
        self._composing = False

    def submit(self, text: str):
        text = text.strip()
        if not text:
            return
        self.request = f"{self.request}. {text}" if self.busy and self.request else text
        if not self.busy:
            self._before, self._stuck = None, 0
        did = self._did if self.busy else []
        super().submit(text)
        self._did = did

    async def run(self):
        warm = asyncio.create_task(self._warm())
        try:
            await super().run()
        finally:
            warm.cancel()

    async def _warm(self):
        """Have the model read its instructions now, so the first request starts sooner."""
        try:
            async for _ in self._ask(Page("Desktop", text="Window: Desktop"), "wait", [], 1):
                pass
        except Exception:
            pass        # the first real request will show what is wrong

    def _ask(self, page: Page, request: str, done: list[str], limit=700):
        chat = messages(page.text, request, done)
        history = [{"role": m["role"], "text": m["content"]} for m in chat[1:]]
        return self.brain.stream(SYSTEM, history, {
            "grammar": grammar(page), "temperature": 0, "max_tokens": limit, "cache_prompt": True,
            "chat_template_kwargs": {"enable_thinking": False}})

    async def _one_turn(self):
        self._turns += 1
        if self._turns > self.cfg.max_turns:
            return self._finish(f"I stopped after {self.cfg.max_turns} steps. Tell me to keep going.")
        await self.runner.user_idle()
        self.hands.arm()
        page = await asyncio.get_running_loop().run_in_executor(self.thread, self.eyes.read)
        seen = self.screen.look()
        if not page.items and page.title:
            page.text += "\n(This program does not say what it shows. Only open, key and done will work.)"

        if self._turns == 1 and not self._did and (plain := await self._plain(page)):
            # Named outright, and available: no need to think about it.
            try:
                await self._do(plain, page, seen)
                return self._finish(f"Done: {self._did[-1]}.")
            except Declined:
                return self._finish("Okay, I left that alone.")
            except UserTookOver:
                self.emit("yield")
                return
            except Replan as e:
                return self._finish(f"I could not: {e}.")

        queue: asyncio.Queue = asyncio.Queue()

        async def read():
            lines = LineReader()
            try:
                async for text in self._ask(page, self.request, self._did[-10:]):
                    for obj in lines.feed(text):
                        queue.put_nowait(obj)
                for obj in lines.close():
                    queue.put_nowait(obj)
                queue.put_nowait(None)
            except Exception as e:
                queue.put_nowait(e)

        reading = asyncio.create_task(read())
        acted, last = False, time.monotonic()
        try:
            while (obj := await queue.get()) is not None:
                if isinstance(obj, json.JSONDecodeError):
                    break               # cut off at the length limit
                if isinstance(obj, Exception):
                    raise obj
                if obj.get("a") == "done":
                    return self._finish(obj.get("text") or "Done.")
                if obj.get("a") == "say":
                    continue            # a server without grammar support chatting; nothing to run
                go_on = await self._do(obj, page, seen)
                acted, last = True, time.monotonic()
                if not self.busy:
                    return
                if not go_on:
                    break
        except Declined:
            return self._finish("Okay, I left that alone.")
        except UserTookOver:
            self.emit("yield")
            self._before = None
            acted = True
        except Replan as e:
            self._did.append(str(e))
            self._stuck += 1
            if self._stuck >= 2:
                return self._finish(f"I’m stuck: {e}.")
        finally:
            reading.cancel()
        if not acted and not self._stuck:
            return self._finish("I could not work out what to do here. Try saying it another way.")
        await self.runner.settle(last)

    async def _plain(self, page: Page) -> dict | None:
        if (m := PLAIN.match(self.request)) and (label := find(page, m[2], exact=True)):
            twice = m[1].lower() == "open" and page.items[label].role == "listitem"
            return {"a": "click", "on": label, **({"count": 2} if twice else {})}
        if (m := LAUNCH.match(self.request)) and len(m[1]) < 40 and await self.eyes.knows(m[1]):
            return {"a": "open", "name": m[1]}
        return None

    def _finish(self, text: str):
        self.busy = False
        self.emit("say", action=Action("say", {"text": text}))

    async def _do(self, obj: dict, page: Page, seen) -> bool:
        """Carry out one action. True if the window is still as it was read, so the next one can follow."""
        kind = obj.get("a")
        if kind == "open" and (label := find(page, str(obj.get("name", "")))):
            obj = {"a": "click", "on": label}         # it is right here in the window
            kind = "click"
            if page.items[label].role == "listitem":
                obj["count"] = 2
        # A small model does not always notice that it has finished. Doing the very same thing
        # again is only right when the request calls for it.
        this = json.dumps(obj, sort_keys=True)
        if self._before and self._before[0] == this and (self._before[1] == page.text or not REPEATS.search(self.request)):
            self._finish(f"Done: {self._did[-1]}." if self._did else "Done.")
            return False

        if kind == "click":
            label = obj.get("on", "")
            if label not in page.items:
                raise Replan(f"there is no “{label}” here")
            action = self._aim(page, label, obj.get("count", 1))
            await self._run(action, seen)
        elif kind == "type":
            text, label = str(obj.get("text", "")), obj.get("in")
            enter, text = text.endswith("\n"), text.rstrip("\n") if label else text
            if label:
                box = page.items.get(label)
                if not box or box.role not in TYPES_IN:
                    raise Replan(f"there is no box called “{label}” here")
                if box.value.strip() == text.strip() and not enter:
                    self._finish(f"“{label}” already says that.")
                    return False
                await self._run(self._aim(page, label), seen)
                # Never wipe out a whole document: add to its end.
                await self._run(Action("key", {"keys": "ctrl+end" if box.role == "document" else "ctrl+a"}), seen)
                if enter:
                    text += "\n"
            self._composing = bool(label and SENDS.search(label))
            risk = "pressing Enter here sends it" if enter and self._composing else ""
            await self._run(Action("type", {"text": text}, risk), seen)
            shown = text.strip() if len(text) < 60 else text.strip()[:57] + "…"
            self._did.append(f"type “{shown}”" + (f" in “{label}”" if label else ""))
            self._before = (this, page.text)
            return True
        elif kind == "key":
            keys = str(obj.get("keys", ""))
            if (m := PLAIN.match(self.request)) and m[1].lower() != "open" and not KEYS.search(self.request):
                raise Replan(f"“{m[2]}” is not in this window")       # not a cue to make up a shortcut
            action = Action("key", {"keys": keys}, "this may send your message" if self._composing and "enter" in keys.lower() else "")
            if note := await self._run(action, seen):
                raise Replan(note)
        elif kind == "scroll":
            left, top, right, bottom = self._area(page)
            action = Action("scroll", {"x": self._x((left + right) / 2), "y": self._y((top + bottom) / 2), "dy": int(obj.get("dy", 5))})
            await self._run(action, seen)
        elif kind == "open":
            name = str(obj.get("name", "")).strip()
            action = Action("open", {"name": name})
            self.hands.check()
            self.emit("act", action=action)
            if not self.cfg.dry_run:
                if note := await self.eyes.open(name):
                    raise Replan(note)
        else:
            raise Replan("that is not something I can do")
        self._before = (this, page.text)
        self._did.append(action.brief())
        return kind == "key"        # after anything else the window may differ

    async def _run(self, action: Action, seen) -> str:
        return await self.runner.step(action, seen)

    def _x(self, x):
        m = self.screen.monitor
        return (x - m["left"]) / m["width"]

    def _y(self, y):
        m = self.screen.monitor
        return (y - m["top"]) / m["height"]

    def _aim(self, page: Page, label: str, count=1) -> Action:
        x, y = page.items[label].center
        fx, fy = self._x(x), self._y(y)
        if not (0 <= fx <= 1 and 0 <= fy <= 1):
            raise Replan(f"“{label}” is on another monitor, which I cannot use")
        if not self.eyes.reachable(x, y):
            raise Replan(f"“{label}” is covered by another window")
        return Action("click", {"x": fx, "y": fy, "on": label, "count": count})

    @staticmethod
    def _area(page: Page):
        boxes = [e.box for e in page.items.values()] or [(0, 0, 800, 600)]
        return min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)
