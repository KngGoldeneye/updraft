"""Settings: defaults < ~/.config/updraft/config.toml < command line."""
from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, fields
from pathlib import Path

PRESETS = {
    # name: (protocol, base url, default model, env var holding the key)
    "openai": ("responses", "https://api.openai.com/v1", "gpt-6.1-terra", "OPENAI_API_KEY"),
    "realtime": ("realtime", "wss://api.openai.com/v1/realtime", "gpt-realtime-2.1", "OPENAI_API_KEY"),
    "openrouter": ("chat", "https://openrouter.ai/api/v1", "", "OPENROUTER_API_KEY"),
    "ollama": ("chat", "http://localhost:11434/v1", "qwen3-vl:4b-instruct", ""),
    "custom": ("chat", "", "", "UPDRAFT_API_KEY"),
}
# Pixels per second for the agent's cursor; 0 jumps straight there.
CURSOR_SPEEDS = {"slow": 900, "normal": 2500, "fast": 7000, "instant": 0}


@dataclass
class Config:
    backend: str = "ollama"       # free, and runs on this computer
    model: str = ""
    base_url: str = ""
    effort: str = "none"          # reasoning effort, OpenAI Responses only
    fast: bool = False            # OpenAI "fast" service tier: quicker, costs more
    read: bool = False            # read windows as text instead of looking at pictures (Windows only)
    coords: str = "auto"          # auto | pixel | 1000 (grid some models are trained on)
    cursor: str = "fast"
    fps: float = 10.0
    max_side: int = 1440          # longest side of the image sent to the model
    frames: int = 0               # most images sent per turn; 0 picks 1 for local models, else 3
    monitor: int = 1
    max_turns: int = 60           # model turns allowed for one request
    review_seconds: float = 20.0  # unanswered reviews are declined after this
    dry_run: bool = False
    voice: bool = False
    speak: bool = False           # realtime backend: audio replies, not just text
    hotkey: str = "<ctrl>+<alt>+<space>"

    @property
    def protocol(self) -> str:
        return PRESETS[self.backend][0]

    @property
    def url(self) -> str:
        return (self.base_url or PRESETS[self.backend][1]).rstrip("/")

    @property
    def model_name(self) -> str:
        return self.model or PRESETS[self.backend][2]

    @property
    def api_key(self) -> str:
        env = PRESETS[self.backend][3]
        return os.environ.get(env, "") if env else ""

    @property
    def grid(self) -> bool:
        """True when the model answers on a 0-1000 grid instead of in pixels."""
        if self.coords != "auto":
            return self.coords == "1000"
        return bool(re.search(r"qwen-?3|gemini", self.model_name, re.I))

    @property
    def local(self) -> bool:
        return bool(re.match(r"https?://(localhost|127\.|\[::1\])", self.url))

    @property
    def frames_sent(self) -> int:
        return self.frames or (1 if self.local else 3)

    def problems(self) -> list[str]:
        out = []
        if self.backend not in PRESETS:
            return [f"unknown backend {self.backend!r}; choose from {', '.join(PRESETS)}"]
        if self.cursor not in CURSOR_SPEEDS:
            out.append(f"cursor must be one of {', '.join(CURSOR_SPEEDS)}")
        if self.coords not in ("auto", "pixel", "1000"):
            out.append("coords must be auto, pixel or 1000")
        if not self.url:
            out.append("this backend needs --base-url")
        if not self.model_name:
            out.append(f"the {self.backend} backend needs --model (a vision model)")
        env = PRESETS[self.backend][3]
        if env and self.backend != "custom" and not self.api_key:
            out.append(f"set {env} in your environment")
        return out


def config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "updraft" / "config.toml"


def load(overrides: dict, path: Path | None = None) -> Config:
    path = path or config_path()
    data = tomllib.loads(path.read_text("utf-8")) if path.exists() else {}
    known = {f.name for f in fields(Config)}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"{path}: unknown setting(s): {', '.join(sorted(unknown))}")
    data.update({k: v for k, v in overrides.items() if k in known and v is not None})
    return Config(**data)
