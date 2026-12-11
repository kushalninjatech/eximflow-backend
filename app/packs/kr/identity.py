"""South Korea: the business registration number (BRN), the corporate registration number and
the registrations a trading house holds (#135). Sources read 2026-12-11, every datum still to
verify by an expert (TICKET_STANDARD §10):

- Customs clearance unique code (통관고유부호): UNI-PASS lists "사업자 통관고유부호 조회/신청" and
  the application form (https://unipass.customs.go.kr/csp/index.do); the page states no format.
- No official page read here publishes the BRN or corporate registration number layout or check
  digit. Both algorithms below come from Korean e-invoicing practice, so a mismatch warns and
  never blocks. The BRN length (10 digits) is NOT cited from an official NTS page; the corporate
  registration number length (13 digits) is not cited either, so another length only warns.
"""

from __future__ import annotations

import re
from typing import Final

from app.packs.base import ChecksumStatus, RegistrationType, TaxIdType, check_tax_id
from app.validators.checksums import weighted_sum
from app.validators.codes import ValidationCode
from app.validators.result import Result, passed, warning

BRN_HINT: Final = "10 digits, like 123-45-67890"
CRN_HINT: Final = "13 digits, like 110111-1234567"
# NNN-NN-NNNNN: tax office, business type, serial, check digit. Only the 10-digit length blocks.
# The office (>= 101), type (!= 00) and serial (!= 0000) bounds come from secondary sources, so
# they only warn. TODO(verify): KR BRN office, type and serial bounds
BRN_RE: Final = re.compile(r"\d{10}")
CRN_LENGTH: Final = 13
# TODO(verify): KR corporate registration number length (13 assumed; other lengths warn)
CRN_RE: Final = re.compile(r"\d{1,20}")


def brn_check_digit(first9: str) -> int:
    """Weights 1 3 7 1 3 7 1 3 5 plus floor(d9*5/10); check = (10 - sum mod 10) mod 10.
    Used by Korean e-invoicing software but not published by the NTS, hence UNOFFICIAL."""
    total = weighted_sum(first9, (1, 3, 7, 1, 3, 7, 1, 3, 5)) + int(first9[8]) * 5 // 10
    return (10 - total % 10) % 10


# TODO(verify): KR corporate registration number length and check digit
def crn_check_digit(first12: str) -> int:
    """Weights 1 2 alternating over 12 digits; check = (10 - sum mod 10) mod 10. Common in
    Korean software, not read on an official page, hence UNOFFICIAL."""
    return (10 - weighted_sum(first12, (1, 2) * 6) % 10) % 10


def validate_brn(raw: str) -> Result[str]:
    """10 digits (dashes and spaces ignored); a wrong check digit or an unusual office (< 101),
    type (00) or serial (0000) warns."""
    r = check_tax_id(
        raw,
        name="Business registration number",
        hint=BRN_HINT,
        pattern=BRN_RE,
        checksum=lambda v: brn_check_digit(v[:9]) == int(v[9]),
        checksum_status=ChecksumStatus.UNOFFICIAL,
    )
    v = r.value
    if not r.ok or v is None:
        return r
    if int(v[:3]) < 101 or v[3:5] == "00" or v[5:9] == "0000":
        return passed(
            v,
            *r.warnings,
            warning(
                ValidationCode.TAX_ID_PREFIX, name="Business registration number", prefix=v[:3]
            ),
        )
    return r


def validate_corporate_registration_number(raw: str) -> Result[str]:
    """Digits (dashes and spaces ignored); a length other than 13 or a wrong check digit warns."""
    r = check_tax_id(
        raw,
        name="Corporate registration number",
        hint=CRN_HINT,
        pattern=CRN_RE,
        checksum=lambda v: len(v) != CRN_LENGTH or crn_check_digit(v[:12]) == int(v[12]),
        checksum_status=ChecksumStatus.UNOFFICIAL,
    )
    v = r.value
    if not r.ok or v is None or len(v) == CRN_LENGTH:
        return r
    return passed(
        v,
        *r.warnings,
        warning(ValidationCode.TAX_ID_FORMAT, name="Corporate registration number", hint=CRN_HINT),
    )


BRN: Final = TaxIdType(
    "BRN",
    "Business registration number",
    validate_brn,
    checksum=ChecksumStatus.UNOFFICIAL,
    hint="10 digits",
)
CORPORATE_REGISTRATION_NUMBER: Final = TaxIdType(
    "CORPORATE_REGISTRATION_NUMBER",
    "Corporate registration number (법인등록번호)",
    validate_corporate_registration_number,
    checksum=ChecksumStatus.UNOFFICIAL,
    hint="13 digits",
)

REGISTRATIONS: Final = (
    # TODO(verify): customs clearance unique code format; accepted as free text
    RegistrationType(
        "CUSTOMS_CLEARANCE_CODE",
        "Customs clearance unique code (통관고유부호)",
        hint="as issued through UNI-PASS; format not checked",
    ),
)
