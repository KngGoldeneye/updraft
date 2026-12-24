"""The AI models people can choose from, and what is on this computer.

Nothing here is downloaded until it is chosen. Smaller models were tried and left out:
Qwen3.5 0.8B clicked the right thing in 1 of 10 test requests.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Model:
    key: str
    name: str              # what people see
    full_name: str         # what the makers call it; also sent to the engine
    about: str
    memory: float          # GB in use while it runs
    max_side: int          # longest side of the screen image it is given
    files: dict            # name: (sha256, size)
    repo: str = "ai/qwen3-vl"

    @property
    def size(self) -> int:
        return sum(size for _, size in self.files.values())


MODELS = {m.key: m for m in (
    Model("2b", "Small", "Qwen3-VL 2B", "@A2@", 3, 1280, {
        "model.gguf": ("e5a6163efa0760ccf173d10d933d8ddc73f4c892f3b39ec5f281c999a1c9c8be", 1129709248),
        "mmproj.gguf": ("cd5a851d3928697fa1bd76d459d2cc409b6cf40c9d9682b2f5c8e7c6a9f9630f", 819395232)}),
    Model("4b", "Medium", "Qwen3-VL 4B", "@A4@", 6, 1280, {
        "model.gguf": ("a5563711a524defc06d67438a497ce4ba9a0fb126f28456a9f207e2ad104eb75", 2546342176),
        "mmproj.gguf": ("1b9f4e92f0fbda14d7d7b58baed86039b8a980fe503d9d6a9393f25c0028f1fc", 836180640)}),
    Model("8b", "Large", "Qwen3-VL 8B", "@A8@", 9, 1280, {
        "model.gguf": ("e3d1a6e87c5cb31e054f2c3bc0dd82ffde052f613de5eef3665b7bd33c9b703e", 5148699488),
        "mmproj.gguf": ("d406d03ebabefdef86a2c86bf0c1b65f9e046f7a81c218f25de4931b46a07fc4", 1159030336)}),
)}


def data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(base) / "Updraft"


def folder(model: Model) -> Path:
    return data_dir() / "models" / model.key


def missing(model: Model) -> list[str]:
    where = folder(model)
    return [n for n, (_, size) in model.files.items()
            if not (where / n).is_file() or (where / n).stat().st_size != size]


def to_download(model: Model) -> int:
    """Bytes still to fetch, counting what an interrupted download already saved."""
    left = 0
    for name in missing(model):
        part = folder(model) / (name + ".part")
        left += model.files[name][1] - min(part.stat().st_size if part.exists() else 0, model.files[name][1])
    return left


def on_disk(model: Model) -> int:
    where = folder(model)
    return sum(f.stat().st_size for f in where.iterdir()) if where.is_dir() else 0


def remove(model: Model):
    shutil.rmtree(folder(model), ignore_errors=True)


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
    return MODELS["2b"] if 0 < total_memory() < 7.5 else MODELS["4b"]


# --- the choice

def chosen() -> Model | None:
    try:
        return MODELS.get(json.loads((data_dir() / "settings.json").read_text("utf-8")).get("model"))
    except (OSError, ValueError, AttributeError):
        return None


def choose(model: Model):
    data_dir().mkdir(parents=True, exist_ok=True)
    (data_dir() / "settings.json").write_text(json.dumps({"model": model.key}), "utf-8")


def adopt_old_download():
    """Version 0.2 kept its one model directly in the models folder."""
    old, model = data_dir() / "models", MODELS["4b"]
    if not any((old / (n + end)).is_file() for n in model.files for end in ("", ".part")):
        return
    folder(model).mkdir(parents=True, exist_ok=True)
    for name in model.files:
        for end in ("", ".part"):
            if (old / (name + end)).is_file():
                (old / (name + end)).replace(folder(model) / (name + end))
    if not chosen():
        choose(model)
