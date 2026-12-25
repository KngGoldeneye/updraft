"""Taking apart a request that is still being said, so its first step can start before the last word."""
from __future__ import annotations

import re

VERBS = ("open|start|launch|run|close|quit|go|type|write|enter|click|press|tap|hit|select|choose|pick|search|look|find|scroll|"
         "save|play|pause|turn|show|hide|delete|remove|send|add|make|create|copy|paste|cut|move|switch|set|put|check|tick|"
         "uncheck|download|print|undo|redo|zoom|maximise|maximize|minimise|minimize|mute|unmute|change|rename|archive|reply|"
         "log|sign|drag|double|right|clear|insert|format|sort|filter|refresh|reload|bring|take|tell|work|calculate")
POLITE = r"(?:please |just |now |also |finally |after that |next )*"
# "and" starts a new step only when something to do follows; "then" nearly always does.
STEP = re.compile(rf"(?:[,;.]?\s+(?:and\s+)?(?:then|after that|afterwards)[,]?\s+|[,;]?\s+and\s+(?={POLITE}(?:{VERBS})\b)|"
                  rf"[;.!?,]\s+(?={POLITE}(?:{VERBS})\b))", re.I)
THEN = re.compile(r"[,;.]?\s+(?:and\s+)?(?:then|after that|afterwards)[,]?\s+", re.I)
# What follows these is somebody's words, where "and open" may be part of the text.
WORDS = re.compile(rf"^{POLITE}(?:type|write|enter|search|look up|say|tell|message|reply|text|insert|send|call|name|rename|add)\b", re.I)
CHANGED = re.compile(r"^(?:oh |um |uh )*(?:no|nope|wait|actually|sorry|i mean|i meant|scratch that|not that)\b[,.!]*\s+(?:no[,.]?\s+|wait[,.]?\s+|i mean[,.]?\s+|actually[,.]?\s+)*(?=\S)", re.I)


# After a pause for breath, a sentence may carry on with one of these.
CARRYING_ON = re.compile(rf"^(?:(?:and|then|so|next|after that|afterwards)[, ]+)+(?={POLITE}(?:{VERBS})\b)", re.I)


def steps(text: str) -> list[str]:
    """The steps of a request, in order. Doubtful cases stay in one piece."""
    out, rest = [], CARRYING_ON.sub("", text.strip())
    while rest:
        cut = (THEN if WORDS.match(rest) else STEP).search(rest)
        if not cut or not rest[cut.end():].strip():
            break
        out.append(rest[:cut.start()].strip(" ,;."))
        rest = rest[cut.end():]
    out.append(rest.strip())
    return [s for s in out if s]


def correction(text: str) -> str:
    """For "no, open Calculator": what to do instead. Otherwise ''."""
    m = CHANGED.match(text)
    rest = text[m.end():].strip() if m else ""
    if not re.match(rf"^{POLITE}(?:{VERBS})\b", rest, re.I):
        return ""
    return re.sub(r"[,.]?\s+instead[.!]?$", "", rest, flags=re.I)
