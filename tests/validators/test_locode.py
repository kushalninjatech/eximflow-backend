"""UN/LOCODE format and injectable existence lookup."""

from __future__ import annotations

import pytest

from app.validators.codes import ValidationCode
from app.validators.locode import (
    SetLocodeLookup,
    normalize_locode,
    validate_locode,
    validate_locode_async,
)

KNOWN = SetLocodeLookup({"INNSA", "AEJEA", "NLRTM", "DEHAM", "USNYC", "CNSHA"})


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("INNSA", "INNSA"),
        ("in nsa", "INNSA"),
        ("IN-NSA", "INNSA"),
        (" NL RTM ", "NLRTM"),
        ("DE2A9", "DE2A9"),
        ("XZAAA", "XZAAA"),
    ],
)
def test_valid_formats(raw: str, expected: str) -> None:
    r = validate_locode(raw)
    assert r.ok
    assert r.value == expected
    assert normalize_locode(raw) == expected


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("", ValidationCode.REQUIRED),
        ("INNS", ValidationCode.LOCODE_FORMAT),
        ("INNSAA", ValidationCode.LOCODE_FORMAT),
        ("IN0SA", ValidationCode.LOCODE_FORMAT),
        ("IN1SA", ValidationCode.LOCODE_FORMAT),
        ("1NNSA", ValidationCode.LOCODE_FORMAT),
        ("IN_SA", ValidationCode.LOCODE_FORMAT),
        ("QQNSA", ValidationCode.LOCODE_COUNTRY),
        ("UKLON", ValidationCode.LOCODE_COUNTRY),
    ],
)
def test_invalid_formats(raw: str, code: ValidationCode) -> None:
    assert validate_locode(raw).code is code


def test_lookup_hit_and_miss() -> None:
    assert validate_locode("in nsa", KNOWN).ok
    miss = validate_locode("INMAA", KNOWN)
    assert miss.code is ValidationCode.LOCODE_UNKNOWN
    assert miss.value == "INMAA"
    assert "INMAA" in (miss.message or "")


def test_lookup_not_consulted_for_bad_format() -> None:
    class Exploding:
        def exists(self, locode: str) -> bool:
            raise AssertionError("must not be called")

    assert validate_locode("IN0SA", Exploding()).code is ValidationCode.LOCODE_FORMAT


class AsyncSet:
    def __init__(self, codes: set[str]) -> None:
        self.codes = codes
        self.calls = 0

    async def exists(self, locode: str) -> bool:
        self.calls += 1
        return locode in self.codes


async def test_async_lookup() -> None:
    lookup = AsyncSet({"AEJEA"})
    assert (await validate_locode_async("ae jea", lookup)).ok
    assert (await validate_locode_async("AEDXB", lookup)).code is ValidationCode.LOCODE_UNKNOWN
    assert (await validate_locode_async("AE", lookup)).code is ValidationCode.LOCODE_FORMAT
    assert lookup.calls == 2
