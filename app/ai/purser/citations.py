"""Citation validation (BUILD_PROMPT §8.11, ADR 0058). Pure.

The model cites with `[[<type>:<uuid>]]` markers. A citation is kept only when a tool returned that
exact record in this turn (or it is a confirmed memory given to the model); anything else is removed
from the text and recorded as rejected. Bare UUIDs in the answer that no tool returned are removed
too, so an answer never shows an id that was invented.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass

from app.ai.purser.tools import RecordRef

MARKER = re.compile(r"\[\[\s*([a-z_]{1,32})\s*:\s*([0-9a-fA-F-]{36})\s*\]\]")
BARE_UUID = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
UNVERIFIED = "(unverified reference)"


@dataclass(frozen=True)
class CitationCheck:
    text: str
    citations: tuple[RecordRef, ...]
    rejected: tuple[dict[str, str], ...]


def _uuid(raw: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(raw)
    except ValueError:
        return None


def check_citations(text: str, citable: Mapping[tuple[str, uuid.UUID], RecordRef]) -> CitationCheck:
    cited: dict[tuple[str, uuid.UUID], RecordRef] = {}
    rejected: list[dict[str, str]] = []
    known_ids = {key[1] for key in citable}

    kept: list[str] = []

    def marker(match: re.Match[str]) -> str:
        kind, raw = match.group(1), match.group(2)
        rid = _uuid(raw)
        ref = citable.get((kind, rid)) if rid is not None else None
        if ref is None:
            rejected.append({"type": kind, "id": raw, "reason": "not_returned_by_a_tool"})
            return ""
        cited.setdefault(ref.key, ref)
        kept.append(f"[[{ref.type}:{ref.id}]]")
        return f"\x00{len(kept) - 1}\x00"

    def bare(match: re.Match[str]) -> str:
        rid = _uuid(match.group(0))
        if rid is not None and rid in known_ids:
            return match.group(0)
        rejected.append({"type": "unknown", "id": match.group(0), "reason": "bare_unknown_id"})
        return UNVERIFIED

    cleaned = BARE_UUID.sub(bare, MARKER.sub(marker, text.replace("\x00", "")))
    cleaned = re.sub("\x00(\\d+)\x00", lambda m: kept[int(m.group(1))], cleaned)
    cleaned = re.sub(r"[ \t]+([.,;:!?])", r"\1", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return CitationCheck(cleaned.strip(), tuple(cited.values()), tuple(rejected))
