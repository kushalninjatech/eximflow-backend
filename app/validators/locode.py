"""UN/LOCODE: 2-letter ISO 3166 country code + 3-character location code.

The location part uses letters A-Z and digits 2-9 (0 and 1 are excluded to avoid confusion with
O and I). Existence is checked against an injectable lookup so callers can pass the reference
repository; without one only the format and country are checked.
"""

from __future__ import annotations

import re
from typing import Protocol

from app.validators.codes import ValidationCode
from app.validators.iso import is_country
from app.validators.result import Result, failed, passed

_LOCODE_RE = re.compile(r"^[A-Z]{2}[A-Z2-9]{3}$")
_SEPARATORS = re.compile(r"[\s\-]+")
# Not ISO 3166 assignments but valid UN/LOCODE country parts.
_EXTRA_COUNTRIES = frozenset({"XZ"})  # installations in international waters


class LocodeLookup(Protocol):
    def exists(self, locode: str) -> bool: ...


class AsyncLocodeLookup(Protocol):
    async def exists(self, locode: str) -> bool: ...


def normalize_locode(raw: str) -> str:
    """'in nsa' / 'IN-NSA' -> 'INNSA'."""
    return _SEPARATORS.sub("", raw).upper()


def _check_format(raw: str) -> Result[str]:
    value = normalize_locode(raw)
    if not value:
        return failed(ValidationCode.REQUIRED, field="UN/LOCODE")
    if not _LOCODE_RE.match(value):
        return failed(ValidationCode.LOCODE_FORMAT)
    if not (is_country(value[:2]) or value[:2] in _EXTRA_COUNTRIES):
        return failed(ValidationCode.LOCODE_COUNTRY, value, country=value[:2], locode=value)
    return passed(value)


def validate_locode(raw: str, lookup: LocodeLookup | None = None) -> Result[str]:
    result = _check_format(raw)
    if not result.ok or lookup is None or result.value is None:
        return result
    if not lookup.exists(result.value):
        return failed(ValidationCode.LOCODE_UNKNOWN, result.value, locode=result.value)
    return result


async def validate_locode_async(raw: str, lookup: AsyncLocodeLookup) -> Result[str]:
    result = _check_format(raw)
    if not result.ok or result.value is None:
        return result
    if not await lookup.exists(result.value):
        return failed(ValidationCode.LOCODE_UNKNOWN, result.value, locode=result.value)
    return result


class SetLocodeLookup:
    """In-memory lookup (tests, or a preloaded reference set)."""

    def __init__(self, locodes: set[str] | frozenset[str]) -> None:
        self._locodes = frozenset(normalize_locode(x) for x in locodes)

    def exists(self, locode: str) -> bool:
        return normalize_locode(locode) in self._locodes
