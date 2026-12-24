"""Microphone input, on-device speech recognition, and audio playback."""
from __future__ import annotations

import hashlib
import os
import queue
import re
import shutil
import tarfile
import threading
import urllib.request
from pathlib import Path

import numpy as np

NAME = "sherpa-onnx-streaming-zipformer-en-2023-06-26"
URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{NAME}.tar.bz2"
SHA256 = "639e25b578e9e997131402199419c13a941f8e4e198e2da1ce57dbf5cf401282"
STOP = re.compile(r"^(please )?(stop|stop it|stop stop|stop now|cancel|cancel that|abort)$", re.I)


class VoiceError(RuntimeError):
    pass


def cache_dir() -> Path:
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "updraft"


PART = "epoch-99-avg-1-chunk-16-left-128"
NEEDED = ("tokens.txt", f"encoder-{PART}.int8.onnx", f"decoder-{PART}.onnx", f"joiner-{PART}.int8.onnx")


def have_model() -> bool:
    return all((cache_dir() / NAME / n).is_file() for n in NEEDED)


def available() -> bool:
    """Whether the libraries for voice are installed. Downloads nothing."""
    from importlib.util import find_spec
    return bool(find_spec("sounddevice") and find_spec("sherpa_onnx"))


def ensure_model(report=lambda text: None) -> Path:
    folder = cache_dir() / NAME
    if have_model():
        return folder
    cache_dir().mkdir(parents=True, exist_ok=True)
    part = cache_dir() / (NAME + ".part")
    digest, got = hashlib.sha256(), 0
    try:
        with urllib.request.urlopen(URL, timeout=30) as r, open(part, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            shown = -1
            while chunk := r.read(1 << 20):
                f.write(chunk)
                digest.update(chunk)
                got += len(chunk)
                if total and (pct := got * 100 // total) // 5 != shown:
                    shown = pct // 5
                    report(f"Downloading speech recognition, {pct}%")
        if digest.hexdigest() != SHA256:
            raise VoiceError("the speech model download did not match its checksum")
        staging = cache_dir() / (NAME + ".tmp")
        with tarfile.open(part) as tar:
            # The archive also holds a larger copy of the model that Updraft does not use.
            tar.extractall(staging, [m for m in tar if m.name in {f"{NAME}/{n}" for n in NEEDED}], filter="data")
        shutil.rmtree(folder, ignore_errors=True)
        (staging / NAME).rename(folder)
    except OSError as e:
        raise VoiceError(f"could not fetch the speech model: {e}") from e
    finally:
        part.unlink(missing_ok=True)
        shutil.rmtree(cache_dir() / (NAME + ".tmp"), ignore_errors=True)
    return folder


class Recognizer:
    """Streaming English speech to text. `on_partial` fires while the user is still talking."""

    def __init__(self, folder: Path, on_partial, on_phrase):
        try:
            import sherpa_onnx
        except ImportError as e:
            raise VoiceError("voice needs an extra: pip install 'updraft[voice]'") from e
        f = PART
        self.rec = sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens=str(folder / "tokens.txt"), encoder=str(folder / f"encoder-{f}.int8.onnx"),
            decoder=str(folder / f"decoder-{f}.onnx"), joiner=str(folder / f"joiner-{f}.int8.onnx"),
            num_threads=2, sample_rate=16000, feature_dim=80, enable_endpoint_detection=True,
            rule1_min_trailing_silence=2.0,
            rule2_min_trailing_silence=0.55,    # short, so work starts at the first pause
            rule3_min_utterance_length=20)
        self.stream = self.rec.create_stream()
        self.on_partial, self.on_phrase, self.last = on_partial, on_phrase, ""

    def feed(self, samples: np.ndarray, rate: int = 16000):
        self.stream.accept_waveform(rate, samples)
        while self.rec.is_ready(self.stream):
            self.rec.decode_stream(self.stream)
        text = self.rec.get_result(self.stream).strip().lower()
        if text and text != self.last:
            self.last = text
            self.on_partial(text)
        if self.rec.is_endpoint(self.stream):
            self.rec.reset(self.stream)
            self.last = ""
            if text:
                self.on_phrase(text)


class Mic:
    """Feeds 16-bit mono audio to `sink` from a worker thread while `on` is set."""

    def __init__(self, rate: int, sink):
        try:
            import sounddevice as sd
        except (ImportError, OSError) as e:
            raise VoiceError(f"voice needs PortAudio and: pip install 'updraft[voice]' ({e})") from e
        self.on = False
        self.q: queue.Queue = queue.Queue()
        self.sink = sink

        def heard(data, *_):
            if self.on:
                self.q.put(bytes(data))

        try:
            self.input = sd.RawInputStream(samplerate=rate, channels=1, dtype="int16",
                                           blocksize=rate // 20, callback=heard)
            self.input.start()
        except sd.PortAudioError as e:
            raise VoiceError(f"cannot open the microphone: {e}") from e
        threading.Thread(target=self._pump, name="mic", daemon=True).start()

    def _pump(self):
        while True:
            self.sink(self.q.get())

    def close(self):
        self.input.close()


class Player:
    def __init__(self, rate: int):
        import sounddevice as sd
        self.buf, self.lock = bytearray(), threading.Lock()

        def fill(out, frames, *_):
            with self.lock:
                n = min(len(self.buf), len(out))
                out[:n] = bytes(self.buf[:n])
                del self.buf[:n]
            out[n:] = bytes(len(out) - n)

        self.out = sd.RawOutputStream(samplerate=rate, channels=1, dtype="int16", callback=fill)
        self.out.start()

    def play(self, pcm: bytes):
        with self.lock:
            self.buf += pcm

    def clear(self) -> int:
        with self.lock:
            n = len(self.buf)
            self.buf.clear()
            return n
