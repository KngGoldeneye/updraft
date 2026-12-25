"""Working out which window, program, folder or website a name means."""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from .instant import SITES


def matching(name: str, titles: list[tuple[int, str]]) -> int:
    """The window meant by a program's or document's name. Whole words only: Word is not Crossword."""
    want = _plain_name(name)
    if not want:
        return 0
    word = re.compile(rf"(?<!\w){re.escape(want)}(?!\w)")
    # Titles end with the program: "Letter to Sam - Word".
    ends = [(h, re.split(r" [-–—|] ", t.lower().replace("\u200b", ""))[-1]) for h, t in titles if t]
    for test in (lambda e: e == want, lambda e: bool(word.search(e))):
        for h, e in ends:
            if test(e):
                return h
    return next((h for h, t in titles if word.search(t.lower())), 0)


def _plain_name(name: str) -> str:
    return re.sub(r"^(the|my|a) | (app|program|browser|window|website|site)$", "", " ".join(name.lower().strip(" .").split()))


def choose_program(name: str, all_of_them: dict[str, str]) -> str:
    want = _plain_name(name)
    if not want:
        return ""
    joined = want.replace(" ", "")
    names = sorted(all_of_them, key=len)        # "Word" before "WordPad"
    word = re.compile(rf"(?<!\w){re.escape(want)}(?!\w)")
    tests = [lambda n: n == want, lambda n: n.replace(" ", "") == joined, lambda n: n.startswith(want + " "), lambda n: bool(word.search(n)),
             lambda n: n.startswith(want) and len(want) > 3,
             lambda n: len(joined) > 4 and SequenceMatcher(None, n.replace(" ", ""), joined).ratio() > 0.84]       # misheard
    for test in tests:
        for n in names:
            if test(n.lower()) and not re.search(r"uninstall|help|manual|readme|documentation", n, re.I):
                return n
    return ""


# Folders everybody has, wherever they really are.
FOLDERS = {"downloads": "shell:Downloads", "documents": "shell:Personal", "pictures": "shell:My Pictures", "photos folder": "shell:My Pictures",
           "music folder": "shell:My Music", "videos": "shell:My Video", "desktop folder": "shell:Desktop", "recycle bin": "shell:RecycleBinFolder",
           "trash": "shell:RecycleBinFolder", "this pc": "shell:MyComputerFolder", "my computer": "shell:MyComputerFolder",
           "computer": "shell:MyComputerFolder", "files": "shell:MyComputerFolder", "file explorer": "shell:MyComputerFolder"}


def folder(name: str) -> str:
    want = re.sub(r" folder$", "", _plain_name(name))
    return FOLDERS.get(_plain_name(name)) or FOLDERS.get(want, "")


WEB = re.compile(r"^(https?://)?([\w-]+\.)+[a-z]{2,}(/\S*)?$", re.I)


def web_address(name: str) -> str:
    """The address, if this names a website; never any other kind of link or file."""
    name = name.strip()
    if site := SITES.get(_plain_name(name)):
        return "https://" + site
    if not WEB.match(name) or re.search(r"\.(exe|bat|cmd|msi|ps1|vbs|js|scr|lnk|txt|docx?|xlsx?|pdf|png|jpe?g)$", name, re.I):
        return ""
    return name if name.lower().startswith("http") else "https://" + name
