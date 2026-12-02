"""Helpers shared by the list adapters: safe streaming XML, text clean-up and the date shapes the
publishers use. XML from the internet is parsed with `defusedxml` (no DTDs with entities, no
external resources)."""

from __future__ import annotations

import io
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Final
from xml.etree.ElementTree import Element

from defusedxml.ElementTree import iterparse

from app.clients.screening_lists.base import ListFormatError

_SPACE = re.compile(r"\s+")
MAX_REMARKS: Final = 1000
MAX_NAME: Final = 500


def clean(value: str | None) -> str | None:
    """Trimmed, inner whitespace collapsed (non-breaking spaces too); None when empty."""
    if value is None:
        return None
    text = _SPACE.sub(" ", value.replace("\xa0", " ")).strip()
    return text or None


def name_text(value: str | None) -> str | None:
    text = clean(value)
    return text[:MAX_NAME] if text else None


def remarks_text(value: str | None) -> str | None:
    text = clean(value)
    return text[:MAX_REMARKS] if text else None


def local(tag: str) -> str:
    """Tag without its namespace."""
    return tag.rsplit("}", 1)[-1]


def child_text(elem: Element, tag: str) -> str | None:
    found = elem.find(tag)
    return clean(found.text) if found is not None else None


def all_text(elem: Element, path: str) -> list[str]:
    out: list[str] = []
    for found in elem.findall(path):
        text = clean(found.text)
        if text:
            out.append(text)
    return out


def stream(content: bytes) -> Iterator[tuple[str, Element, int]]:
    """(event, element, depth) for start and end events, depth 0 = the root."""
    depth = -1
    try:
        for event, elem in iterparse(io.BytesIO(content), events=("start", "end")):
            if event == "start":
                depth += 1
                yield event, elem, depth
            else:
                yield event, elem, depth
                depth -= 1
    except ListFormatError:
        raise
    except Exception as exc:  # defusedxml/expat raise several types for bad or hostile XML
        raise ListFormatError(f"unreadable XML: {type(exc).__name__}") from exc


def parse_date(value: str | None) -> date | None:
    """ISO (2026-11-27, 2026-11-27T…, 2026-11-27-04:00) or day-first (27/11/2026). Partial dates
    (a year, dd/mm/1970) give None: they are kept as text where they matter (birth dates)."""
    text = clean(value)
    if not text:
        return None
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", text)
    if m:
        return _date(int(m[1]), int(m[2]), int(m[3]))
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", text)
    if m:
        return _date(int(m[3]), int(m[2]), int(m[1]))
    return None


def _date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse_datetime(value: str | None) -> datetime | None:
    """ISO 8601 with or without offset (UTC assumed without); a bare date is midnight UTC."""
    text = clean(value)
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        only = parse_date(text)
        return datetime(only.year, only.month, only.day, tzinfo=UTC) if only else None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def unique(values: list[str]) -> tuple[str, ...]:
    """In first-seen order, without blanks or repeats."""
    seen: dict[str, None] = {}
    for v in values:
        text = clean(v)
        if text and text not in seen:
            seen[text] = None
    return tuple(seen)
