"""The AI models people can choose from, and what is on this computer.

Nothing here is downloaded until it is chosen. `score` is how many of 24 loosely worded test
requests (made up before the instructions were last improved, on windows it had not seen) got the right first step.
Tried earlier on 20 others and left out: Qwen3.5 0.8B (10 of 20) and Gemma 4 E2B (15 of 20, for a 3.1 GB download).
"""
from __future__ import annotations

import json
import os
import shutil
import ssl
import sys
from dataclasses import dataclass
from pathlib import Path

import certifi


@dataclass(frozen=True)
class Model:
    key: str
    name: str              # what people see
    full_name: str         # what its makers call it
    about: str
    score: int
    memory: float          # GB in use while it runs
    size: int
    sha256: str
    url: str


ONLINE = Model("online", "Online", "GPT-OSS 120B", "The cleverest and fastest. Uses your own free Groq key.", 0, 0, 0, "", "")
HOST = "https://huggingface.co/unsloth"
MODELS = {m.key: m for m in (
    Model("quick", "Quick", "Qwen3.5 2B", "Best for most computers. Good at short, clear requests.", 18, 2.8, 1280835840,
          "aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223",
          f"{HOST}/Qwen3.5-2B-GGUF/resolve/f6d5376be1edb4d416d56da11e5397a961aca8ae/Qwen3.5-2B-Q4_K_M.gguf"),
    Model("careful", "Careful", "Qwen3.5 4B", "Makes fewer mistakes, but takes over twice as long.", 24, 5.9, 2740937888,
          "00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4",
          f"{HOST}/Qwen3.5-4B-GGUF/resolve/e87f176479d0855a907a41277aca2f8ee7a09523/Qwen3.5-4B-Q4_K_M.gguf"),
)}


def data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(base) / "Updraft"


def trust() -> ssl.SSLContext:
    """The system's trusted certificates as well as the bundled ones: antivirus programs and
    office networks that scan web traffic add their own to the system."""
    ctx = ssl.create_default_context()
    ctx.load_verify_locations(certifi.where())
    return ctx


def path(model: Model) -> Path:
    return data_dir() / "models" / f"{model.key}.gguf"


def have(model: Model) -> bool:
    if model == ONLINE:
        from .online import load_key
        return bool(load_key())
    return path(model).is_file() and path(model).stat().st_size == model.size


def to_download(model: Model) -> int:
    """Bytes still to fetch, counting what an interrupted download already saved."""
    if model == ONLINE or have(model):
        return 0
    part = path(model).with_suffix(".part")
    return max(0, model.size - (part.stat().st_size if part.exists() else 0))


def remove(model: Model):
    path(model).unlink(missing_ok=True)
    path(model).with_suffix(".part").unlink(missing_ok=True)


def old_files() -> list[Path]:
    """The 3.4 GB picture-reading model from version 0.2, which nothing uses any more."""
    where = data_dir() / "models"
    return [where / (n + end) for n in ("model.gguf", "mmproj.gguf") for end in ("", ".part") if (where / (n + end)).is_file()]


def free_space() -> int:
    where = data_dir()
    while not where.exists():
        where = where.parent
    return shutil.disk_usage(where).free


def total_memory() -> float:
    """GB fitted to this computer, or 0 if unknown."""
    if sys.platform == "win32":
        import ctypes

        class Status(ctypes.Structure):
            _fields_ = [("size", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [(n, ctypes.c_ulonglong) for n in "abcdefg"]
        s = Status()
        s.size = ctypes.sizeof(s)
        return s.a / 1e9 if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)) else 0
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1e9
    except (ValueError, OSError, AttributeError):
        return 0


def suggested() -> Model:
    return MODELS["quick"]


# --- the choice

def settings() -> dict:
    try:
        found = json.loads((data_dir() / "settings.json").read_text("utf-8"))
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def remember(**changes):
    data_dir().mkdir(parents=True, exist_ok=True)
    (data_dir() / "settings.json").write_text(json.dumps({**settings(), **changes}), "utf-8")


def choices() -> list[Model]:
    return [*MODELS.values(), ONLINE]


def chosen() -> Model | None:
    if settings().get("model") == ONLINE.key:
        return ONLINE
    return MODELS.get(settings().get("model"))


def choose(model: Model):
    remember(model=model.key)
