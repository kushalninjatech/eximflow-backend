"""Find where a quoted span sits on a page, from the page's word boxes (hard rule 5).

AI readers return a quote for every value they extract. This module locates that quote among the
words of the page (the PDF text layer or OCR output) and returns the box to highlight. It never
guesses: if the quote isn't on the page after normalising case, whitespace, line breaks,
hyphenation and typographic punctuation, the answer is `None` and the field goes to review. There
is deliberately no fuzzy matching: a quote of "12,450 KGS" must never box a printed "12,460 KGS".

Coordinates are normalised to the page image: 0..1, origin top-left, x to the right, y down.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

_DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe63\uff0d"), "-")
_QUOTES = {
    **dict.fromkeys(map(ord, "\u2018\u2019\u201a\u201b\u2032\uff07"), "'"),
    **dict.fromkeys(map(ord, "\u201c\u201d\u201e\u201f\u2033\uff02"), '"'),
}
# Soft hyphen and zero-width characters vanish.
_INVISIBLE = dict.fromkeys(map(ord, "\u00ad\u200b\u200c\u200d\u2060\ufeff"), None)
_TRANSLATE = {**_DASHES, **_QUOTES, **_INVISIBLE}


@dataclass(frozen=True, slots=True)
class Box:
    x0: float
    y0: float
    x1: float
    y1: float

    def union(self, other: Box) -> Box:
        return Box(
            min(self.x0, other.x0),
            min(self.y0, other.y0),
            max(self.x1, other.x1),
            max(self.y1, other.y1),
        )


@dataclass(frozen=True, slots=True)
class WordBox:
    """One word on a page, in reading order. `line` increases with each new text line."""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    line: int = 0

    @property
    def box(self) -> Box:
        return Box(self.x0, self.y0, self.x1, self.y1)


@dataclass(frozen=True, slots=True)
class EvidenceMatch:
    bbox: Box  # everything matched
    boxes: tuple[Box, ...]  # one per text line, for precise highlighting
    word_indices: tuple[int, ...]
    # True when the quote starts and ends on word boundaries (punctuation aside). A partial match
    # (the quote is a piece of a printed word) is weaker evidence; callers may score it lower.
    aligned: bool


def normalize_token(text: str) -> str:
    """Compatibility forms, case, dashes, quotes; no whitespace inside."""
    folded = unicodedata.normalize("NFKC", text).translate(_TRANSLATE).casefold()
    return "".join(folded.split())


def _normalize_quote(quote: str) -> list[str]:
    return [t for t in (normalize_token(part) for part in quote.split()) if t]


@dataclass(frozen=True, slots=True)
class _Stream:
    text: str
    # (start, end, word index) per token, in order
    spans: tuple[tuple[int, int, int], ...]


def _build(tokens: Sequence[tuple[int, str]], sep: str) -> _Stream:
    parts: list[str] = []
    spans: list[tuple[int, int, int]] = []
    pos = 0
    for n, (index, token) in enumerate(tokens):
        if n and sep:
            parts.append(sep)
            pos += len(sep)
        parts.append(token)
        spans.append((pos, pos + len(token), index))
        pos += len(token)
    return _Stream("".join(parts), tuple(spans))


def _dehyphenate(words: Sequence[WordBox], tokens: Sequence[tuple[int, str]]) -> list[str]:
    """Drop a trailing hyphen when the word ends a line and the next word starts a new one."""
    out: list[str] = []
    for n, (index, token) in enumerate(tokens):
        nxt = tokens[n + 1][0] if n + 1 < len(tokens) else None
        if (
            nxt is not None
            and len(token) > 1
            and token.endswith("-")
            and words[nxt].line > words[index].line
        ):
            out.append(token[:-1])
        else:
            out.append(token)
    return out


def _occurrences(haystack: str, needle: str) -> list[int]:
    found: list[int] = []
    start = haystack.find(needle)
    while start != -1:
        found.append(start)
        start = haystack.find(needle, start + 1)
    return found


def _covered(stream: _Stream, start: int, end: int) -> tuple[list[int], bool]:
    """Word indices touched by stream[start:end], and whether the match is word-aligned."""
    indices: list[int] = []
    aligned = True
    for s, e, index in stream.spans:
        if e <= start or s >= end:
            continue
        indices.append(index)
        if s < start and any(c.isalnum() for c in stream.text[s:start]):
            aligned = False
        if e > end and any(c.isalnum() for c in stream.text[end:e]):
            aligned = False
    return indices, aligned


def _match(words: Sequence[WordBox], indices: list[int], aligned: bool) -> EvidenceMatch:
    per_line: dict[int, Box] = {}
    for i in indices:
        word = words[i]
        current = per_line.get(word.line)
        per_line[word.line] = word.box if current is None else current.union(word.box)
    boxes = tuple(per_line[line] for line in sorted(per_line))
    bbox = boxes[0]
    for box in boxes[1:]:
        bbox = bbox.union(box)
    return EvidenceMatch(bbox=bbox, boxes=boxes, word_indices=tuple(indices), aligned=aligned)


def find_evidence(quote: str, words: Sequence[WordBox]) -> EvidenceMatch | None:
    """The best place on the page for `quote`, or None when it isn't there.

    Preference: a word-aligned match before a partial one; then the spaced form (words in the
    same order with the same breaks), then ignoring spacing, then ignoring line-end hyphenation;
    then the earliest on the page.
    """
    quote_tokens = _normalize_quote(quote)
    if not quote_tokens:
        return None
    tokens = [(i, t) for i, t in ((i, normalize_token(w.text)) for i, w in enumerate(words)) if t]
    if not tokens:
        return None

    dehyphenated = list(zip((i for i, _ in tokens), _dehyphenate(words, tokens), strict=True))
    compact_quote = "".join(quote_tokens)
    # A quote copied with its line-break hyphen ("ship- ment") also matches the joined word.
    joined_quote = "".join(
        t[:-1] if t.endswith("-") and n + 1 < len(quote_tokens) and len(t) > 1 else t
        for n, t in enumerate(quote_tokens)
    )
    attempts: list[tuple[_Stream, str]] = [
        (_build(tokens, " "), " ".join(quote_tokens)),
        (_build(tokens, ""), compact_quote),
        (_build(dehyphenated, ""), compact_quote),
        (_build(dehyphenated, ""), joined_quote),
    ]

    best: tuple[bool, int, int, list[int]] | None = None
    for tier, (stream, needle) in enumerate(attempts):
        for start in _occurrences(stream.text, needle):
            indices, aligned = _covered(stream, start, start + len(needle))
            if not indices:
                continue
            key = (not aligned, tier, start)
            if best is None or key < best[:3]:
                best = (not aligned, tier, start, indices)
    if best is None:
        return None
    return _match(words, best[3], aligned=not best[0])
