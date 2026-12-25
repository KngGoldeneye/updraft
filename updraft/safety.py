"""Local rules that decide which actions need the user's approval first.

These run on this machine and do not depend on the model behaving: the model can
add a review by setting "risk", but it cannot remove one.
"""
from __future__ import annotations

import re

from .actions import Action

RISKY_LABEL = re.compile(
    r"\b(send|reply all|post|publish|tweet|share|submit|pay|buy|purchase|order|check ?out|subscribe|"
    r"transfer|donate|book|delete|remove|erase|discard|empty (the )?(trash|bin|recycle)|format|reset|"
    r"uninstall|sign (the )?(document|contract)|authori[sz]e|grant|allow|accept|agree|"
    r"don'?t save|overwrite|replace|deactivate|close account|merge|deploy)\b", re.I)

RISKY_COMMAND = re.compile(
    r"(\brm\s|\brmdir\b|\bsudo\b|\bsu\s|\bdd\s+if=|\bmkfs|\bshutdown\b|\breboot\b|\bkill(all)?\b|"
    r"\bgit\s+(push|reset\s+--hard|clean)|\b(curl|wget)\b.*\|\s*\w*sh\b|\bchmod\s+-R|\bchown\s+-R|"
    r"\bdel\s+/|\bformat\s+\w:|\bRemove-Item\b|\bdrop\s+(table|database)\b|\btruncate\s+table\b|"
    r"\b(npm|twine|cargo)\s+publish\b|:\(\)\s*\{|\bfind\b.*-delete\b|>\s*/dev/sd)", re.I)

# Choosing one of these only shows something: a document called "order form", the Format menu, a Replace dialog.
ONLY_SHOWS = {"listitem", "treeitem", "tab", "edit", "document", "combobox", "slider", "text", "cell"}
# ...unless that is all it says: some programs make their menus out of list items.
A_DEED = re.compile(RISKY_LABEL.pattern + r"(?: (?:now|all|this|it|for ever|forever|permanently|file|files|item|items|message|chat|email|account|everyone|changes))*(?:\.\.\.|…)?$", re.I)
MENUS = re.compile(r"^(?:format|replace|share|find and replace|format painter|sort order|reset zoom|bookmarks?|address book)(?:\.\.\.|…)?$", re.I)

MODS = {"cmd": "ctrl", "command": "ctrl", "meta": "ctrl", "super": "ctrl", "win": "ctrl", "control": "ctrl",
        "return": "enter", "del": "delete", "option": "alt"}
RISKY_KEYS = {
    frozenset(("ctrl", "enter")): "this shortcut usually sends a message",
    frozenset(("shift", "delete")): "this shortcut deletes permanently",
    frozenset(("ctrl", "backspace")): "this shortcut can delete a file",
    frozenset(("ctrl", "shift", "backspace")): "this shortcut can empty the trash",
    frozenset(("ctrl", "alt", "delete")): "this is a system shortcut",
}


class Gate:
    def __init__(self):
        self.typed = ""    # what has been typed since the last Enter

    def review(self, a: Action) -> str:
        """Why this action needs approval, or '' if it can run."""
        if a.risk:
            return a.risk
        if (a.role in ONLY_SHOWS and not A_DEED.match(a.on or "")) or (a.role and a.on and MENUS.match(a.on)):
            pass
        elif a.kind in ("click", "drag") and a.on and (m := RISKY_LABEL.search(a.on)):
            return f"“{m.group(0)}” may be hard to undo"
        if a.kind == "type":
            line = self.typed + a.text
            if ("\n" in a.text or "\r" in a.text) and RISKY_COMMAND.search(line):
                return "this runs a command that may be hard to undo"
        if a.kind == "key":
            keys = split_keys(a.keys)
            if why := RISKY_KEYS.get(frozenset(keys)):
                return why
            if "enter" in keys and RISKY_COMMAND.search(self.typed):
                return "this runs a command that may be hard to undo"
        return ""

    def record(self, a: Action):
        """Call after an action has run."""
        if a.kind == "type":
            self.typed = re.split(r"[\r\n]", self.typed + a.text)[-1][-2000:]
        elif a.kind == "key" and "enter" in split_keys(a.keys):
            self.typed = ""


def split_keys(combo: str) -> list[str]:
    parts = ["+"] if combo.strip() == "+" else [p.strip().lower() for p in combo.split("+")]
    return [MODS.get(p, p) for p in parts if p]
