"""The double-click start used by the Windows installer.

First run: asks which free AI model to use and downloads that one. Every run: starts the bundled
llama.cpp engine on this computer, opens Updraft against it, and stops the engine on the way out.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx

from . import models
from .models import Model, data_dir

log = logging.getLogger("updraft")


class SetupError(RuntimeError):
    """Its text is shown to the user."""


class Cancelled(Exception):
    pass


def engines() -> list[Path]:
    """The fast engine first, then one without graphics drivers or the newest processor instructions."""
    if custom := os.environ.get("UPDRAFT_ENGINE"):
        return [Path(p) for p in custom.split(os.pathsep)]
    app = Path(sys.executable).resolve().parent.parent
    both = [app / "engine" / "llama-server.exe", app / "engine-safe" / "llama-server.exe"]
    return both[1:] if (data_dir() / "use-safe-engine").exists() else both


# --- model download

def download(model: Model, report, cancelled=lambda: False, transport=None):
    """Fetch the model. Interrupted downloads carry on where they stopped."""
    if models.have(model):
        return
    where = models.path(model)
    where.parent.mkdir(parents=True, exist_ok=True)
    todo = models.to_download(model)
    if models.free_space() < todo + 500_000_000:
        raise SetupError(f"There is not enough free disk space. This model needs {todo / 1e9 + 0.5:.1f} GB more.")
    part = where.with_suffix(".part")
    with httpx.Client(follow_redirects=True, timeout=30, transport=transport, verify=models.trust()) as http:
        _fetch(http, model, part, lambda got: report(got / model.size), cancelled)
    report(None)       # checking
    with open(part, "rb") as f:
        good = hashlib.file_digest(f, "sha256").hexdigest() == model.sha256
    if not good:
        part.unlink()
        raise SetupError("The download was damaged. Please try again.")
    part.replace(where)


def _fetch(http, model: Model, part: Path, report, cancelled):
    failures = 0
    while True:
        got = part.stat().st_size if part.exists() else 0
        if got > model.size:
            part.unlink()
            got = 0
        if got == model.size:
            return
        try:
            with http.stream("GET", model.url, headers={"Range": f"bytes={got}-"}) as r:
                r.raise_for_status()
                if r.status_code != 206:
                    got = 0         # the server ignored the range, so start over
                with open(part, "ab" if got else "wb") as f:
                    for chunk in r.iter_bytes(1 << 20):
                        if cancelled():
                            raise Cancelled
                        f.write(chunk)
                        got += len(chunk)
                        failures = 0
                        report(got)
        except httpx.HTTPError as e:
            log.warning("download of %s interrupted at %d: %r", model.key, got, e)
            failures += 1
            if failures >= 5:
                raise SetupError("The download stopped. Check your internet connection and try again; "
                                 "it will carry on from where it was.") from e
            for _ in range(failures * 10):
                if cancelled():
                    raise Cancelled
                time.sleep(0.2)


# --- engine

class LocalModel:
    """llama.cpp's server, reachable only from this computer and only with this run's key."""

    def __init__(self, file: Path):
        self.file, self.key, self.proc, self._job = file, secrets.token_hex(16), None, None

    def start(self, cancelled=lambda: False, patience=300):
        choices = [e for e in engines() if e.is_file()]
        if not choices:
            raise SetupError("Part of Updraft is missing. Please run the installer again.")
        for exe in choices:
            if self._try(exe, cancelled, patience):
                if exe.parent.name == "engine-safe":
                    (data_dir() / "use-safe-engine").touch()      # go straight there next time
                return self
            log.warning("%s stopped with code %s", exe.parent.name, self.proc.returncode)
        raise SetupError("The AI model could not start. This usually means there is not enough free memory; "
                         "close some programs and try again.")

    def _try(self, exe: Path, cancelled, patience) -> bool:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        args = [str(exe), "-m", str(self.file), "--host", "127.0.0.1", "--port", str(port), "-c", "8192",
                "-np", "1", "--no-ui", "--reasoning-budget", "0", *_share_the_computer(exe)]
        # The key goes through the environment, where other users cannot read it from the process list.
        env = {**os.environ, "LLAMA_API_KEY": self.key}
        # Below normal priority: whatever the person is doing always goes first.
        flags = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS if sys.platform == "win32" else 0
        with open(data_dir() / f"{exe.parent.name}.log", "wb") as out:
            self.proc = subprocess.Popen(args, env=env, cwd=exe.parent, stdin=subprocess.DEVNULL,
                                         stdout=out, stderr=out, creationflags=flags)
        self._job = _die_with_us(self.proc)
        end = time.monotonic() + patience
        while time.monotonic() < end:
            if cancelled():
                self.stop()
                raise Cancelled
            if self.proc.poll() is not None:
                return False
            try:
                if httpx.get(self.url + "/health", timeout=2).status_code == 200:
                    return True
            except httpx.HTTPError:
                pass
            time.sleep(0.3)
        self.stop()
        raise SetupError("The AI model took too long to start.")

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()


REAL_GPU = re.compile(r"nvidia|geforce|quadro|\brtx\b|radeon (rx|pro)|\barc\b.*\b[ab]\d{3}", re.I)


def _share_the_computer(exe: Path) -> list[str]:
    """Settings that leave the computer usable while the model thinks."""
    cores = os.cpu_count() or 2
    if sys.platform == "win32":
        from .windows import physical_cores
        cores = physical_cores()
    args = ["-t", str(max(2, min(cores - 1, 8)))]         # leave a core alone, unless there are only two
    try:
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        found = subprocess.run([str(exe), "--list-devices"], capture_output=True, text=True, timeout=15, creationflags=flags)
        devices = found.stdout + found.stderr
    except (OSError, subprocess.SubprocessError):
        devices = ""
    if not REAL_GPU.search(devices):
        # Graphics built into the processor also draw the desktop; using them makes everything stutter.
        args += ["--device", "none"]
    return args


def _die_with_us(proc):
    """Windows: tie the engine to us, so a crash cannot leave it holding gigabytes of memory."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes as w

    class Basic(ctypes.Structure):
        _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", w.DWORD), ("c", ctypes.c_size_t),
                    ("d", ctypes.c_size_t), ("e", w.DWORD), ("f", ctypes.c_size_t), ("g", w.DWORD), ("h", w.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("basic", Basic), ("io", ctypes.c_uint64 * 6), ("m", ctypes.c_size_t * 4)]

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = w.HANDLE
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
    k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    job = k.CreateJobObjectW(None, None)
    info = Extended()
    info.basic.LimitFlags = 0x2000      # KILL_ON_JOB_CLOSE
    if not (job and k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
            and k.AssignProcessToJobObject(job, int(proc._handle))):
        log.warning("could not tie the engine to this process: %d", ctypes.get_last_error())
    return job      # kept open for as long as we live


# --- window

def prepare(ask: bool) -> tuple[Model, LocalModel | None] | None:
    """Choose if needed, download if needed, and start the engine; the online model has none.
    None if the user cancels."""
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QDialog

    from .setup_window import SetupWindow

    class News(QObject):
        text = Signal(str, str)
        progress = Signal(int)
        failed = Signal(str)
        ready = Signal()

    news, stop, result, threads = News(), threading.Event(), [], []
    box = SetupWindow()

    def work(model: Model):
        try:
            if not models.have(model):
                news.text.emit(f"Downloading {model.full_name}", "This happens once. You can close this and carry on later.")
                shown = [-1]

                def report(part):
                    value = -1 if part is None else int(part * 1000)
                    if value != shown[0]:
                        shown[0] = value
                        news.progress.emit(value)
                download(model, report, stop.is_set)
            news.progress.emit(-1)
            news.text.emit(f"Starting {model.full_name}", "It runs on this computer, so nothing on your screen leaves it.")
            result.append((model, LocalModel(models.path(model)).start(stop.is_set)))
            news.ready.emit()
        except Cancelled:
            pass
        except Exception as e:
            log.exception("setup failed")
            news.failed.emit(str(e) if isinstance(e, SetupError) else f"Something went wrong: {e}")

    def begin(model: Model):
        models.choose(model)
        if model == models.ONLINE:
            result.append((model, None))
            box.accept()
            return
        box.work_on(model)
        threads.append(threading.Thread(target=work, args=(model,), daemon=True))
        threads[-1].start()

    news.text.connect(box.say)
    news.progress.connect(box.progress)
    news.failed.connect(box.failed)
    news.ready.connect(box.accept)
    box.picked.connect(begin)
    now = models.chosen()
    if ask or not now or (now == models.ONLINE and not models.have(now)):
        box.pick(now or models.suggested())
    else:
        begin(now)
    done = box.exec() == QDialog.DialogCode.Accepted
    stop.set()
    if not done:
        if threads:
            threads[-1].join(10)
        if result and result[0][1]:
            result[0][1].stop()
        return None
    return result[0]


def local_brain(engine: LocalModel, model: Model):
    """Talks to the engine on this computer, and starts it again if it has fallen over."""
    from .brains import HttpBrain
    from .config import Config

    class Brain(HttpBrain):
        def __init__(self):
            super().__init__(Config(backend="custom", base_url=engine.url + "/v1", model=model.full_name))
            self.tell = lambda text: None

        async def stream(self, system, history, extra=None):
            if engine.proc.poll() is not None:
                log.warning("the engine stopped with code %s; starting it again", engine.proc.returncode)
                self.tell("The AI model stopped. Starting it again…")
                await asyncio.to_thread(engine.start)
                self.cfg.base_url = engine.url + "/v1"
            async for text in super().stream(system, history, extra):
                yield text
    os.environ["UPDRAFT_API_KEY"] = engine.key
    return Brain()


def online_brain(started: list):
    """The online model, with whatever is on this computer behind it."""
    from .online import BoostBrain, GroqBrain, load_key

    async def local():
        ready = [m for m in models.MODELS.values() if models.have(m)]
        if not ready:
            return None
        engine = LocalModel(models.path(ready[0]))
        started.append(engine)
        await asyncio.to_thread(engine.start)
        return local_brain(engine, ready[0])
    return BoostBrain(GroqBrain(load_key()), local, lambda text: None)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    home = data_dir()
    home.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("XDG_CACHE_HOME", str(home / "models"))     # the speech model, so uninstalling removes it
    logging.basicConfig(filename=home / "updraft.log", filemode="w", level=logging.WARNING,
                        format="%(asctime)s %(message)s")
    if sys.stdout is None or sys.stderr is None:      # started without a console
        sys.stdout = sys.stderr = open(home / "output.log", "w", encoding="utf-8", buffering=1)

    if sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.SetErrorMode(0x8003)     # an engine crash is handled here, not in a system dialog

    from PySide6.QtCore import QLockFile
    from PySide6.QtWidgets import QApplication, QMessageBox
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Updraft")
    app.setQuitOnLastWindowClosed(False)
    from .look import icon
    app.setWindowIcon(icon())
    lock = QLockFile(str(home / "running.lock"))
    if not lock.tryLock(100):
        QMessageBox.information(None, "Updraft", "Updraft is already open.")
        return 0
    started: list[LocalModel] = []
    ask = "--choose" in argv
    try:
        from . import config
        from .app import CHANGE_MODEL, run_ui
        while True:
            before = models.chosen()
            ready = prepare(ask)
            if not ready:
                if not (ask and before and models.have(before)):
                    return 0
                models.choose(before)      # changed their mind: carry on with the model they had
                ask = False
                continue
            model, engine = ready
            settings = {"backend": "custom", "read": True, "model": model.full_name, "fps": 5.0}
            if engine:
                started.append(engine)
                code = run_ui(config.load({**settings, "base_url": engine.url + "/v1"}), can_change_model=True,
                              brain=local_brain(engine, model))
            else:
                code = run_ui(config.load({**settings, "base_url": "online"}), can_change_model=True, brain=online_brain(started))
            while started:
                started.pop().stop()
            if code != CHANGE_MODEL:
                return code
            ask = True
    except Exception as e:
        log.exception("stopped")
        QMessageBox.critical(None, "Updraft", f"Updraft had to stop.\n\n{e}\n\nDetails are in {home / 'updraft.log'}")
        return 1
    finally:
        for engine in started:
            engine.stop()


if __name__ == "__main__":
    sys.exit(main())
