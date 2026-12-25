"""Streaming clients for models that take text and images over HTTP."""
from __future__ import annotations

import asyncio
import json
from typing import AsyncIterator

import httpx

from .config import Config


class ModelError(RuntimeError):
    pass


class HttpBrain:
    """Speaks OpenAI Responses, or Chat Completions as served by Ollama, vLLM, OpenRouter and others.

    History items are {"role", "text", "images"}; `stream` yields text as it is written.
    """

    def __init__(self, cfg: Config, transport=None):
        self.cfg = cfg
        headers = {"Authorization": f"Bearer {cfg.api_key}"} if cfg.api_key else {}
        self.http = httpx.AsyncClient(headers=headers, timeout=httpx.Timeout(300 if cfg.local else 60, connect=10), transport=transport)

    async def close(self):
        await self.http.aclose()

    def request(self, system: str, history: list[dict], extra: dict | None = None) -> tuple[str, dict]:
        c = self.cfg
        if c.protocol == "responses":
            items = []
            for m in history:
                text_type = "output_text" if m["role"] == "assistant" else "input_text"
                parts = [{"type": text_type, "text": m["text"]}]
                parts += [{"type": "input_image", "image_url": u, "detail": "original"} for u in m.get("images", ())]
                items.append({"type": "message", "role": m["role"], "content": parts})
            body = {"model": c.model_name, "instructions": system, "input": items, "stream": True,
                    "store": False, "reasoning": {"effort": c.effort}}
            if c.fast:
                body["service_tier"] = "fast"
            return c.url + "/responses", body
        messages: list[dict] = [{"role": "system", "content": system}]
        for m in history:
            if m.get("images"):
                content = [{"type": "text", "text": m["text"]}]
                content += [{"type": "image_url", "image_url": {"url": u}} for u in m["images"]]
            else:
                content = m["text"]
            messages.append({"role": m["role"], "content": content})
        return c.url + "/chat/completions", {"model": c.model_name, "messages": messages, "stream": True, **(extra or {})}

    async def stream(self, system: str, history: list[dict], extra: dict | None = None) -> AsyncIterator[str]:
        url, body = self.request(system, history, extra)
        for attempt in range(3):
            started = False
            try:
                async with self.http.stream("POST", url, json=body) as r:
                    if r.status_code >= 400:
                        detail = (await r.aread()).decode("utf-8", "replace")
                        if attempt < 2 and (r.status_code in (408, 409, 429) or r.status_code >= 500):
                            await asyncio.sleep(1.5 ** attempt)
                            continue
                        raise ModelError(f"{r.status_code} from {self.cfg.backend}: {_message(detail)}")
                    async for line in r.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            return
                        if text := self._delta(json.loads(data)):
                            started = True
                            yield text
                    return
            except httpx.TransportError as e:
                # Never retry once output has arrived: its actions may already have run.
                if self.cfg.backend == "ollama" and isinstance(e, httpx.ConnectError):
                    raise ModelError(f"no local model is running at {self.cfg.url}. Install Ollama from ollama.com, "
                                     f"then run: ollama pull {self.cfg.model_name}") from e
                if started or attempt == 2:
                    raise ModelError(f"lost the connection to {self.cfg.url}: {type(e).__name__}") from e
                await asyncio.sleep(1.5 ** attempt)

    def _delta(self, e: dict) -> str:
        if e.get("error"):
            raise ModelError(_message(json.dumps(e)))
        if self.cfg.protocol == "responses":
            kind = e.get("type")
            if kind in ("response.output_text.delta", "response.refusal.delta"):
                return e["delta"]
            if kind in ("response.failed", "response.incomplete"):
                r = e.get("response", {})
                raise ModelError(str((r.get("error") or r.get("incomplete_details") or {}) or kind))
            if kind == "error":
                raise ModelError(e.get("message", "model error"))
            return ""
        choices = e.get("choices") or [{}]
        return (choices[0].get("delta") or {}).get("content") or ""


def _message(body: str) -> str:
    try:
        err = json.loads(body).get("error", body)
        return str(err.get("message", err) if isinstance(err, dict) else err)[:400]
    except (ValueError, AttributeError):
        return body[:400]
