"""The double-click start used by the Windows installer.

First run: downloads the free model. Every run: starts the bundled llama.cpp engine on
this computer, opens Updraft against it, and stops the engine again on the way out.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path

import certifi
import httpx

REPO, MODEL = "ai/qwen3-vl", "qwen3-vl-4b-instruct"
# name: (sha256, size). Files come from Docker Hub, which hosts them without an account.
FILES = {
    "model.gguf": ("a5563711a524defc06d67438a497ce4ba9a0fb126f28456a9f207e2ad104eb75", 2546342176),
    "mmproj.gguf": ("1b9f4e92f0fbda14d7d7b58baed86039b8a980fe503d9d6a9393f25c0028f1fc", 836180640),
}
log = logging.getLogger("updraft")


class SetupError(RuntimeError):
    """Its text is shown to the user."""


class Cancelled(Exception):
    pass


def data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(base) / "Updraft"


def engines() -> list[Path]:
    """The fast engine first, then one without graphics drivers or the newest processor instructions."""
    if custom := os.environ.get("UPDRAFT_ENGINE"):
        return [Path(p) for p in custom.split(os.pathsep)]
    app = Path(sys.executable).resolve().parent.parent
    both = [app / "engine" / "llama-server.exe", app / "engine-safe" / "llama-server.exe"]
    return both[1:] if (data_dir() / "use-safe-engine").exists() else both


# --- model download

def missing(folder: Path) -> list[str]:
    return [n for n, (_, size) in FILES.items()
            if not (folder / n).is_file() or (folder / n).stat().st_size != size]


def _trust() -> ssl.SSLContext:
    """The system's trusted certificates as well as the bundled ones: antivirus programs and
    office networks that scan web traffic add their own to the system."""
    ctx = ssl.create_default_context()
    ctx.load_verify_locations(certifi.where())
    return ctx


def download(folder: Path, report, cancelled=lambda: False, transport=None):
    """Fetch what is missing. Interrupted downloads carry on where they stopped."""
    folder.mkdir(parents=True, exist_ok=True)
    need = missing(folder)
    parts = {n: folder / (n + ".part") for n in need}
    have = {n: p.stat().st_size if p.exists() else 0 for n, p in parts.items()}
    todo = sum(FILES[n][1] - min(have[n], FILES[n][1]) for n in need)
    if shutil.disk_usage(folder).free < todo + 500_000_000:
        raise SetupError(f"There is not enough free disk space. Updraft needs about {todo / 1e9 + 0.5:.0f} GB.")
    total = sum(size for _, size in FILES.values())
    base = sum(size for n, (_, size) in FILES.items() if n not in need)
    with httpx.Client(follow_redirects=True, timeout=30, transport=transport, verify=_trust()) as http:
        for name in need:
            _fetch(http, name, parts[name], lambda got: report((base + got) / total), cancelled)
            report(None)       # checking
            sha, size = FILES[name]
            with open(parts[name], "rb") as f:
                good = hashlib.file_digest(f, "sha256").hexdigest() == sha
            if not good:
                parts[name].unlink()
                raise SetupError("The download was damaged. Please try again.")
            parts[name].replace(folder / name)
            base += size


def _fetch(http, name, part: Path, report, cancelled):
    sha, size = FILES[name]
    failures = 0
    while True:
        got = part.stat().st_size if part.exists() else 0
        if got > size:
            part.unlink()
            got = 0
        if got == size:
            return
        try:
            token = http.get("https://auth.docker.io/token", params={
                "service": "registry.docker.io", "scope": f"repository:{REPO}:pull"}).raise_for_status().json()["token"]
            headers = {"Authorization": f"Bearer {token}", "Range": f"bytes={got}-"}
            with http.stream("GET", f"https://registry-1.docker.io/v2/{REPO}/blobs/sha256:{sha}", headers=headers) as r:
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
        except (httpx.HTTPError, ValueError, KeyError) as e:
            log.warning("download of %s interrupted at %d: %r", name, got, e)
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

    def __init__(self, folder: Path):
        self.folder, self.key, self.proc, self._job = folder, secrets.token_hex(16), None, None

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
        args = [str(exe), "-m", str(self.folder / "model.gguf"), "--mmproj", str(self.folder / "mmproj.gguf"),
                "--host", "127.0.0.1", "--port", str(port), "-c", "8192", "-np", "1", "--no-ui"]
        # The key goes through the environment, where other users cannot read it from the process list.
        env = {**os.environ, "LLAMA_API_KEY": self.key}
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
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

def prepare(app, voice: bool) -> LocalModel | None:
    """Show progress until the model is ready. None if the user cancels."""
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QDialog

    from .setup_window import SetupWindow

    class News(QObject):
        text = Signal(str, str)
        progress = Signal(int)
        failed = Signal(str)
        ready = Signal()

    folder = data_dir() / "models"
    news, stop, result = News(), threading.Event(), []

    def work():
        try:
            if missing(folder):
                news.text.emit("Downloading the AI model",
                               "This happens once. You can close this and carry on later.")
                shown = [-1]

                def report(part):
                    value = -1 if part is None else int(part * 1000)
                    if value != shown[0]:
                        shown[0] = value
                        news.progress.emit(value)
                download(folder, report, stop.is_set)
            if voice:
                from .voice import ensure_model
                news.progress.emit(-1)
                news.text.emit("Downloading speech recognition", "310 MB. This happens once.")
                ensure_model()
            news.progress.emit(-1)
            news.text.emit("Starting the AI model", "It runs on this computer, so nothing on your screen leaves it.")
            result.append(LocalModel(folder).start(stop.is_set))
            news.ready.emit()
        except Cancelled:
            pass
        except Exception as e:
            log.exception("setup failed")
            known = isinstance(e, SetupError) or type(e).__name__ == "VoiceError"
            news.failed.emit(str(e) if known else f"Something went wrong: {e}")

    box = SetupWindow(sum(size for _, size in FILES.values()))
    threads = []

    def begin():
        box.working()
        threads.append(threading.Thread(target=work, daemon=True))
        threads[-1].start()

    news.text.connect(box.say)
    news.progress.connect(box.progress)
    news.failed.connect(box.failed)
    news.ready.connect(box.accept)
    box.again.clicked.connect(begin)
    begin()
    done = box.exec() == QDialog.DialogCode.Accepted
    stop.set()
    if not done:
        threads[-1].join(10)
        if result:
            result[0].stop()
        return None
    return result[0]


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
    voice = "--voice" in argv
    model = None
    try:
        model = prepare(app, voice)
        if not model:
            return 0
        os.environ["UPDRAFT_API_KEY"] = model.key
        from . import config
        from .app import run_ui
        cfg = config.load({"backend": "custom", "base_url": model.url + "/v1", "model": MODEL,
                           "voice": voice or None, "max_side": 1280})
        return run_ui(cfg)
    except Exception as e:
        log.exception("stopped")
        QMessageBox.critical(None, "Updraft", f"Updraft had to stop.\n\n{e}\n\nDetails are in {home / 'updraft.log'}")
        return 1
    finally:
        if model:
            model.stop()


if __name__ == "__main__":
    sys.exit(main())
