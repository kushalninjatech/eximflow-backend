"""CAS Registry Numbers (Chemical Abstracts Service).

Shape (cas.org, "Check digit verification of CAS Registry numbers"): up to 10 digits in three
hyphen-separated parts: 2-7 digits, 2 digits, and one check digit. The check digit is the sum of
the other digits, each multiplied by its position counted from the right (1, 2, 3...), modulo 10;
cas.org's worked example 107-07-3 gives 7·1 + 0·2 + 7·3 + 0·4 + 1·5 = 33 → 3. A mismatch is an
error: the algorithm is published.
"""

from __future__ import annotations

import re

from app.validators.codes import ValidationCode
from app.validators.result import Result, failed, passed

_PREFIX = re.compile(r"^\s*(?:cas(?:\s*(?:rn|no\.?|number|#))?\s*:?\s*)", re.IGNORECASE)
_SEPARATORS = re.compile(r"[\s\-]+")
_DIGITS = re.compile(r"^[0-9]{5,10}$")
_SHAPED = re.compile(r"^[0-9]{2,7}-[0-9]{2}-[0-9]$")


def cas_check_digit(body: str) -> int:
    """The check digit for the digits before it (`body`, no hyphens)."""
    return sum(int(d) * w for w, d in enumerate(reversed(body), start=1)) % 10


def normalize_cas(raw: str) -> str | None:
    """'CAS 7732 18 5' / '7732185' -> '7732-18-5'; None when it isn't digits in a CAS shape.
    Hyphens given in the wrong places are refused rather than re-placed."""
    text = _PREFIX.sub("", raw).strip()
    if not text.isascii():
        return None
    if "-" in text:
        candidate = re.sub(r"\s+", "", text)
        return candidate if _SHAPED.fullmatch(candidate) else None
    digits = _SEPARATORS.sub("", text)
    if not _DIGITS.fullmatch(digits):
        return None
    return f"{digits[:-3]}-{digits[-3:-1]}-{digits[-1]}"


def validate_cas(raw: str) -> Result[str]:
    if not raw.strip():
        return failed(ValidationCode.REQUIRED, field="CAS number")
    value = normalize_cas(raw)
    if value is None or not _SHAPED.fullmatch(value):
        return failed(ValidationCode.CAS_FORMAT)
    body, check = value[:-2].replace("-", ""), int(value[-1])
    expected = cas_check_digit(body)
    if expected != check:
        return failed(ValidationCode.CAS_CHECK_DIGIT, value, expected=expected, actual=check)
    return passed(value)
