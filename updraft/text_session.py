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
from .instant import instant
from .prompt_text import SYSTEM, grammar, messages
from .reader import TYPES_IN, Page, find
from .session import Declined, Replan, Session
from .spoken import correction, steps

REPEATS = re.compile(r"\b(twice|again|times|until|every|all|both|each|more|keep|next|two|three|four|five|\d+)\b", re.I)


SENDS = re.compile(r"\b(message|reply|comment|chat|post|tweet|send)\b", re.I)      # boxes where Enter sends


PLAIN = re.compile(r"^(?:please )?(press|click|click on|hit|tap|push|open|choose|select|go to) (?:the )?(.+?)"
                   r"(?: (?:button|tab|link|menu|box|page|file|folder))?[.!]?$", re.I)


LAUNCH = re.compile(r"^(?:please )?(?:open|start|launch|run|switch to|go to|bring up) (?:up )?(?:the |my )?(.+?)[.!]?$", re.I)
CLOSE = re.compile(r"^(?:please )?(?:close|exit|quit)(?: (?:this|the|that|it))?(?: (?:window|app|program))?[.!]?$", re.I)
CLOSE_NAMED = re.compile(r"^(?:please )?(?:close|exit|quit) (?:the |my )?(.+?)[.!]?$", re.I)
CANCEL = re.compile(r"^(?:please )?cancel(?: (?:it|that|this))?[.!]?$", re.I)
HALT = re.compile(r"^(?:please )?(?:stop|cancel|abort)(?: (?:it|that|everything|now))?[.!]?$", re.I)
KEYS = re.compile(r"\b(ctrl|control|alt|shift|win|enter|return|esc|escape|tab|space|key|arrow|shortcut|f\d+)\b", re.I)


def is_writing(box) -> bool:
    """A page of somebody's words, as in Notepad, rather than a box for one line. Windows calls both "edit"."""
    return box.role == "document" or box.box[3] - box.box[1] > 60 or "\n" in box.value or "\r" in box.value or len(box.value) > 200


def told(did: list[str]) -> str:
    """The last thing done, as one would say it."""
    if not did:
        return "Done."
    first, _, rest = did[-1].partition(" ")
    return f"{ {'click': 'Clicked', 'type': 'Typed', 'open': 'Opened', 'press': 'Pressed'}.get(first, first.capitalize()) } {rest}".strip() + "."


class TextSession(Session):
    """`eyes` has read() -> Page, reachable(x, y), ours(x, y), is_open(name, title=None), knows(name), knows_now(name) and open(name) -> str (a note, or '')."""

    def __init__(self, cfg, screen, hands, emit, eyes, brain=None):
        super().__init__(cfg, screen, hands, emit, brain or HttpBrain(cfg))
        self.eyes = eyes
        self.thread = ThreadPoolExecutor(1, "reader")      # UI Automation wants one thread to itself
        self.request = ""
        self._before: tuple | None = None       # the last action and the window as it was then
        self._stuck = 0
        self._composing = False
        self._over = False                      # this turn ended its request
        self.waiting: list[str] = []            # steps still to come
        self.page: Page | None = None           # the window as last read
        self._ahead: asyncio.Future | None = None
        self._read_at = 0.0
        self._closing = False                   # bringing a window forward in order to close it

    def submit(self, text: str):
        """Typed, or a whole phrase. Said while something is going on, it comes next."""
        text = text.strip()
        # With nothing going on, "cancel" means the button in front of the user.
        if HALT.match(text) and (self.busy or self.waiting or not CANCEL.match(text)):
            return self.stop()
        if instead := correction(text):
            self.waiting.clear()
            if self.busy:
                self.busy = False       # drop what it was doing, without announcing a stop
                if self._turn:
                    self._turn.cancel()
            text = instead
        for step in steps(text):
            self.add(step)

    def add(self, step: str):
        """One step, which may arrive while the user is still saying the next."""
        self.waiting.append(step)
        if not self.busy:
            self._next()

    def _next(self) -> bool:
        if not self.waiting:
            return False
        self.request = self.waiting.pop(0)
        self._before, self._stuck, self._did, self._turns, self._closing = None, 0, [], 0, False
        self.busy = True
        self._wake.set()
        return True

    def stop(self):
        self.waiting.clear()
        super().stop()
        self.history.clear()            # this kind of session keeps no history

    def look_ahead(self):
        """The user has begun to speak: read the window now, and have the model on this computer
        go through it, so that only the request itself is left to do."""
        if not self.busy and not (self._ahead and not self._ahead.done()):
            self._ahead = asyncio.ensure_future(self._look())

    async def _look(self):
        try:
            page = await asyncio.get_running_loop().run_in_executor(self.thread, self.eyes.read)
            self.page = page
            if getattr(self.brain, "here", True):       # online, it would only use up a request
                async for _ in self._ask(page, "", [], 1):
                    pass
        except Exception:
            pass            # only a head start; the real thing will say what is wrong

    def complete(self, text: str) -> bool:
        """Whether these words are already a whole command. Called from the microphone's thread."""
        last = steps(text)[-1] if text.strip() else ""
        if (m := PLAIN.match(last)) and self.page and find(self.page, m[2], exact=True):
            return True
        return bool((m := LAUNCH.match(last)) and self.eyes.knows_now(m[1]))

    async def run(self):
        warm = asyncio.create_task(self._warm())
        try:
            await super().run()
        finally:
            warm.cancel()

    async def _warm(self):
        """Have the model read its instructions now, so the first request starts sooner."""
        if not getattr(self.brain, "here", True):
            return          # online, it would only use up a request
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
        self._over = False
        if self._turns > self.cfg.max_turns:
            return self._give_up(f"I stopped after {self.cfg.max_turns} steps. Tell me to keep going.")
        # Having just typed the request is no reason to hold back; having taken the mouse is.
        await self.runner.user_idle(*([0.3] if self._turns == 1 else []))
        self.hands.arm()
        if self._ahead:
            self._ahead.cancel()
        if hasattr(self.screen, "measure"):
            self.screen.measure()           # monitors come and go
        page = await self._read()
        seen = self.screen.look()
        if not page.items and page.title:
            page.text += "\n(This program does not say what it shows. Only open, key and done will work.)"

        if not self._did and not self._stuck and (known := await self._plain(page)):
            # Plain as day: no need to think about it.
            todo, saying = known
            try:
                for obj in todo:
                    await self._do({**obj, "known": True}, page, seen)
                    if self._over:
                        return
                if self._closing:           # its window is in front now; closing it is a step of its own
                    self._closing = False
                    self.waiting.insert(0, "close this window")
                    saying = ""
                return self._finish(saying or told(self._did[-1:]))
            except Declined:
                return self._give_up("Okay, I left that alone.")
            except UserTookOver:
                self.emit("yield")
                return
            except Replan as e:
                return self._give_up(f"I could not: {e}.")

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
        acted = False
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
                acted = True
                if self._over:
                    return
                if not go_on:
                    break
        except Declined:
            return self._give_up("Okay, I left that alone.")
        except UserTookOver:
            self.emit("yield")
            self._before = None
            acted = True
        except Replan as e:
            self._did.append(str(e))
            self._stuck += 1
            if self._stuck >= 2:
                return self._give_up(f"I’m stuck: {e}.")
        finally:
            reading.cancel()
        if not acted and not self._stuck:
            return self._give_up("I could not work out what to do here. Try saying it another way.")
        await self._settle()

    async def _read(self) -> Page:
        self.page = await asyncio.get_running_loop().run_in_executor(self.thread, self.eyes.read)
        self._read_at = time.monotonic()
        return self.page

    async def _plain(self, page: Page) -> tuple[list[dict], str] | None:
        """What to do, when that needs no model: the thing is named outright, or everybody knows how it is done."""
        said = self.request
        if CLOSE.match(said):
            return self._close(page)
        if CANCEL.match(said):
            label = find(page, "Cancel", exact=True)
            return ([{"a": "click", "on": label}], "") if label else ([], "There is nothing to cancel.")
        if (m := PLAIN.match(said)) and (label := find(page, m[2], exact=True)):
            twice = m[1].lower() == "open" and page.items[label].role == "listitem"
            return [{"a": "click", "on": label, **({"count": 2} if twice else {})}], ""
        if label := find(page, said.strip(" .!"), exact=True):
            return [{"a": "click", "on": label}], ""        # just the name of a button
        if known := instant(said, page):
            return known
        if m := CLOSE_NAMED.match(said):
            if self.eyes.is_open(m[1], page.title):
                return self._close(page)
            if self.eyes.is_open(m[1]):
                self._closing = True
                return [{"a": "open", "name": m[1]}], ""
        if (m := LAUNCH.match(said)) and len(m[1]) < 40 and await self.eyes.knows(m[1]):
            return [{"a": "open", "name": m[1]}], ""
        return None

    @staticmethod
    def _close(page: Page) -> tuple[list[dict], str]:
        # The one in the title bar is the highest, furthest to the right.
        ways = [(e.box[1], -e.box[2], n) for n, e in page.items.items() if e.role == "button" and e.name.lower().split(" ")[0] == "close"
                and "tab" not in e.name.lower()]
        return ([{"a": "click", "on": min(ways)[2]}] if ways else [{"a": "key", "keys": "alt+f4"}]), "Closed it"

    def failed(self):
        self.waiting.clear()

    def _finish(self, text: str):
        self.busy, self._over = False, True
        if self.waiting:
            self.emit("step", text=text)        # shown, but only the end of a chain is worth saying aloud
        else:
            self.emit("say", action=Action("say", {"text": text}))
        self._next()

    def _give_up(self, text: str):
        """Later steps were meant to follow this one, so they are dropped too."""
        left = len(self.waiting)
        self.waiting.clear()
        self._finish(text + (f" I skipped the {'last step' if left == 1 else f'{left} steps after it'}." if left else ""))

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
        this = json.dumps({**obj, "text": str(obj["text"]).strip()} if "text" in obj else obj, sort_keys=True)
        if self._before and self._before[0] == this and (self._before[1] == page.text or not REPEATS.search(self.request)):
            self._finish(told(self._did))
            return False

        if kind == "click":
            label = obj.get("on", "")
            if label not in page.items:
                raise Replan(f"there is no “{label}” here")
            action = await self._aim(page, label, obj.get("count", 1))
            await self._run(action, seen)
        elif kind == "type":
            text, label, at = str(obj.get("text", "")), obj.get("in"), obj.get("at")
            enter, text = text.endswith("\n"), text.rstrip("\n") if label else text
            if label:
                box = page.items.get(label)
                if not box or box.role not in TYPES_IN:
                    raise Replan(f"there is no box called “{label}” here")
                if box.value.strip() == text.strip() and not enter:
                    self._finish(f"“{label}” already says that.")
                    return False
                await self._run(await self._aim(page, label), seen)
                # Never wipe out somebody's writing: in anything larger than one line, add to the end.
                await self._run(Action("key", {"keys": "ctrl+end" if is_writing(box) else "ctrl+a"}), seen)
                if enter:
                    text += "\n"
            label = label or at
            self._composing = bool(label and SENDS.search(label))
            risk = "pressing Enter here sends it" if enter and self._composing else ""
            await self._run(Action("type", {"text": text}, risk), seen)
            shown = text.strip() if len(text) < 60 else text.strip()[:57] + "…"
            self._did.append(f"type “{shown}”" + (f" in “{label}”" if label else ""))
            self._before = (this, page.text)
            return True
        elif kind == "key":
            keys = str(obj.get("keys", ""))
            if not obj.get("known") and (m := PLAIN.match(self.request)) and m[1].lower() != "open" and not KEYS.search(self.request):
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

    async def _aim(self, page: Page, label: str, count=1) -> Action:
        element = page.items[label]
        if time.monotonic() - self._read_at > 0.5:
            # The model took its time, and windows move. Look where the thing is now.
            now = await self._read()
            if now.title != page.title or label not in now.items:
                raise Replan(f"the window changed, and “{label}” is no longer where it was")
            element = now.items[label]
        x, y = element.center
        fx, fy = self._x(x), self._y(y)
        if not (0 <= fx <= 1 and 0 <= fy <= 1):
            raise Replan(f"“{label}” is off the screen")
        if not self.eyes.reachable(x, y) and self.eyes.ours(x, y):
            self.emit("dodge")              # our own bar is in the way: it moves over
            await asyncio.sleep(0.45)
        if not self.eyes.reachable(x, y):
            raise Replan(f"“{label}” is covered by another window")
        return Action("click", {"x": fx, "y": fy, "on": label, "count": count, "role": element.role})

    async def _settle(self):
        """Give the window a moment to respond, and longer only while it is still changing."""
        await asyncio.sleep(0.25)
        before = await self._read()
        for _ in range(4):
            await asyncio.sleep(0.15)
            now = await self._read()
            if now.text == before.text:
                return
            before = now

    @staticmethod
    def _area(page: Page):
        boxes = [e.box for e in page.items.values()] or [(0, 0, 800, 600)]
        return min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)
