"""The online choice: a much larger model on Groq's servers, with the user's own free key.

Groq's free plan (December 2026): no payment card, 10 requests a minute and 100 a day for each model.
Its terms bar it from training on what is sent, and by default it does not keep it.
What is sent: the names and text in the window being used, and the request. Never a picture.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import time
from datetime import datetime, timedelta

import httpx

from . import models
from .brains import ModelError

URL = "https://api.groq.com/openai/v1"
KEY_PAGE = "https://console.groq.com/keys"
MODEL = "openai/gpt-oss-120b"

_maybe = lambda kind: {"type": [kind, "null"]}
# Strict mode wants every field listed as required, so the unused ones come back as null.
SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["actions"],
    "properties": {"actions": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["a", "on", "count", "in", "text", "keys", "dy", "name"],
        "properties": {"a": {"type": "string", "enum": ["click", "type", "key", "scroll", "open", "done"]},
                       "on": _maybe("string"), "count": _maybe("integer"), "in": _maybe("string"), "text": _maybe("string"),
                       "keys": _maybe("string"), "dy": _maybe("integer"), "name": _maybe("string")}}}}}
EMPTY = dict.fromkeys(SCHEMA["properties"]["actions"]["items"]["required"])
ALSO = ('\n\nPut the actions in one object: {"actions":[...]}. Set the fields an action does not use to null. '
        'Copy names exactly as they are written between the quotes.')


class Unavailable(ModelError):
    """Offline, out of free requests, or a key that no longer works. `until` is when to try again."""

    def __init__(self, text: str, wait: float):
        super().__init__(text)
        self.until = time.time() + wait


class GroqBrain:
    def __init__(self, key: str, transport=None):
        self.http = httpx.AsyncClient(headers={"Authorization": f"Bearer {key}"}, transport=transport,
                                      timeout=httpx.Timeout(20, connect=5), verify=models.trust())

    async def close(self):
        await self.http.aclose()

    async def stream(self, system: str, history: list[dict], extra: dict | None = None):
        body = {"model": MODEL, "temperature": 0, "max_completion_tokens": 1500, "reasoning_effort": "low",
                "include_reasoning": False,
                "messages": [{"role": "system", "content": system + ALSO}, *self._chat(history)],
                "response_format": {"type": "json_schema", "json_schema": {"name": "actions", "strict": True, "schema": SCHEMA}}}
        answer = ""
        for attempt in range(2):
            try:
                r = await self.http.post(URL + "/chat/completions", json=body)
            except httpx.TransportError as e:
                raise Unavailable("I can’t reach the online model", 30) from e
            if r.status_code == 200:
                break
            if answer := self._nearly(r):
                break
            self._explain(r, attempt)
            import asyncio
            await asyncio.sleep(float(r.headers.get("retry-after", 1)))
        try:
            found = json.loads(answer or r.json()["choices"][0]["message"]["content"])["actions"]
        except (ValueError, KeyError, IndexError, TypeError) as e:
            raise ModelError("the online model gave an answer I could not read") from e
        for action in found[:4]:
            if not isinstance(action, dict) or "a" not in action:
                break
            yield json.dumps({k: v for k, v in action.items() if v is not None}) + "\n"

    @staticmethod
    def _nearly(r) -> str:
        """Groq turns down answers that leave a field out, but says what the answer was. It will do."""
        try:
            error = r.json()["error"]
            answer = error["failed_generation"] if error.get("code") == "json_validate_failed" else ""
            return answer if isinstance(json.loads(answer)["actions"], list) else ""
        except (ValueError, KeyError, TypeError):
            return ""

    @staticmethod
    def _chat(history):
        """The examples are written one action to a line; show them in the form asked for here."""
        for m in history:
            text = m["text"]
            if m["role"] == "assistant":
                # With every field there: the model copies its examples, and strict mode refuses gaps.
                text = json.dumps({"actions": [{**EMPTY, **json.loads(line)} for line in text.splitlines()]}, ensure_ascii=False)
            yield {"role": m["role"], "content": text}

    @staticmethod
    def _explain(r, attempt: int):
        wait = float(r.headers.get("retry-after", 0) or 0)
        if r.status_code == 429:
            if wait > 4 or attempt:
                raise Unavailable("Your free online requests are used up for now", max(wait, 20))
            return
        if r.status_code in (401, 403):
            raise Unavailable("Groq did not accept your key", 86400)
        if r.status_code >= 500 and not attempt:
            return
        raise Unavailable(f"The online model has a problem ({r.status_code})", 60)


class BoostBrain:
    """Online while it can be, and this computer's own model when it can't.

    `local` starts the model on this computer and returns a brain for it, or None if none is downloaded.
    It is only started when first needed, so until then it takes no memory."""

    def __init__(self, online: GroqBrain, local, tell):
        self.online, self.start_local, self.tell = online, local, tell
        self.local = None
        self.rest_until = 0.0

    @property
    def here(self) -> bool:
        return time.time() < self.rest_until

    async def stream(self, system: str, history: list[dict], extra: dict | None = None):
        if not self.here:
            try:
                async for text in self.online.stream(system, history, extra):
                    yield text
                return
            except Unavailable as e:
                self.rest_until = e.until
                reason = str(e)
        else:
            reason = ""
        if self.local is None:
            if reason:
                self.tell(f"{reason}. Switching to the model on this computer.")
            self.local = await self.start_local()
            if self.local is None:
                back = datetime.now() + timedelta(seconds=max(0, self.rest_until - time.time()))
                raise ModelError(f"{reason or 'The online model is resting'}. It should be back around {back:%H:%M}. "
                                 "To keep going now, download a model for this computer with the sliders button.")
        async for text in self.local.stream(system, history, extra):
            yield text

    async def close(self):
        await self.online.close()
        if self.local:
            await self.local.close()


# --- the key, kept so that only this Windows account can read it

def _protect(data: bytes, undo=False) -> bytes:
    if sys.platform != "win32":
        return data
    import ctypes
    from ctypes import wintypes as w

    class Blob(ctypes.Structure):
        _fields_ = [("size", w.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]
    buf = ctypes.create_string_buffer(data, len(data))
    given, out = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), Blob()
    crypt32 = ctypes.WinDLL("crypt32")
    work = crypt32.CryptUnprotectData if undo else crypt32.CryptProtectData
    if not work(ctypes.byref(given), None, None, None, None, 1, ctypes.byref(out)):
        raise OSError("Windows could not protect the key")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree(out.data)


def _file():
    return models.data_dir() / "groq.key"


def save_key(key: str):
    _file().parent.mkdir(parents=True, exist_ok=True)
    _file().touch(mode=0o600)
    _file().write_bytes(base64.b64encode(_protect(key.encode())))


def load_key() -> str:
    try:
        return _protect(base64.b64decode(_file().read_bytes()), undo=True).decode()
    except (OSError, ValueError):
        return ""


def forget_key():
    _file().unlink(missing_ok=True)


def check_key(key: str, transport=None) -> str:
    """'' if the key works, or what is wrong with it. Uses none of the free requests."""
    if not key.startswith("gsk_") or not key.isascii() or any(c.isspace() for c in key):
        return "That doesn’t look like a Groq key. It starts with gsk_."
    try:
        with httpx.Client(timeout=15, transport=transport, verify=models.trust()) as http:
            r = http.get(URL + "/models", headers={"Authorization": f"Bearer {key}"})
    except httpx.HTTPError:
        return "I can’t reach Groq. Check your internet connection and try again."
    if r.status_code in (401, 403):
        return "Groq did not accept that key. Copy it again, or make a new one."
    if r.status_code != 200:
        return f"Groq has a problem right now ({r.status_code}). Try again in a minute."
    if MODEL not in [m.get("id") for m in r.json().get("data", [])]:
        return "This key works, but Groq no longer offers the model Updraft uses."
    return ""
