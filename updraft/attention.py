"""Deciding whether words were meant for Updraft: by its name, by whose voice it is, and by what was said."""
from __future__ import annotations

import base64
import re
import threading
from difflib import SequenceMatcher

import numpy as np

from . import models
from .spoken import VERBS
from .voice import VoiceError, cache_dir, fetch, louder

# --- its name

GREETING = {"hey", "hay", "hi", "hello", "ok", "okay", "yo", "dear"}


def _squash(text: str) -> str:
    return "".join(c for c in text.lower() if c.isalnum())


def address(text: str, names: list[str]) -> str | None:
    """What is left once the name is taken off, or None if it was not addressed.
    `names` holds the name and the ways the recogniser has misheard it before."""
    wanted = [w for w in map(_squash, names) if w]
    words = text.split()
    skip = 0
    while skip < len(words) - 1 and _squash(words[skip]) in GREETING:
        skip += 1

    def is_name(part):
        heard = _squash("".join(part))
        return any(heard == w or (len(w) > 3 and abs(len(heard) - len(w)) < 3 and SequenceMatcher(None, heard, w).ratio() >= 0.8)
                   for w in wanted)
    for n in (1, 2, 3):                     # "up draft" is how it is sometimes heard
        if len(words) >= skip + n and is_name(words[skip:skip + n]):
            return " ".join(words[skip + n:]).lstrip(" ,.!?")
    for n in (1, 2, 3):
        if len(words) > n and is_name(words[-n:]):
            return " ".join(words[:-n]).rstrip(" ,")
    return None


# --- what was said

ASKING = re.compile(r"^(?:(?:hey|hi|so|um+|uh+|oh|and|then|well|right|okay|ok|please|just|now|also|next(?=,)|first|"
                    r"can you|could you|would you|will you|i want you to|i need you to|i'd like you to|i want to|i'd like to|let's|"
                    r"go ahead and)[, ]+)*", re.I)
DOING = re.compile(rf"^(?:{VERBS}|next|previous|back|forward|louder|quieter|bigger|smaller|full screen|dictate|read|expand|collapse|"
                   r"highlight|restart|shuffle|skip|stop|resume|book|order|buy|call|email|post|reply|forward|attach|upload|"
                   r"calculate|translate|summari[sz]e|draw|use|join|leave|connect|disconnect|dim|brighten|lock|unlock|enable|disable)\b", re.I)
SAYING = re.compile(r"^(?:type|write|dictate|enter|search|look up|tell(?! me)|say|message|reply|email|send|post|insert|add)\b", re.I)
PEOPLE = re.compile(r"\b(?:your|you're|yours|we|we're|we'll|us|he|he's|she|she's|him|they|they're|them|mum|mom|dad|honey|darling|guys)\b", re.I)

# Things about the house rather than the computer. "Open the window" on its own means the glass one.
HOUSE = re.compile(r"\b(?:door|doors|dog|cat|dishes|dishwasher|washing|laundry|bins?|shoes|coat|jacket|socks|oven|stove|kettle|fridge|"
                   r"coffee|tea|milk|water|dinner|lunch|breakfast|the table|the car|kids|baby|bed|shower|bath|toilet|kitchen|sofa|"
                   r"curtains|blinds|heating|the remote|the salt|a (?:second|sec|minute|moment)|on the phone|"
                   r"in here|out there|upstairs|downstairs|outside)\b|^open the window\b|^(?:play nicely|come on|move over|go away|go on|look (?!for|up)|check on|cut (?:it|that) out|turn around|tell me about (?:your|the))\b", re.I)


def sounds_like_a_request(text: str) -> bool:
    """An instruction, rather than people talking to each other. Errs on the side of not acting."""
    text = text.replace("’", "'").strip()
    rest = text[ASKING.match(text).end():]
    if not DOING.match(rest):
        return False
    if SAYING.match(rest) or re.match(r"(?:search|find|look up|open|play|go to)\b.*\b(?:for|called|named|website|video|song|\.\w{2,3})\b", rest, re.I):
        return True                 # in dictation and searches any words are fine
    return not (PEOPLE.search(rest) or HOUSE.search(rest))


# --- whose voice it is

VOICE_NAME = "nemo_en_titanet_small.onnx"          # NVIDIA NeMo TitaNet-S, CC BY 4.0
VOICE_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/{VOICE_NAME}"
VOICE_SHA = "ad4a1802485d8b34c722d2a9d04249662f2ece5d28a7a039063ca22f515a789e"
ALIKE = 0.32
# On recordings of 40 people, in clips of 0.8 to 3 seconds, this accepts the right person 97% of the
# time and somebody else 2% of the time.


class VoicePrint:
    """Knows one person's voice. Kept as 192 numbers, from which speech cannot be rebuilt."""

    def __init__(self, print_: np.ndarray | None = None):
        self.mine = print_
        self._net = None
        self._lock = threading.Lock()

    @classmethod
    def load(cls) -> VoicePrint:
        kept = models.settings().get("voice")
        try:
            return cls(np.frombuffer(base64.b64decode(kept), np.float32)) if kept else cls()
        except (ValueError, TypeError):
            return cls()

    def save(self):
        models.remember(voice=base64.b64encode(self.mine.astype(np.float32).tobytes()).decode())

    def prepare(self, report=lambda text: None):
        with self._lock:
            if self._net:
                return
            path = cache_dir() / VOICE_NAME
            if not path.is_file():
                fetch(VOICE_URL, VOICE_SHA, path, lambda pct: report(f"Downloading voice matching, {pct}%"))
            import sherpa_onnx
            self._net = sherpa_onnx.SpeakerEmbeddingExtractor(
                sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(path), num_threads=1))

    def measure(self, sound: np.ndarray) -> np.ndarray:
        self.prepare()
        stream = self._net.create_stream()
        stream.accept_waveform(16000, louder(sound))
        stream.input_finished()
        v = np.array(self._net.compute(stream), np.float32)
        return v / (np.linalg.norm(v) or 1)

    def learn(self, sounds: list[np.ndarray]):
        """From a few phrases. Refuses if they do not sound like one person."""
        each = np.array([self.measure(s) for s in sounds])
        whole = each.mean(0)
        whole /= np.linalg.norm(whole)
        if (each @ whole).min() < ALIKE + 0.15:
            raise VoiceError("Those did not sound like the same person. Try again somewhere quieter.")
        self.mine = whole
        self.save()

    def is_me(self, sound: np.ndarray) -> bool:
        return self.mine is None or float(self.measure(sound) @ self.mine) > ALIKE
