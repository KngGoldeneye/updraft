"""Everyday commands that need no thinking: done at once, the same way every time."""
from __future__ import annotations

import re
from urllib.parse import quote_plus

from .reader import NUMBERS, Page

PLEASE = re.compile(r"^(?:(?:please|just|now|can you|could you|would you|will you|okay|ok|hey|also)[, ]+)+|[, ]+(?:please|now|for me|thanks|thank you)$", re.I)


def _said(text: str) -> str:
    text = text.strip().strip(".!?").strip()
    while (shorter := PLEASE.sub("", text).strip()) != text:
        text = shorter
    return text


# words: (keys, what was done)
SHORTCUTS = {
    "undo|undo that|undo it|take that back": ("ctrl+z", "Undid that"),
    "redo|redo that|redo it": ("ctrl+y", "Did it again"),
    "copy|copy that|copy this|copy it": ("ctrl+c", "Copied"),
    "cut|cut that|cut this|cut it": ("ctrl+x", "Cut"),
    "paste|paste it|paste that|paste here|paste it here": ("ctrl+v", "Pasted"),
    "select all|select everything|highlight everything": ("ctrl+a", "Selected everything"),
    "save|save it|save this|save that|save the file|save the document|save my work": ("ctrl+s", "Told it to save"),
    "print|print it|print this|print that|print this page": ("ctrl+p", "Opened printing"),
    "find|find on this page|search this page": ("ctrl+f", "Opened find"),
    "bold|make it bold|make that bold|bold that": ("ctrl+b", "Switched bold"),
    "italic|italics|make it italic|make that italic": ("ctrl+i", "Switched italics"),
    "underline|underline it|underline that": ("ctrl+u", "Switched underline"),
    "new tab|open a new tab|open new tab": ("ctrl+t", "Opened a new tab"),
    "close tab|close the tab|close this tab": ("ctrl+w", "Closed the tab"),
    "reopen tab|reopen the tab|reopen that tab|bring back that tab": ("ctrl+shift+t", "Brought the tab back"),
    "next tab": ("ctrl+tab", "Next tab"),
    "previous tab|last tab": ("ctrl+shift+tab", "Previous tab"),
    "go back|back|go back a page|previous page": ("alt+left", "Went back"),
    "go forward|forward": ("alt+right", "Went forward"),
    "refresh|refresh the page|refresh this page|reload|reload the page|reload this page": ("f5", "Refreshed"),
    "zoom in|zoom in a bit|make it bigger|bigger": ("ctrl+=", "Zoomed in"),
    "zoom out|zoom out a bit|make it smaller|smaller": ("ctrl+-", "Zoomed out"),
    "reset zoom|reset the zoom|normal size": ("ctrl+0", "Back to normal size"),
    "full screen|go full screen|exit full screen|leave full screen": ("f11", "Switched full screen"),
    "minimize|minimise|minimize this|minimise this|minimize the window|minimise the window|minimize this window|minimise this window|hide this window": ("win+down", "Made it smaller"),
    "maximize|maximise|maximize this|maximise this|maximize the window|maximise the window|maximize this window|maximise this window": ("win+up", "Made it larger"),
    "show the desktop|show desktop|show me the desktop|go to the desktop|minimize everything|minimise everything|hide everything": ("win+d", "Showed the desktop"),
    "switch window|switch windows|next window|switch app|switch apps|switch back|previous window": ("alt+tab", "Switched windows"),
    "take a screenshot|screenshot|take a screen shot|capture the screen": ("win+shift+s", "Drag over what you want to capture"),
    "volume up|turn it up|turn up the volume|turn the volume up|louder|make it louder|turn up the sound|turn the sound up": ("volume_up*5", "Turned it up"),
    "volume down|turn it down|turn down the volume|turn the volume down|quieter|make it quieter|turn down the sound|turn the sound down": ("volume_down*5", "Turned it down"),
    "mute|unmute|mute it|unmute it|mute the sound|unmute the sound|mute the volume|turn off the sound|turn the sound off": ("volume_mute", "Switched the sound"),
    "pause|play|resume|pause the music|play the music|pause the video|play the video|resume the music|stop the music|stop the video|pause it|play it|pause this|play this": ("media_play_pause", "Done"),
    "next song|next track|skip|skip this song|skip this|play the next song": ("media_next", "Next one"),
    "previous song|previous track|last song|play the last song": ("media_previous", "Previous one"),
}
_WHOLE = {phrase: what for phrases, what in SHORTCUTS.items() for phrase in phrases.split("|")}



def is_everyday(said: str) -> bool:
    """Whether words overheard in a room are one of these. A lone "back" or "skip" is too likely to be talk."""
    low = " ".join(re.sub(r"[,.]", " ", _said(said).lower()).split())
    return low in _WHOLE and (" " in low or low in ("louder", "quieter", "mute", "unmute", "undo", "screenshot"))


KEY_WORDS = {"enter": "enter", "return": "enter", "escape": "esc", "esc": "esc", "tab": "tab", "space": "space", "space bar": "space",
             "spacebar": "space", "backspace": "backspace", "delete": "delete", "up": "up", "down": "down", "left": "left",
             "right": "right", "up arrow": "up", "down arrow": "down", "left arrow": "left", "right arrow": "right",
             "page up": "page_up", "page down": "page_down", "home": "home", "end": "end", "windows": "win", "windows key": "win",
             **{f"f{n}": f"f{n}" for n in range(1, 13)}, **{f"f {n}": f"f{n}" for n in range(1, 13)}}
MODIFIERS = {"control": "ctrl", "ctrl": "ctrl", "shift": "shift", "alt": "alt", "windows": "win", "win": "win"}
TIMES = {"once": 1, "twice": 2, "three times": 3, "four times": 4, "five times": 5}

SITES = {"youtube": "youtube.com", "google": "google.com", "gmail": "mail.google.com", "google maps": "google.com/maps",
         "maps": "google.com/maps", "google docs": "docs.google.com", "google drive": "drive.google.com", "facebook": "facebook.com",
         "instagram": "instagram.com", "netflix": "netflix.com", "amazon": "amazon.com", "twitter": "x.com", "reddit": "reddit.com",
         "wikipedia": "wikipedia.org", "github": "github.com", "chatgpt": "chatgpt.com", "claude": "claude.ai", "tiktok": "tiktok.com",
         "ebay": "ebay.com", "linkedin": "linkedin.com", "twitch": "twitch.tv", "pinterest": "pinterest.com", "bing": "bing.com",
         "whatsapp web": "web.whatsapp.com", "disney plus": "disneyplus.com", "bbc news": "bbc.com/news"}

WEB_SEARCH = re.compile(r"^(?:google (?!maps|docs|drive|chrome)|(?:search|look) (?:on )?(?:the web|the internet|online|google|the net) for |"
                        r"search (?:for )?(?=.+ (?:on google|online|on the web|on the internet)$)|look up (?=.+ (?:on google|online|on the web|on the internet)$))"
                        r"(.+?)(?: (?:on google|online|on the web|on the internet))?$", re.I)
VIDEO_SEARCH = re.compile(r"^(?:search youtube for (.+)|(?:search for|look up|find|play|watch|show me) (.+) on youtube)$", re.I)
SCROLL = re.compile(r"^scroll(?: the page)?(?: (?:all the way|back))? ?(up|down)?(?: (?:to|to the)? ?(top|bottom))?(?: (a bit|a little|a lot|more|again))?$", re.I)
ENDS = re.compile(r"^(?:go|scroll|jump)(?: (?:all the way|back|up|down))* to (?:the )?(top|bottom|start|end|beginning)(?: of (?:the|this) (?:page|document|list))?$", re.I)
TYPE = re.compile(r"^(?:type|dictate|type in|type out)[,:]? (.+?)(?:,? (?:and|then|and then) (?:press|hit) (?:enter|return)[.!]?)?$", re.I | re.S)


def keys_for(said: str) -> str:
    """For "press control shift T": ctrl+shift+t. '' if this does not name keys."""
    m = re.match(r"^(?:press|hit|push|tap)(?: the)? (.+?)(?: (?:key|button))?(?: (once|twice|(?:three|four|five) times))?$", said, re.I)
    if not m:
        return ""
    words, held = re.sub(r"[+\-]| and | plus ", " ", m[1].lower()).split(), []
    while words and words[0] in MODIFIERS and len(words) > 1 and " ".join(words) not in KEY_WORDS:
        held.append(MODIFIERS[words.pop(0)])
    rest = " ".join(words)
    if held and rest in NUMBERS:
        rest = str(NUMBERS.index(rest))
    last = KEY_WORDS.get(rest) or (rest if held and len(rest) == 1 else "")
    if not last:
        return ""
    times = TIMES.get((m[2] or "").lower(), 1)
    return "+".join([*dict.fromkeys(held), last]) + (f"*{times}" if times > 1 else "")


def instant(request: str, page: Page) -> tuple[list[dict], str] | None:
    """The actions for a request that is plain as day, and what to say afterwards."""
    said = _said(request)
    low = " ".join(re.sub(r"[,.]", " ", said.lower()).split())
    if what := _WHOLE.get(low):
        return [{"a": "key", "keys": what[0]}], what[1]
    if keys := keys_for(said):
        return [{"a": "key", "keys": keys}], "Pressed it"
    if m := ENDS.match(low):
        top = m[1] in ("top", "start", "beginning")
        return [{"a": "key", "keys": "ctrl+home" if top else "ctrl+end"}], f"At the {m[1]}"
    if low.startswith("scroll") and (m := SCROLL.match(low)):
        if m[2]:
            return [{"a": "key", "keys": "ctrl+home" if m[2] == "top" else "ctrl+end"}], f"At the {m[2]}"
        size = {"a bit": 3, "a little": 3, "a lot": 20}.get(m[3] or "", 8)
        return [{"a": "scroll", "dy": -size if m[1] == "up" else size}], "Scrolled"
    if m := VIDEO_SEARCH.match(said):
        return [{"a": "open", "name": "https://www.youtube.com/results?search_query=" + quote_plus(m[1] or m[2])}], f"Searched YouTube for {m[1] or m[2]}"
    if m := WEB_SEARCH.match(said):
        return [{"a": "open", "name": "https://www.google.com/search?q=" + quote_plus(m[1])}], f"Searched for {m[1]}"
    # What is to be typed is left exactly as it was said, question marks and all.
    if (m := TYPE.match(re.sub(r"^(?:(?:please|just|now|can you|could you)[, ]+)+", "", request.strip(), flags=re.I))) and not re.search(r" (?:in|into|in to) (?:the |my )?[\w ]+$", m[1]):
        boxes = [n for n, e in page.items.items() if e.role in ("edit", "document")]
        here = [n for n in boxes if "focused" in page.items[n].state]
        enter = "\n" if re.search(r"(?:press|hit) (?:enter|return)[.!]?$", request.strip(), re.I) else ""
        if here:
            return [{"a": "type", "text": m[1] + enter, "at": here[0]}], f"Typed “{m[1]}”"
        if len(boxes) == 1:
            return [{"a": "type", "in": boxes[0], "text": m[1] + enter}], f"Typed “{m[1]}”"
    return None
