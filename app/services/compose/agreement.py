"""Byte-for-byte agreement between a rendered document and master data (BUILD_PROMPT §16 M5).

Templates print shared values inside elements carrying `data-field="<key>"`. `extract_fields`
reads them back from the HTML (before any PDF step, so it is deterministic): the element's text
with entities decoded and `<br>` as a line break. `check_agreement` compares them with
`context.shared_fields`: every expected key must be printed, every time it is printed it must be
exactly the master-data value, and no unknown shared key may be printed with a conflicting value.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from html.parser import HTMLParser

_VOID = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"}
)


class _FieldParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        # (tag, field key or None, depth marker) for every open element.
        self._stack: list[tuple[str, str | None]] = []
        self._buffers: list[tuple[str, list[str]]] = []
        self.fields: dict[str, list[str]] = {}
        self.nested: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br":
            for _, buf in self._buffers:
                buf.append("\n")
            return
        if tag in _VOID:
            return
        key = dict(attrs).get("data-field")
        if key is not None:
            if self._buffers:
                self.nested.append(key)
            self._buffers.append((key, []))
        self._stack.append((tag, key))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br":
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        if tag in _VOID:
            return
        # Close up to the matching open tag (tolerates sloppy HTML in tenant templates).
        while self._stack:
            open_tag, key = self._stack.pop()
            if key is not None and self._buffers and self._buffers[-1][0] == key:
                k, buf = self._buffers.pop()
                self.fields.setdefault(k, []).append("".join(buf))
            if open_tag == tag:
                break

    def handle_data(self, data: str) -> None:
        for _, buf in self._buffers:
            buf.append(data)


def extract_fields(html: str) -> dict[str, list[str]]:
    """Every printed occurrence of every `data-field`, in document order."""
    parser = _FieldParser()
    parser.feed(html)
    parser.close()
    return parser.fields


def first_values(fields: Mapping[str, list[str]]) -> dict[str, str]:
    return {k: v[0] for k, v in fields.items() if v}


@dataclass(frozen=True, slots=True)
class Mismatch:
    key: str
    expected: str | None
    found: tuple[str, ...]

    @property
    def missing(self) -> bool:
        return not self.found


def check_agreement(expected: Mapping[str, str], html: str) -> list[Mismatch]:
    """Shared fields that are missing or differ from master data (empty list = agreement)."""
    found = extract_fields(html)
    problems: list[Mismatch] = []
    for key, value in sorted(expected.items()):
        printed = found.get(key, [])
        if not printed or any(p != value for p in printed):
            problems.append(Mismatch(key=key, expected=value, found=tuple(printed)))
    # A key printed twice with different values is a conflict even if it isn't a shared field.
    for key, printed in sorted(found.items()):
        if key not in expected and len(set(printed)) > 1:
            problems.append(Mismatch(key=key, expected=None, found=tuple(printed)))
    return problems
