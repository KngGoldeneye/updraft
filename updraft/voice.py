"""Microphone input, on-device speech recognition, and audio playback."""
from __future__ import annotations

import base64
import hashlib
import os
import queue
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
from pathlib import Path

import numpy as np

# Kroko ASR community model by Banafo, CC BY-SA. Of 192 commands in 8 voices it got 169 exactly right,
# against 111 for the model used up to version 0.3, which was also five times the size.
NAME = "sherpa-onnx-streaming-zipformer-en-kroko-2025-08-06"
OLD = ("sherpa-onnx-streaming-zipformer-en-2023-06-26",)
URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{NAME}.tar.bz2"
SHA256 = "c8676e5ff9ac2a85296e53ee0fd4d5fb1db6770e7a7647166eeafe349ade6834"
PAUSE = 0.45          # seconds of quiet that end a phrase
STOP = re.compile(r"^(please |okay |ok |wait |no )*(stop|stop it|stop that|stop now|stop stop|cancel|cancel that|abort|hold on|be quiet|shut up)$")
YES = re.compile(r"^(yes |yeah |okay |ok )*(yes|yeah|yep|allow|allow it|allow that|go ahead|do it|approve|confirm|yes please)$")
NO = re.compile(r"^(no )*(no|nope|don't|do not|don't do it|don't do that|don't allow it|deny|no thanks|no thank you|never mind|nevermind)$")
FILLER = re.compile(r"^((um+|uh+|hm+|mm+|ah+|oh|okay|ok|so|well|thanks|thank you|right|yeah|the|a|and|you) ?)+$")


def plain(text: str) -> str:
    """Lower case, without punctuation, for comparing."""
    return " ".join(re.sub(r"[^\w' ]", " ", text.lower().replace("’", "'")).split())


def tidy(text: str) -> str:
    """What was said, the way it would be typed."""
    text = " ".join(text.split())
    text = re.sub(r"\s+dot\s+(com|org|net|io|co|gov|edu|uk|de|app|dev)\b", r".\1", text, flags=re.I)
    return re.sub(r"(?<=\w)[.,]$", "", text)


class VoiceError(RuntimeError):
    pass


def cache_dir() -> Path:
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "updraft"


NEEDED = ("tokens.txt", "encoder.onnx", "decoder.onnx", "joiner.onnx")


def have_model() -> bool:
    return all((cache_dir() / NAME / n).is_file() for n in NEEDED)


def available() -> bool:
    """Whether the libraries for voice are installed. Downloads nothing."""
    from importlib.util import find_spec
    return bool(find_spec("sounddevice") and find_spec("sherpa_onnx"))


def fetch(url: str, sha256: str, to: Path, percent):
    """Download one file, and keep it only if it is exactly the one expected."""
    to.parent.mkdir(parents=True, exist_ok=True)
    part = to.with_name(to.name + ".part")
    digest, got, shown = hashlib.sha256(), 0, -1
    try:
        with urllib.request.urlopen(url, timeout=30) as r, open(part, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            while chunk := r.read(1 << 20):
                f.write(chunk)
                digest.update(chunk)
                got += len(chunk)
                if total and (pct := got * 100 // total) // 5 != shown:
                    shown = pct // 5
                    percent(pct)
        if digest.hexdigest() != sha256:
            raise VoiceError("The download was damaged. Please try again.")
        part.replace(to)
    except OSError as e:
        raise VoiceError("I can’t download that. Check your internet connection and try again.") from e
    finally:
        part.unlink(missing_ok=True)


def ensure_model(report=lambda text: None) -> Path:
    folder = cache_dir() / NAME
    if have_model():
        return folder
    archive, staging = cache_dir() / (NAME + ".tar.bz2"), cache_dir() / (NAME + ".tmp")
    fetch(URL, SHA256, archive, lambda pct: report(f"Downloading speech recognition, {pct}%"))
    try:
        with tarfile.open(archive) as tar:
            tar.extractall(staging, [m for m in tar if m.name in {f"{NAME}/{n}" for n in NEEDED}], filter="data")
        shutil.rmtree(folder, ignore_errors=True)
        (staging / NAME).rename(folder)
        for name in OLD:                # nothing uses these any more
            shutil.rmtree(cache_dir() / name, ignore_errors=True)
    except OSError as e:
        raise VoiceError(f"I could not unpack speech recognition: {e}") from e
    finally:
        archive.unlink(missing_ok=True)
        shutil.rmtree(staging, ignore_errors=True)
    return folder


class Recognizer:
    """Streaming English speech to text.

    `on_partial` gets the words so far, several times a second, while the user is still talking.
    `on_phrase` gets the whole phrase at a pause. After only a very short quiet, `complete` is asked
    whether the words already make a whole command; if so there is no need to wait for a real pause.
    """

    BLOCK = 512
    PEEK = 0.4              # seconds between looks at what has been said so far
    HUSH = 0.2              # a quiet this short may already be the end

    def __init__(self, folder: Path, on_partial, on_phrase, complete=lambda text: False, on_start=lambda: None):
        try:
            import sherpa_onnx
        except ImportError as e:
            raise VoiceError("voice needs an extra: pip install 'updraft[voice]'") from e
        self.rec = sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens=str(folder / "tokens.txt"), encoder=str(folder / "encoder.onnx"),
            decoder=str(folder / "decoder.onnx"), joiner=str(folder / "joiner.onnx"),
            num_threads=1, sample_rate=16000, feature_dim=80)

        def detector(silence):
            cfg = sherpa_onnx.VadModelConfig()
            cfg.silero_vad.model = str(Path(__file__).with_name("assets") / "silero_vad.onnx")
            cfg.silero_vad.min_silence_duration = silence
            cfg.silero_vad.min_speech_duration = 0.1
            cfg.silero_vad.threshold = 0.45
            cfg.sample_rate = 16000
            return sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=30)
        self.pause, self.hush = detector(PAUSE), detector(self.HUSH)
        self.on_partial, self.on_phrase, self.complete, self.on_start = on_partial, on_phrase, complete, on_start
        self.rest = np.zeros(0, np.float32)
        self.before: list = []              # the half second before speech was noticed
        self.sound: list | None = None      # the phrase being said
        self.last, self.peeked, self.hushed = "", 0, False

    def feed(self, samples: np.ndarray):
        """16 kHz mono, -1 to 1, in pieces of any size."""
        samples = np.concatenate([self.rest, samples])
        whole = len(samples) // self.BLOCK * self.BLOCK
        self.rest = samples[whole:]
        for i in range(0, whole, self.BLOCK):
            self._block(samples[i:i + self.BLOCK])

    @staticmethod
    def _talking(vad, block) -> bool:
        vad.accept_waveform(block)
        while not vad.empty():
            vad.pop()
        return vad.is_speech_detected()

    def _block(self, block):
        talking, close = self._talking(self.pause, block), self._talking(self.hush, block)
        if self.sound is None:
            self.before = [*self.before, block][-16:]
            if talking:
                self.sound, self.before = self.before, []
                self.last, self.peeked, self.hushed = "", 0, False
                self.on_start()
            return
        self.sound.append(block)
        length = len(self.sound) * self.BLOCK / 16000
        if not talking or length > 25:
            return self._end(self._words())
        if close:
            self.hushed = False
            # Long phrases take longer to go over, so look less often.
            if length - self.peeked > max(self.PEEK, length / 12):
                self.peeked = length
                text = self._words()
                if text and text != self.last:
                    self.last = text
                    self.on_partial(text)
        elif not self.hushed:
            self.hushed = True
            text = self._words()
            if text and self.complete(text):
                self.pause.reset()
                self.hush.reset()
                self._end(text)

    def heard_sound(self) -> np.ndarray:
        """The phrase being said, as sound. For on_partial, on_phrase and complete to look into."""
        return np.concatenate(self.sound) if self.sound else np.zeros(0, np.float32)

    def _end(self, text: str):
        if text:
            self.on_phrase(text)
        self.sound = None

    def _words(self) -> str:
        """Everything said in this phrase so far. The model hears in long gulps; silence in one go
        after the sound makes it say all it knows now, not in another second."""
        stream = self.rec.create_stream()
        stream.accept_waveform(16000, np.concatenate([*self.sound, np.zeros(24000, np.float32)]))
        stream.input_finished()
        while self.rec.is_ready(stream):
            self.rec.decode_stream(stream)
        return self.rec.get_result(stream).strip()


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
            hint = " Check that one is plugged in, and that Settings > Privacy & security > Microphone lets desktop apps use it." \
                if sys.platform == "win32" else ""
            raise VoiceError(f"I can’t open the microphone.{hint}") from e
        threading.Thread(target=self._pump, name="mic", daemon=True).start()

    def _pump(self):
        while True:
            self.sink(self.q.get())

    def close(self):
        self.input.close()


class Speaker:
    """Reads replies aloud with the voice built into Windows, so there is nothing to download."""

    SCRIPT = """Add-Type -AssemblyName System.Speech
$v = New-Object System.Speech.Synthesis.SpeechSynthesizer
$v.Rate = 1
if ($env:UPDRAFT_VOICE_FILE) { $v.SetOutputToWaveFile($env:UPDRAFT_VOICE_FILE) }
[Console]::Out.WriteLine('ready')
while ($null -ne ($line = [Console]::In.ReadLine())) {
  $v.SpeakAsyncCancelAll()
  if ($line) { $null = $v.SpeakAsync([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($line))) }
}
$v.SpeakAsyncCancelAll(); $v.Dispose()"""

    def __init__(self):
        self.proc, self.until = None, 0.0
        self.lock = threading.Lock()

    @staticmethod
    def available() -> bool:
        return sys.platform == "win32"

    def warm(self):
        """Start the voice now, so the first reply is not late."""
        with self.lock:
            if self.proc or not self.available():
                return
            encoded = base64.b64encode(self.SCRIPT.encode("utf-16-le")).decode()
            self.proc = subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                                         stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                         text=True, creationflags=subprocess.CREATE_NO_WINDOW)

    def _send(self, line: str):
        try:
            self.proc.stdin.write(line + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError, AttributeError):
            self.proc = None

    def say(self, text: str):
        text = re.sub(r"[“”*_`]", "", text)[:300]
        self.warm()
        self._send(base64.b64encode(text.encode()).decode())
        # Windows does not say when it has finished, so allow for a slow reader.
        self.until = time.monotonic() + 0.8 + len(text) * 0.075

    @property
    def speaking(self) -> bool:
        return time.monotonic() < self.until

    def hush(self):
        if self.speaking:
            self.until = 0.0
            self._send("")

    def close(self):
        if self.proc:
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            self.proc = None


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
