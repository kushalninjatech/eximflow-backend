"""Australia: the ABN, the ACN and the registrations a trader holds (#341). Sources read
2026-12-11, every datum still to verify by an expert (TICKET_STANDARD §10):

- ABN (ABR, "Format of the ABN", https://abr.business.gov.au/Help/AbnFormat): "an unique 11 digit
  identifier"; "structured as a 9 digit identifier with two leading check digits ... derived
  using a modulus 89 calculation". To verify: "Subtract 1 from the first (left-most) digit ...
  Multiply each of the digits in this new number by a weighting factor ... Sum the resulting 11
  products ... Divide the sum total by 89 ... If the remainder is zero the number is a valid ABN."
  Weights by position 10, 1, 3, 5, 7, 9, 11, 13, 15, 17, 19; example 51 824 753 556 (sum 534 =
  6 x 89).
- ACN: nine digits, the ninth a check digit (weights 8 to 1 on the first eight digits, the
  complement to 10 of the sum modulo 10, 10 read as 0). ASIC's own algorithm page could not be
  read today (its ACN page answered with the general ACN text only); the algorithm is the one
  published by third parties citing ASIC, so it is UNOFFICIAL and a mismatch is a warning.
- Customs Client Identifier (ABF, "Customs Client ID Calculation Routines",
  https://www.abf.gov.au/sdg-subsite/Pages/Check-Digit-Algorithms/Customs-Client-ID-Calculation-Routines.aspx):
  "XXX9999999X, where X are alpha characters (excluding B, D, I, O, Q, S, U, V and Z) and 9 are
  numeric characters (excluding 0, 1, 2, 5 and 8). The final X is a check digit"; "MOD ((first
  char + second char*2 + third char*3 + first numeric*4 + ... + seventh*10),17)+1" mapped to
  A C E F G H J K L M N P R T W X Y. "A CCID will be created by the Integrated Cargo System to
  identify persons or organisations which do not have or chose not to use an ABN."
"""

from __future__ import annotations

import re
from typing import Final

from app.packs.base import ChecksumStatus, RegistrationType, TaxIdType, check_tax_id
from app.validators.result import Result

ABN_FORMAT: Final = "https://abr.business.gov.au/Help/AbnFormat"
CCID_ROUTINES: Final = (
    "https://www.abf.gov.au/sdg-subsite/Pages/Check-Digit-Algorithms/"
    "Customs-Client-ID-Calculation-Routines.aspx"
)

ABN_HINT: Final = "11 digits, e.g. 51 824 753 556"
ACN_HINT: Final = "9 digits, e.g. 004 085 616"
CCID_HINT: Final = "3 letters, 7 digits and a letter, e.g. AAA3333333A"
ICS_HINT: Final = "your ABN (11 digits) or Customs Client Identifier (e.g. AAA3333333A)"

ABN_RE: Final = re.compile(r"\d{11}")
ACN_RE: Final = re.compile(r"\d{9}")
CCID_RE: Final = re.compile(r"[ACEFGHJKLMNPRTWXY]{3}[34679]{7}[ACEFGHJKLMNPRTWXY]")
ABN_WEIGHTS: Final = (10, 1, 3, 5, 7, 9, 11, 13, 15, 17, 19)
ACN_WEIGHTS: Final = (8, 7, 6, 5, 4, 3, 2, 1)
CCID_LETTERS: Final = "ACEFGHJKLMNPRTWXY"  # the 17 letters CCIDs use, in check-digit order


def abn_checksum_ok(abn: str) -> bool:
    """ABR: subtract 1 from the first digit, weight the 11 digits, the sum is divisible by 89."""
    digits = [int(d) for d in abn]
    digits[0] -= 1
    return sum(d * w for d, w in zip(digits, ABN_WEIGHTS, strict=True)) % 89 == 0


def acn_check_digit(first8: str) -> int:
    """Weights 8..1 on the first eight digits; the check digit is 10 minus the sum modulo 10
    (10 reads as 0)."""
    total = sum(int(d) * w for d, w in zip(first8, ACN_WEIGHTS, strict=True))
    return (10 - total % 10) % 10


def ccid_check_letter(first10: str) -> str:
    """ABF: letters map to 1..17 by CCID_LETTERS, positions weigh 1..10, the letter at
    (sum mod 17) + 1 is the check character."""
    values = [CCID_LETTERS.index(c) + 1 if c.isalpha() else int(c) for c in first10]
    total = sum(v * w for v, w in zip(values, range(1, 11), strict=True))
    return CCID_LETTERS[total % 17]


def validate_abn(raw: str) -> Result[str]:
    """The ABN: 11 digits, spaces ignored, check digits by modulus 89.
    TODO(verify): AU ABN check-digit algorithm (read on abr.business.gov.au 2026-12-11) is kept
    UNOFFICIAL until an expert confirms it; a mismatch is refused as an error here, since the
    ABR publishes the algorithm."""
    return check_tax_id(
        raw,
        name="ABN",
        hint=ABN_HINT,
        pattern=ABN_RE,
        checksum=abn_checksum_ok,
        checksum_status=ChecksumStatus.VERIFIED,
    )


def validate_acn(raw: str) -> Result[str]:
    """The ACN: 9 digits whose last is a check digit; a mismatch is a warning.
    TODO(verify): AU ACN check-digit algorithm (weights 8 to 1, complement to 10), not read on
    ASIC's own page."""
    return check_tax_id(
        raw,
        name="ACN",
        hint=ACN_HINT,
        pattern=ACN_RE,
        checksum=lambda v: acn_check_digit(v[:8]) == int(v[8]),
        checksum_status=ChecksumStatus.UNOFFICIAL,
    )


def validate_ccid(raw: str) -> Result[str]:
    """The Customs Client Identifier: XXX9999999X with the ABF's check letter.
    TODO(verify): AU CCID shape and check letter (ABF calculation routines page, read 2026-12-11)."""
    return check_tax_id(
        raw,
        name="Customs Client Identifier",
        hint=CCID_HINT,
        pattern=CCID_RE,
        checksum=lambda v: ccid_check_letter(v[:10]) == v[10],
        checksum_status=ChecksumStatus.VERIFIED,
    )


def validate_ics_client(raw: str) -> Result[str]:
    """An ICS client id: a valid ABN or a valid CCID (the shape tells them apart)."""
    value = "".join(raw.split()).upper()
    if value[:1].isalpha():
        return validate_ccid(raw)
    return validate_abn(raw)


ABN: Final = TaxIdType(
    "ABN",
    "Australian Business Number (ABN)",
    validate_abn,
    checksum=ChecksumStatus.UNOFFICIAL,
    hint=ABN_HINT,
)
ACN: Final = TaxIdType(
    "ACN",
    "Australian Company Number (ACN)",
    validate_acn,
    checksum=ChecksumStatus.UNOFFICIAL,
    hint=ACN_HINT,
    on_trade_documents=False,
)

REGISTRATIONS: Final = (
    # TODO(verify): GST registration is held against the ABN (no separate number found)
    RegistrationType(
        "GST_REGISTRATION",
        "GST registration (ATO)",
        validate_abn,
        hint="your ABN; record the GST registration against it",
    ),
    # TODO(verify): ICS client registration with a CCID or an ABN as the client id
    RegistrationType(
        "ICS_CLIENT",
        "Integrated Cargo System (ICS) client registration (ABF)",
        validate_ics_client,
        hint=ICS_HINT,
    ),
)
