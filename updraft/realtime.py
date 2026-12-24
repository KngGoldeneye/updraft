"""Full-duplex session over the OpenAI Realtime API: the microphone goes straight to
the model, and it can listen while its actions run."""
from __future__ import annotations

import asyncio
import base64
import itertools
import json
import time

import websockets

from .actions import INPUT, BadAction, parse
from .config import Config
from .control import UserTookOver
from .prompt import tool_prompt
from .session import Replan, Runner

RATE = 24000
KEEP_FRAMES = 3
ACT_TOOL = {
    "type": "function",
    "name": "act",
    "description": "Perform actions on the user's screen, in order.",
    "parameters": {
        "type": "object",
        "properties": {"actions": {"type": "array", "items": {
            "type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"],
            "additionalProperties": True}}},
        "required": ["actions"],
    },
}


class RealtimeSession:
    def __init__(self, cfg: Config, screen, hands, emit, player=None):
        self.cfg, self.screen, self.hands, self.emit, self.player = cfg, screen, hands, emit, player
        self.runner = Runner(cfg, screen, hands, emit)
        self.ws = None
        self.busy = False
        self._ids = itertools.count(1)
        self._frames: list[str] = []
        self._seen = None                      # newest frame the model has been sent
        self._batch: asyncio.Task | None = None
        self._responding = self._want = self._stopped = False
        self._turns = 0
        self._out: asyncio.Queue = asyncio.Queue()
        self._speaking: tuple[str, int] | None = None   # audio item id, bytes received

    def _send(self, **event):
        self._out.put_nowait(json.dumps(event))

    def _send_frame(self):
        frame = self.screen.look()
        if frame is self._seen:
            return
        self._seen = frame
        item = f"frame_{next(self._ids)}"
        self._send(type="conversation.item.create", item={
            "id": item, "type": "message", "role": "user",
            "content": [{"type": "input_image", "image_url": frame.data_url()}]})
        self._frames.append(item)
        while len(self._frames) > KEEP_FRAMES:
            self._send(type="conversation.item.delete", item_id=self._frames.pop(0))

    def _respond(self):
        if self._responding:
            self._want = True       # only one response may be open at a time
        else:
            self._responding, self._want = True, False
            self._send(type="response.create")

    def _message(self, text: str):
        self._send(type="conversation.item.create", item={
            "type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]})

    # --- controls
    def submit(self, text: str):
        if text := text.strip():
            self._new_request()
            if self._batch:
                self._batch.cancel()
            self._message(text)
            self._send_frame()
            if self._responding:
                self._send(type="response.cancel")
            self._respond()

    def audio(self, pcm: bytes):
        self._send(type="input_audio_buffer.append", audio=base64.b64encode(pcm).decode())

    def _new_request(self):
        self._stopped, self._turns, self.busy = False, 0, True
        self.emit("busy")

    def stop(self):
        self._stopped, self._want, self.busy = True, False, False
        if self._batch:
            self._batch.cancel()
        if self._responding:
            self._send(type="response.cancel")
        self._hush()
        self.emit("stopped")

    def answer(self, allow: bool):
        self.runner.answer(allow)

    async def close(self):
        if self.ws:
            await self.ws.close()

    # --- connection
    async def run(self):
        url = f"{self.cfg.url}?model={self.cfg.model_name}"
        try:
            async with websockets.connect(url, additional_headers={"Authorization": f"Bearer {self.cfg.api_key}"},
                                          max_size=None) as self.ws:
                await self._configure()
                if not self.busy:
                    self.emit("idle")
                jobs = [asyncio.create_task(j) for j in (self._writer(), self._reader(), self._watch())]
                try:
                    done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
                    for j in done:
                        j.result()
                    self.emit("error", text="the realtime connection closed; restart Updraft to reconnect")
                finally:
                    for j in [*jobs, *([self._batch] if self._batch else [])]:
                        j.cancel()
        except (OSError, websockets.WebSocketException, RuntimeError) as e:
            self.emit("error", text=f"realtime connection failed: {e}")

    async def _configure(self):
        # Sent directly: requests typed while connecting are already queued, and this must come first.
        pcm = {"type": "audio/pcm", "rate": RATE}
        audio = {"input": {"format": pcm, "turn_detection": {
            "type": "semantic_vad", "eagerness": "high", "create_response": True, "interrupt_response": True}}}
        if self.cfg.speak:
            audio["output"] = {"format": pcm, "voice": "marin"}
        await self.ws.send(json.dumps({"type": "session.update", "session": {
            "type": "realtime", "model": self.cfg.model_name,
            "output_modalities": ["audio" if self.cfg.speak else "text"], "audio": audio,
            "instructions": tool_prompt(self.screen.look().size, self.cfg.grid),
            "tools": [ACT_TOOL], "tool_choice": "auto"}}))

    async def _writer(self):
        while True:
            await self.ws.send(await self._out.get())

    async def _watch(self):
        """Keep the model's view current while a request is live, without asking for a reply."""
        while True:
            await asyncio.sleep(0.7)
            if self.busy and (self._seen is None or self.screen.changed_at > self._seen.at):
                self._send_frame()

    async def _reader(self):
        async for raw in self.ws:
            await self._on(json.loads(raw))

    async def _on(self, e: dict):
        kind = e["type"]
        if kind == "input_audio_buffer.speech_started":
            self._hush()
            self._new_request()
            self.emit("hearing")
            self._send_frame()
        elif kind == "response.created":
            self._responding = True
        elif kind == "response.output_text.done":
            self.emit("caption", text=e["text"])
        elif kind == "response.output_audio_transcript.done":
            self.emit("caption", text=e["transcript"])
        elif kind == "response.output_audio.delta" and self.player and not self._stopped:
            pcm = base64.b64decode(e["delta"])
            same = self._speaking and self._speaking[0] == e["item_id"]
            self._speaking = (e["item_id"], (self._speaking[1] if same else 0) + len(pcm))
            self.player.play(pcm)
        elif kind == "response.done":
            self._responding = False
            r = e["response"]
            calls = [i for i in r.get("output", []) if i.get("type") == "function_call"]
            if r.get("status") == "completed" and calls and not self._stopped:
                if self._batch:             # newer instructions replace what is still running
                    self._batch.cancel()
                self._batch = asyncio.create_task(self._run_calls(calls, self._batch))
            else:
                for c in calls:
                    self._result(c, "not performed")
                if r.get("status") == "failed":
                    self.busy = False
                    self.emit("error", text=str((r.get("status_details") or {}).get("error") or "response failed"))
                elif not self._want and not self._batch and r.get("status") == "completed":
                    self.busy = False
                    self.emit("idle")
            if self._want and not self._stopped:
                self._respond()
        elif kind == "error":
            err = e.get("error", {})
            # Cancelling a reply that has just ended is a harmless race.
            if err.get("code") != "response_cancel_not_active":
                self.emit("error", text=err.get("message", "realtime error"))

    def _result(self, call, text: str):
        self._send(type="conversation.item.create", item={
            "type": "function_call_output", "call_id": call["call_id"], "output": json.dumps({"result": text})})

    async def _run_calls(self, calls: list[dict], previous: asyncio.Task | None):
        if previous:
            await asyncio.wait([previous])      # its keys and buttons are released first
        me, left = asyncio.current_task(), list(calls)
        self._turns += 1
        try:
            if self._turns > self.cfg.max_turns:
                for c in calls:
                    self._result(c, "step limit reached; ask the user whether to go on")
                self.busy = False
                self.emit("caption", text=f"I stopped after {self.cfg.max_turns} steps.")
                self._batch = None
                return
            await self.runner.user_idle()
            self.hands.arm()
            while left:
                result = await self._run_call(left[0])
                self._result(left.pop(0), result)
            await self.runner.settle(time.monotonic())
            self._batch = None if self._batch is me else self._batch
            self._send_frame()
            self._respond()
        except asyncio.CancelledError:
            for c in left:
                self._result(c, "interrupted by the user before it finished")
            if self._batch is me:
                self._batch = None
            raise

    async def _run_call(self, call) -> str:
        notes = []
        seen = self._seen
        try:
            actions = json.loads(call["arguments"])["actions"]
            for obj in actions:
                a = parse(obj, seen.size, self.cfg.grid)
                if a.kind == "look":
                    break
                if note := await self.runner.step(a, seen):
                    notes.append(note)
        except (BadAction, Replan) as e:
            notes.append(str(e))
        except (ValueError, KeyError, TypeError) as e:
            notes.append(f"invalid arguments: {e}")
        except UserTookOver:
            self.emit("yield")
            notes.append("the user took the mouse or keyboard, so the rest was skipped")
        return "; ".join(notes) or "performed"

    def _hush(self):
        """Stop talking, and tell the model how much of its sentence was heard."""
        if not (self.player and self._speaking):
            return
        item, got = self._speaking
        unplayed = self.player.clear()
        self._speaking = None
        if unplayed:
            self._send(type="conversation.item.truncate", item_id=item, content_index=0,
                       audio_end_ms=max(0, got - unplayed) * 1000 // (RATE * 2))
