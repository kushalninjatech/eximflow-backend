"""India: GSTIN, PAN, IEC.

- PAN (Income Tax Department): AAA + holder type + initial + 4-digit serial (0001-9999) + letter.
  The 10th character is a check letter whose algorithm is not published, so format only.
  Holder types (OECD India TIN sheet): P individual, C company, H HUF, F firm/LLP, A AOP,
  T trust, B BOI, L local authority, J artificial juridical person, G government.
- GSTIN (GSTN): 2-digit state code + PAN + entity number (1-9, A-Z) + 'Z' + check character.
  Check: Luhn mod 36 over 0-9A-Z (the community-standard implementation; GSTN has not published a
  spec, but every issued GSTIN satisfies it).
- IEC (DGFT Trade Notice 09/2018): equal to the entity's PAN; legacy IECs are 10 digits.
"""

from __future__ import annotations

import re
from typing import Final

from app.packs.base import ChecksumStatus, check_tax_id, first_valid
from app.validators.checksums import ALNUM36, luhn_valid
from app.validators.result import Result

PAN_HOLDER_TYPES: Final[dict[str, str]] = {
    "P": "Individual",
    "C": "Company",
    "H": "Hindu undivided family",
    "F": "Firm or LLP",
    "A": "Association of persons",
    "T": "Trust",
    "B": "Body of individuals",
    "L": "Local authority",
    "J": "Artificial juridical person",
    "G": "Government",
}

# GST state/UT codes. 25 (Daman & Diu) and 28 (old Andhra Pradesh) survive on older
# registrations; 97 is "Other Territory".
# TODO(verify): special registrations (TDS/TCS on TAN, UIN, NRTP, OIDAR; codes 96/99) use other
# shapes and are not accepted yet.
GST_STATE_CODES: Final[frozenset[str]] = frozenset([f"{n:02d}" for n in range(1, 39)] + ["97"])

_PAN_BODY = f"[A-Z]{{3}}[{''.join(PAN_HOLDER_TYPES)}][A-Z](?!0000)\\d{{4}}[A-Z]"
PAN_RE: Final = re.compile(_PAN_BODY)
GSTIN_RE: Final = re.compile(f"\\d{{2}}{_PAN_BODY}[1-9A-Z]Z[0-9A-Z]")
LEGACY_IEC_RE: Final = re.compile(r"\d{10}")


def gstin_valid_check(value: str) -> bool:
    return luhn_valid(value, ALNUM36)


def validate_pan(raw: str) -> Result[str]:
    return check_tax_id(raw, name="PAN", hint="5 letters, 4 digits, 1 letter", pattern=PAN_RE)


def validate_gstin(raw: str) -> Result[str]:
    return check_tax_id(
        raw,
        name="GSTIN",
        hint="2-digit state code, PAN, entity number, Z, check character",
        pattern=GSTIN_RE,
        bad_prefix=lambda v: None if v[:2] in GST_STATE_CODES else v[:2],
        checksum=gstin_valid_check,
        checksum_status=ChecksumStatus.VERIFIED,
    )


def _legacy_iec(raw: str) -> Result[str]:
    return check_tax_id(raw, name="IEC", hint="the firm's PAN", pattern=LEGACY_IEC_RE)


def _pan_iec(raw: str) -> Result[str]:
    return check_tax_id(raw, name="IEC", hint="the firm's PAN", pattern=PAN_RE)


def validate_iec(raw: str) -> Result[str]:
    return first_valid(raw, _pan_iec, _legacy_iec)


def gstin_pan(gstin: str) -> str:
    """The PAN embedded in a (valid) GSTIN."""
    return gstin[2:12]
