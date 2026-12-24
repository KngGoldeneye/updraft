"""The action language. The model writes one JSON object per line, so each action
can run as soon as its line is complete, while the model is still writing."""
from __future__ import annotations

import json
from dataclasses import dataclass, field

POINT, NUM, STR = "point", "num", "str"
# action: {field: (type, required)}
SPEC: dict[str, dict[str, tuple[str, bool]]] = {
    "click": {"x": (POINT, True), "y": (POINT, True), "on": (STR, True),
              "button": (STR, False), "count": (NUM, False), "hold": (STR, False)},
    "move": {"x": (POINT, True), "y": (POINT, True)},
    "drag": {"x": (POINT, True), "y": (POINT, True), "x2": (POINT, True), "y2": (POINT, True),
             "on": (STR, False)},
    "scroll": {"x": (POINT, True), "y": (POINT, True), "dy": (NUM, False), "dx": (NUM, False)},
    "type": {"text": (STR, True)},
    "key": {"keys": (STR, True)},
    "wait": {"s": (NUM, False)},
    "say": {"text": (STR, True)},
    "circle": {"x": (POINT, True), "y": (POINT, True), "r": (POINT, False), "text": (STR, False)},
    "box": {"x": (POINT, True), "y": (POINT, True), "x2": (POINT, True), "y2": (POINT, True),
            "text": (STR, False)},
    "arrow": {"x": (POINT, True), "y": (POINT, True), "x2": (POINT, True), "y2": (POINT, True),
              "text": (STR, False)},
    "clear": {},
    "style": {"color": (STR, False), "background": (STR, False)},
    "look": {},
    "done": {"text": (STR, False)},
    "ask": {"text": (STR, True)},
}
INPUT = {"click", "move", "drag", "scroll", "type", "key"}
DRAW = {"circle", "box", "arrow", "clear", "style"}
FINAL = {"done", "ask"}


class BadAction(ValueError):
    pass


@dataclass
class Action:
    kind: str
    args: dict = field(default_factory=dict)
    risk: str = ""    # the model's own statement of why this needs review

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return self.args.get(name)

    def brief(self) -> str:
        a = self.args
        match self.kind:
            case "click": return f"click “{a['on']}”"
            case "type": return "type “" + (a["text"][:40] + "…" if len(a["text"]) > 40 else a["text"]) + "”"
            case "key": return f"press {a['keys']}"
            case "open": return f"open {a['name']}"
            case "drag": return f"drag {a.get('on') or ''}".strip()
            case "say" | "ask" | "done": return a.get("text") or self.kind
        return self.kind


def parse(obj, size: tuple[int, int], grid: bool = False) -> Action:
    """Validate a decoded object. Points become 0..1 fractions of the screen."""
    if not isinstance(obj, dict):
        raise BadAction("each line must be a JSON object")
    kind = obj.get("a")
    if not isinstance(kind, str) or kind not in SPEC:
        raise BadAction(f"unknown action {kind!r}")
    args = {}
    for name, (typ, required) in SPEC[kind].items():
        value = obj.get(name)
        if value is None:
            if required:
                raise BadAction(f"{kind} needs {name!r}")
            continue
        if typ == STR:
            if not isinstance(value, str):
                raise BadAction(f"{kind}.{name} must be a string")
        else:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
                raise BadAction(f"{kind}.{name} must be a number")
            if typ == POINT:
                span = 1000 if grid else size[1 if name.startswith("y") else 0]
                value = value / span
                if not 0 <= value <= 1:
                    raise BadAction(f"{kind}.{name} is off screen")
        args[name] = value
    if args.get("button", "left") not in ("left", "right", "middle"):
        raise BadAction("button must be left, right or middle")
    if not 1 <= args.get("count", 1) <= 3:
        raise BadAction("count must be 1 to 3")
    risk = obj.get("risk")
    return Action(kind, args, risk if isinstance(risk, str) else ("flagged by the model" if risk else ""))


class LineReader:
    """Turns streamed text into decoded objects, tolerating code fences and prose."""

    def __init__(self):
        self.buf = ""

    def feed(self, text: str) -> list:
        self.buf += text
        *lines, self.buf = self.buf.split("\n")
        return [o for o in map(self._decode, lines) if o is not None]

    def close(self) -> list:
        last, self.buf = self._decode(self.buf), ""
        return [] if last is None else [last]

    @staticmethod
    def _decode(line: str):
        line = line.strip()
        if not line or line.startswith("```"):
            return None
        if not line.startswith("{"):
            return {"a": "say", "text": line}   # plain prose is shown to the user, never run
        try:
            return json.loads(line.rstrip(","))
        except json.JSONDecodeError as e:
            return e
