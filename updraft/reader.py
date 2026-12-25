"""Reading the screen as text.

Windows can describe what programs show: each button, box and label, by name and position.
A small text model can work from that list in a fraction of the time it takes any model to
look at a picture, and it points at things by name, so it cannot miss them.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from difflib import SequenceMatcher

TYPES_IN = {"edit", "document", "combobox", "spinner", "cell"}
ACTS_ON = {"button", "edit", "link", "checkbox", "radio", "tab", "menuitem", "listitem", "treeitem",
           "combobox", "slider", "spinner", "document", "splitbutton", "cell"}
MAX_ITEMS = 160
MAX_TEXT = 70
MAX_PLAIN = 2600        # letters of ordinary text kept from one window: long pages would swamp a small model
MAX_PAGE = 11000


@dataclass
class Element:
    role: str
    name: str
    box: tuple[float, float, float, float]      # left, top, right, bottom in screen pixels
    value: str = ""
    state: str = ""                             # "on", "selected", "focused", "disabled"

    @property
    def center(self):
        l, t, r, b = self.box
        return (l + r) / 2, (t + b) / 2


@dataclass
class Page:
    title: str
    items: dict[str, Element] = field(default_factory=dict)     # by the unique label the model uses
    text: str = ""


def _short(text: str, limit=MAX_TEXT) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _belongs_to(e: Element, everything: list[Element]) -> str:
    """What a repeated or nameless control is about: a label in its row, or the one just above it."""
    x, y = e.center
    best, name = 1e9, ""
    for o in everything:
        if o is e or not o.name or o.name == e.name or o.role in ("button", "checkbox", "tab", "menuitem"):
            continue
        ox, oy = o.center
        if abs(oy - y) < 12 and o.role not in ACTS_ON:          # same row: the leftmost label names it
            cost = o.box[0] / 1000
        elif 0 < y - oy < 320 and o.box[0] <= x + 40 and o.box[2] >= e.box[0] - 160 and abs(o.box[0] - e.box[0]) < 180:
            cost = 10 + (y - oy) + abs(o.box[0] - e.box[0])     # above it, as on a card
        else:
            continue
        if cost < best:
            best, name = cost, o.name
    return _short(name, 40)


def find(page: Page, name: str, exact=False) -> str | None:
    """The one label meant by `name`, if there is exactly one. `exact` forgives only spacing,
    punctuation and the odd misheard letter; otherwise the start of a name will do."""
    want = _squash(name)
    if not want:
        return None
    if want in NUMBERS and not any(_squash(label) == want for label in page.items):
        want = str(NUMBERS.index(want))         # "seven" is written 7 on a calculator
    tests = [lambda n: n == want]
    if not exact:
        tests.append(lambda n: bool(n) and (n.startswith(want) or want.startswith(n)))
    if len(want) > 4:
        tests.append(lambda n: SequenceMatcher(None, n, want).ratio() > 0.85)
    for test in tests:
        hits = [label for label in page.items if test(_squash(label))]
        if len(hits) == 1:
            return hits[0]
        if hits:
            return None
    return None


NUMBERS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve")


def _squash(text: str) -> str:
    return "".join(c for c in text.lower() if c.isalnum())


def lay_out(title: str, elements: list[Element], others: list[str] = ()) -> Page:
    """Write the window the way a person reads it: rows from the top, each from the left."""
    rows: list[list[Element]] = []
    for e in sorted(elements, key=lambda e: (e.center[1], e.box[0])):
        height = max(8, min(e.box[3] - e.box[1], 40))
        if rows and abs(e.center[1] - rows[-1][0].center[1]) < height * 0.45:
            rows[-1].append(e)
        else:
            rows.append([e])
    page, lines, plain = Page(title), [], 0
    count: dict = {}
    for e in elements:
        count[e.role, e.name] = count.get((e.role, e.name), 0) + 1
    for row in rows:
        parts, edge = [], None
        for e in sorted(row, key=lambda e: e.box[0]):
            name, value = _short(e.name), _short(e.value)
            if edge is not None and e.box[0] - edge > 32 and parts and parts[-1] != "|":
                parts.append("|")           # a wide gap: another column
            edge = max(edge or 0, e.box[2])
            if e.role not in ACTS_ON:
                if name and not (parts and name in parts[-1]) and plain < MAX_PLAIN:
                    plain += len(name)
                    parts.append(name)
                continue
            if len(page.items) >= MAX_ITEMS or sum(map(len, lines)) > MAX_PAGE:
                continue
            label = name
            if (not name or count[e.role, e.name] > 1) and (about := _belongs_to(e, elements)):
                label = f"{name} for {about}" if name else about
            label = (label or e.role).replace('"', "'").replace("\\", "/")
            unique, n = label, 2
            while unique in page.items:
                unique, n = f"{label} ({n})", n + 1
            page.items[unique] = e
            bits = [f'{e.role} "{unique}"']
            if value and value != name:
                bits.append(f"containing: {value}")
            elif e.role == "edit":
                bits.append("(empty)")
            if e.state:
                bits.append(f"({e.state})")
            parts.append(" ".join(bits))
        if parts and parts[-1] == "|":
            parts.pop()
        if parts:
            lines.append("  ".join(parts))
    page.text = f"Window: {_short(title, 90)}\n" + "\n".join(lines)
    if others:
        page.text += "\nOther open windows: " + ", ".join(_short(o, 40) for o in others)
    return page
