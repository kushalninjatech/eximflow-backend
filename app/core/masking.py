"""Masking of bank identifiers for people who may not see them in full (ADR 0079). Pure."""

from __future__ import annotations

MASK = "•"


def mask_tail(value: str | None, visible: int = 4) -> str | None:
    """Everything but the last `visible` characters (spaces dropped) becomes a mask character;
    short values are masked entirely."""
    if value is None:
        return None
    compact = "".join(value.split())
    if not compact:
        return compact
    if len(compact) <= visible + 2:
        return MASK * len(compact)
    return MASK * 4 + compact[-visible:]


def last4(value: str | None) -> str | None:
    if not value:
        return None
    compact = "".join(value.split())
    return compact[-4:] if len(compact) > 6 else None
