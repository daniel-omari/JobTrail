"""Turn an email body into (visible_text, hidden_text).
Hidden elements (display:none, visibility:hidden, font-size:0, the `hidden` attribute, text in the
same colour as its background) are dropped from the visible text, so rules only see what a human would see. The hidden text is
returned separately so the injection detector can inspect it."""
from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser

from ..sources.base import Body

VOID = {"br", "img", "hr", "meta", "link", "input", "area", "base", "col", "embed", "source", "track", "wbr"}
BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table", "section"}
SKIP_CONTENT = {"script", "style", "head", "title"}

_HIDDEN_STYLE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?:px|pt|em|%)?\s*(?:;|$)|opacity\s*:\s*0(?:\.0+)?\s*(?:;|$)"
    r"|position\s*:\s*absolute[^\"]*left\s*:\s*-\d{3,}",
    re.I,
)


Colour = tuple[int, int, int]
WHITE: Colour = (255, 255, 255)
_NAMED = {"white": WHITE, "black": (0, 0, 0), "snow": (255, 250, 250), "ivory": (255, 255, 240),
          "whitesmoke": (245, 245, 245), "ghostwhite": (248, 248, 255), "navy": (0, 0, 128), "blue": (0, 0, 255),
          "green": (0, 128, 0), "red": (255, 0, 0), "gray": (128, 128, 128), "grey": (128, 128, 128)}
_HEX = re.compile(r"#?([0-9a-f]{6}|[0-9a-f]{3})(?![0-9a-z])", re.I)
_RGB = re.compile(r"rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+)(?:[\s,/]+([\d.]+%?))?\s*\)", re.I)
_TRANSPARENT = re.compile(r"\btransparent\b", re.I)


def _colour(value: str) -> Colour | None:
    """The colour named in a CSS value or an old-style attribute, or None if there isn't one we can read."""
    m = _RGB.search(value)
    if m:
        return int(m[1]), int(m[2]), int(m[3])
    m = _HEX.match(value.strip()) or re.search(r"#([0-9a-f]{6}|[0-9a-f]{3})\b", value, re.I)
    if m:
        h = m[1] if len(m[1]) == 6 else "".join(c * 2 for c in m[1])
        return int(h[:2], 16), int(h[2:4], 16), int(h[4:], 16)
    return next((_NAMED[w] for w in re.findall(r"[a-z]+", value.lower()) if w in _NAMED), None)


def _see_through(value: str) -> bool:
    m = _RGB.search(value)
    return bool(_TRANSPARENT.search(value)) or bool(m and m[4] and float(m[4].rstrip("%")) == 0)


@dataclass(frozen=True)
class _Look:
    """What an element passes on to the text inside it. None means we can't tell: the text colour was never
    set, or the background is a picture or gradient."""
    hidden: bool = False
    colour: Colour | None = None
    background: Colour | None = WHITE
    invisible_ink: bool = False

    def inside(self, attrs: list[tuple[str, str | None]]) -> _Look:
        d = {k.lower(): (v or "") for k, v in attrs}
        css = {}
        for declaration in d.get("style", "").split(";"):
            name, _, value = declaration.partition(":")
            css[name.strip().lower()] = value
        colour, background, ink = self.colour, self.background, self.invisible_ink
        text = css.get("color") or d.get("color", "")
        if text:
            ink = _see_through(text)
            colour = _colour(text) or colour
        for value in (d.get("bgcolor", ""), css.get("background", ""), css.get("background-color", "")):
            if not value or _see_through(value):
                continue
            picture = re.search(r"url\(|gradient\(", value, re.I)
            background = None if picture else _colour(value) or background
        if css.get("background-image", "none").strip().lower() != "none" or d.get("background"):
            background = None
        return _Look(self.hidden or is_hidden(attrs), colour, background, ink)

    @property
    def unseen(self) -> bool:
        if self.hidden or self.invisible_ink:
            return True
        if self.colour is None or self.background is None:
            return False
        return all(abs(a - b) <= 16 for a, b in zip(self.colour, self.background, strict=True))


def is_hidden(attrs: list[tuple[str, str | None]]) -> bool:
    d = {k.lower(): (v or "") for k, v in attrs}
    if "hidden" in d or d.get("aria-hidden") == "true":
        return True
    return bool(_HIDDEN_STYLE.search(d.get("style", "")))


class _Splitter(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, _Look]] = []
        self.visible: list[str] = []
        self.hidden: list[str] = []
        self.skip_depth = 0

    def _hidden_now(self) -> bool:
        return self._look().unseen

    def _look(self) -> _Look:
        return self.stack[-1][1] if self.stack else _Look()

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in SKIP_CONTENT:
            self.skip_depth += 1
            return
        if tag in BLOCK:
            (self.hidden if self._hidden_now() else self.visible).append("\n")
        if tag not in VOID:
            self.stack.append((tag, self._look().inside(attrs)))

    def handle_startendtag(self, tag, attrs):
        if tag.lower() in BLOCK:
            (self.hidden if self._hidden_now() else self.visible).append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in SKIP_CONTENT:
            self.skip_depth = max(0, self.skip_depth - 1)
            return
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                hidden = self._hidden_now()
                del self.stack[i:]
                if tag in BLOCK:
                    (self.hidden if hidden else self.visible).append("\n")
                break

    def handle_data(self, data):
        if self.skip_depth:
            return
        (self.hidden if self._hidden_now() else self.visible).append(data)


def _clean(parts: list[str]) -> str:
    text = "".join(parts)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


def split_text(body: Body) -> tuple[str, str]:
    """Return (visible_text, hidden_text)."""
    if body.html:
        p = _Splitter()
        p.feed(body.html)
        p.close()
        return _clean(p.visible), _clean(p.hidden)
    return (body.text or "").strip(), ""


def raw_text(body: Body) -> str:
    """Everything, hidden parts included (what a naive integration would feed a model)."""
    if body.html:
        return re.sub(r"<[^>]+>", " ", body.html)
    return body.text or ""
