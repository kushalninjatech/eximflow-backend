"""Japan: the Corporate Number (法人番号) and its check digit."""

from __future__ import annotations

import re

from app.packs.base import ChecksumStatus, check_tax_id
from app.validators.result import Result

CORPORATE_NUMBER_RE = re.compile(r"[1-9]\d{12}")


def corporate_number_check_digit(base12: str) -> int:
    """NTA spec: counting from the rightmost digit as position 1, odd positions weigh 1 and even
    positions 2; check = 9 - (sum mod 9). The check digit is the FIRST digit."""
    total = sum(int(d) * (2 if i % 2 else 1) for i, d in enumerate(reversed(base12)))
    return 9 - total % 9


def validate_corporate_number(raw: str) -> Result[str]:
    return check_tax_id(
        raw,
        name="Corporate Number",
        hint="13 digits",
        pattern=CORPORATE_NUMBER_RE,
        checksum=lambda v: corporate_number_check_digit(v[1:]) == int(v[0]),
        checksum_status=ChecksumStatus.VERIFIED,
    )
