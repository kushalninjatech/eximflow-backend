"""IBAN (ISO 13616) and SWIFT/BIC (ISO 9362) validation.

IBAN: country code + 2 check digits + BBAN whose length and character classes come from the SWIFT
IBAN Registry (`data/iban_registry.py`). Check: move the first 4 characters to the end, expand
letters (A=10 … Z=35) and the remainder mod 97 must be 1.

BIC: 4-character institution code + ISO 3166 country code + 2-character location code + optional
3-character branch code. ISO 9362:2014 allows letters and digits in the institution code. A
location code whose second character is '0' marks a test BIC.
"""

from __future__ import annotations

import re
from typing import Final

from app.validators.checksums import mod97
from app.validators.codes import ValidationCode
from app.validators.data.iban_registry import IBAN_BBAN
from app.validators.iso import NON_ISO_BANKING_COUNTRIES, is_country
from app.validators.result import Result, failed, passed, warning

_SEPARATORS = re.compile(r"[\s\-.]+")
_IBAN_SHAPE = re.compile(r"^[A-Z]{2}\d{2}[A-Z0-9]+$")
_BIC_RE = re.compile(r"^[A-Z0-9]{4}[A-Z]{2}[A-Z0-9]{2}(?:[A-Z0-9]{3})?$")
_CLASS = {"n": "[0-9]", "a": "[A-Z]", "c": "[A-Z0-9]"}


def _bban_regex(spec: str) -> re.Pattern[str]:
    parts = re.findall(r"(\d+)!([nac])", spec)
    return re.compile("^" + "".join(f"{_CLASS[k]}{{{n}}}" for n, k in parts) + "$")


def _bban_length(spec: str) -> int:
    return sum(int(n) for n, _ in re.findall(r"(\d+)!([nac])", spec))


BBAN_PATTERNS: Final[dict[str, re.Pattern[str]]] = {
    cc: _bban_regex(spec) for cc, spec in IBAN_BBAN.items()
}
IBAN_LENGTHS: Final[dict[str, int]] = {cc: 4 + _bban_length(spec) for cc, spec in IBAN_BBAN.items()}


def normalize_iban(raw: str) -> str:
    """Strip spaces/dashes/dots and an optional 'IBAN' prefix; upper-case."""
    value = _SEPARATORS.sub("", raw).upper()
    if value.startswith("IBAN"):
        value = value[4:]
    return value


def iban_check_digits(country: str, bban: str) -> str:
    """The two check digits for a country + BBAN (ISO 13616 / ISO 7064 MOD 97-10)."""
    return f"{98 - mod97(bban + country + '00'):02d}"


def validate_iban(raw: str) -> Result[str]:
    value = normalize_iban(raw)
    if not value:
        return failed(ValidationCode.REQUIRED, field="IBAN")
    if not _IBAN_SHAPE.match(value):
        return failed(ValidationCode.IBAN_FORMAT)
    cc = value[:2]
    if cc not in IBAN_BBAN:
        return failed(ValidationCode.IBAN_COUNTRY, value, country=cc)
    expected = IBAN_LENGTHS[cc]
    if len(value) != expected:
        return failed(
            ValidationCode.IBAN_LENGTH, value, country=cc, expected=expected, actual=len(value)
        )
    if not BBAN_PATTERNS[cc].match(value[4:]):
        return failed(ValidationCode.IBAN_BBAN_FORMAT, value, country=cc)
    if mod97(value[4:] + value[:4]) != 1:
        return failed(ValidationCode.IBAN_CHECKSUM, value)
    return passed(value)


def format_iban(value: str) -> str:
    """Print format: groups of four."""
    v = normalize_iban(value)
    return " ".join(v[i : i + 4] for i in range(0, len(v), 4))


def normalize_bic(raw: str) -> str:
    return _SEPARATORS.sub("", raw).upper()


def validate_bic(raw: str, *, expected_country: str | None = None) -> Result[str]:
    """Validate a SWIFT/BIC code. With `expected_country` (e.g. the IBAN's country), a BIC
    from another country is an error: payments must go to the account's own bank."""
    value = normalize_bic(raw)
    if not value:
        return failed(ValidationCode.REQUIRED, field="SWIFT/BIC")
    if not _BIC_RE.match(value):
        return failed(ValidationCode.BIC_FORMAT)
    cc = value[4:6]
    if not (is_country(cc) or cc in NON_ISO_BANKING_COUNTRIES):
        return failed(ValidationCode.BIC_COUNTRY, value, country=cc)
    if expected_country is not None and cc != expected_country.upper():
        return failed(
            ValidationCode.BIC_COUNTRY_MISMATCH, value, actual=cc, expected=expected_country.upper()
        )
    if value[7] == "0":
        return passed(value, warning(ValidationCode.BIC_TEST))
    return passed(value)


def bic11(value: str) -> str:
    """Expand an 8-character BIC to 11 with the primary-office branch code XXX."""
    v = normalize_bic(value)
    return v + "XXX" if len(v) == 8 else v
