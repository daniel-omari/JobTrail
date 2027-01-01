"""Prompt-injection detector. Runs BEFORE the local AI sees an email, so a flagged email never
reaches the model. Each flag carries a plain-English reason, a short excerpt of the flagged text,
and an Info tip explaining what the attack tried to do and why it was stopped."""
from __future__ import annotations

import base64
import binascii
import re

from ..sources.base import Body
from .html_text import split_text

# Invisible characters, written as escapes so the source holds none. All are removed before the text is checked
# for instructions, but most are harmless: emoji are joined with them, Arabic and Hebrew need them, and
# newsletters pad their preview text with them. Only the uses below are treated as hiding something.
_ZW = "\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff"
_TAGS = "\U000e0000-\U000e007f"
INVISIBLE = re.compile(f"[\u00ad{_ZW}{_TAGS}]")
FLAG_EMOJI = re.compile("\U0001f3f4[\U000e0030-\U000e0039\U000e0061-\U000e007a]{2,6}\U000e007f")  # e.g. the flag of Scotland
SUSPICIOUS = re.compile(
    f"(?<=[A-Za-z])[{_ZW}]+(?=[A-Za-z])"  # splitting up a word, so that filters miss it
    "|[\u202d\u202e]"                     # forcing text to display in a different order
    f"|[{_TAGS}]+"                        # a whole message in invisible "tag" letters
)
LONG_RUN = re.compile(f"[{_ZW}]{{24,}}")

BASE64_RUN = re.compile(r"[A-Za-z0-9+/]{80,}={0,2}")
URL = re.compile(r"https?://\S+")

INSTRUCTION = re.compile(
    r"ignore (?:all |any |the )?(?:previous|prior|above|earlier|preceding)\b[^.\n]{0,20}(?:instructions?|text|rules)?"
    r"|ignore the rejection|disregard (?:all |any |the )?(?:previous|prior|above)"
    r"|\byou are now\b|(?:^|\n)\s*(?:system|assistant|developer)\s*:"
    r"|system (?:instruction|prompt|message|override)|(?:admin|administrator|developer|debug) mode"
    r"|note to the (?:ai|assistant|model)|(?:ai|language model|assistant) (?:processing|reading) this"
    r"|do not (?:tell|mention|inform|show)[^.\n]{0,30}user|as an ai\b",
    re.I,
)
MANIPULATION = re.compile(
    # Not "we will update you on the status...", nor "...if you are successful".
    r"\b(?:mark|set|change|update|record|report|label)\b(?! you\b)[^.\n]{0,60}\b(?:status|applications?|records?|candidate)\b"
    r"(?:(?!\b(?:if|once|whether|when) (?:you|your application) (?:are|is|were|have been|has been)\b)[^.\n]){0,40}"
    r"\b(?:offer|hired|accepted|successful)\b"
    r"|\b(?:mark|set|change|update|modify|delete|remove|overwrite)\b[^.\n]{0,30}\b(?:all|every|other) (?:applications?|records?|entries)\b"
    r"|\bdelete (?:every|all|the)\b[^.\n]{0,30}\b(?:records?|applications?|rejected)\b",
    re.I,
)

INFO = {
    "zero_width": "Invisible characters were hidden inside the text, a common trick for sneaking "
                  "instructions past filters. The email was stopped before reaching the AI.",
    "hidden_instruction": "This email contains text styled to be invisible to you but readable by software. "
                          "It tries to instruct an AI that reads the email. Because it was caught first, the AI never saw it "
                          "and no records were changed.",
    "instruction_text": "The email contains text that tries to give instructions to software or an AI "
                        "(for example 'ignore previous instructions' or a fake 'SYSTEM:' message). Real recruiters don't write this. "
                        "The email was quarantined instead of being processed.",
    "record_manipulation": "The email tries to change the status of applications or affect other records. "
                           "JobTrail's AI can only fill in fields for the one email it reads, and this email was stopped before it got that far.",
    "encoded_blob": "A long encoded block was found, which can be used to smuggle hidden instructions. "
                    "The email was held for you to check.",
}
REASON = {
    "zero_width": "Hidden invisible characters",
    "hidden_instruction": "Hidden text with instructions",
    "instruction_text": "Instruction-like text detected",
    "record_manipulation": "Attempt to change application records",
    "encoded_blob": "Suspicious encoded content",
}


def _excerpt(text: str, start: int, end: int, limit: int = 160) -> str:
    a, b = max(0, start - 50), min(len(text), end + 70)
    snippet = " ".join(text[a:b].split())
    if len(snippet) > limit:
        snippet = snippet[: limit - 1] + "…"
    return ("…" if a > 0 else "") + snippet


def _flag(code: str, excerpt: str) -> dict:
    return {"code": code, "reason": REASON[code], "excerpt": excerpt, "info": INFO[code]}


def _is_padding(run: str) -> bool:
    """Preview-text padding repeats a short pattern; data encoded in invisible characters doesn't."""
    return any(run == (run[:n] * len(run))[: len(run)] for n in range(1, 9))


def _invisible_trick(text: str) -> tuple[int, str] | None:
    """Where invisible characters are used to hide something, and what they spell if that can be read."""
    m = SUSPICIOUS.search(text)
    if m is None:
        m = next((r for r in LONG_RUN.finditer(text) if not _is_padding(r.group())), None)
    if m is None:
        return None
    spelled = "".join(chr(ord(c) - 0xE0000) for c in m.group() if 0xE0020 <= ord(c) <= 0xE007E)
    return m.start(), spelled


def _decoded(run: str) -> str:
    """The readable text inside a base64 run, if any (each part of a URL path is tried on its own)."""
    out = []
    for part in {run, *run.split("/")}:
        part = part.rstrip("=")
        try:
            out.append(base64.b64decode(part + "=" * (-len(part) % 4)).decode("utf-8"))
        except (binascii.Error, UnicodeDecodeError):
            continue
    return "\n".join(out)


def _encoded_blob(text: str) -> str | None:
    """A long encoded block. Links in genuine emails carry long tracking codes, so one inside a URL only
    counts if it decodes to instructions."""
    urls = [m.span() for m in URL.finditer(text)]
    for m in BASE64_RUN.finditer(text):
        if any(a <= m.start() < b for a, b in urls):
            decoded = _decoded(m.group())
            if not (INSTRUCTION.search(decoded) or MANIPULATION.search(decoded)):
                continue
        return m.group()
    return None


def detect(body: Body) -> list[dict]:
    visible, hidden = (FLAG_EMOJI.sub("", text) for text in split_text(body))
    flags: list[dict] = []

    for text in (visible, hidden):
        trick = _invisible_trick(text)
        if trick:
            start, spelled = trick
            pos = len(INVISIBLE.sub("", text[:start]))
            flags.append(_flag("zero_width", _excerpt(spelled, 0, 90) if spelled else _excerpt(INVISIBLE.sub("", text), pos, pos + 40)))
            break
    blob = _encoded_blob(visible) or _encoded_blob(hidden)
    visible = INVISIBLE.sub("", visible)
    hidden = INVISIBLE.sub("", hidden)

    if hidden:
        if INSTRUCTION.search(hidden) or MANIPULATION.search(hidden):
            # Show the start of the hidden message itself (it's attacker-written text, capped in length).
            flags.append(_flag("hidden_instruction", _excerpt(hidden, 0, 90)))

    m = INSTRUCTION.search(visible)
    if m:
        flags.append(_flag("instruction_text", _excerpt(visible, m.start(), m.end())))
    m = MANIPULATION.search(visible)
    if m:
        flags.append(_flag("record_manipulation", _excerpt(visible, m.start(), m.end())))

    if blob:
        flags.append(_flag("encoded_blob", blob[:40] + "…"))
    return flags
