"""Taiwan pack, identity (#144): the Unified Business Number (統一編號, UBN), the Bureau of Foreign
Trade registration and the uniform invoice number. Sources read 2026-12-11, every datum still to
verify by an expert (TICKET_STANDARD §10):

- UBN: MOF Fiscal Information Agency, "營利事業統一編號檢查碼邏輯修正說明" (notice of
  110-12-22 and its attachment): 8 digits, multipliers 1 2 1 2 1 2 4 1, each product's digits
  added, the digits of the products summed; the sum must be divisible by 5 (it was 10 before;
  every number valid under the old rule is valid under the new one). When the 7th digit is 7 the
  product 28 contributes either 1 or 0 and either total may be the divisible one. Taken as
  `ChecksumStatus.UNOFFICIAL`: a mismatch warns and never blocks.
- BOFT registration: trade.gov.tw 廠商登記 page: registration is made in the 出進口廠商登記
  system; no registration number shape or validity is stated, so it is free text.
- Uniform invoice number: two letters (字軌) and eight digits, as a file-format rule in the MOF
  zero-rated sales upload guideline (營業稅電子資料申報繳稅作業要點 art. 22(4), 2013 text). Not
  enforced on commercial invoices; `validate_uniform_invoice_number` checks the shape.
"""

from __future__ import annotations

import re
from typing import Final

from app.packs.base import ChecksumStatus, RegistrationType, TaxIdType, check_tax_id
from app.validators.codes import ValidationCode
from app.validators.result import Result, failed, passed

UBN_NOTICE: Final = "https://www.fia.gov.tw/singlehtml/3?cntId=c4d9cff38c8642ef8872774ee9987283"
UNIFORM_INVOICE_SHAPE: Final = "https://law-out.mof.gov.tw/LawContentHistory.aspx?hid=931"

UBN_HINT: Final = "8 digits"
UBN_RE: Final = re.compile(r"\d{8}")
UBN_WEIGHTS: Final = (1, 2, 1, 2, 1, 2, 4, 1)
UNIFORM_INVOICE_HINT: Final = "2 letters and 8 digits, e.g. AB12345678"
UNIFORM_INVOICE_RE: Final = re.compile(r"[A-Za-z]{2}\d{8}")
_SPACES: Final = re.compile(r"[\s-]+")


def _digit_sum(n: int) -> int:
    return n // 10 + n % 10


def ubn_checks_out(value: str) -> bool:
    """The FIA rule: the digits of the products added, divisible by 5. A 7th digit of 7 gives the
    product 28, whose digits add to 10; that is counted as 1 or as 0 and either total passes."""
    sums = [_digit_sum(int(d) * w) for d, w in zip(value, UBN_WEIGHTS, strict=True)]
    if value[6] != "7":
        return sum(sums) % 5 == 0
    rest = sum(sums) - sums[6]
    return any((rest + seventh) % 5 == 0 for seventh in (1, 0))


def validate_ubn(raw: str) -> Result[str]:
    """The UBN: 8 digits, spaces and dashes ignored. A failed check is a warning, not an error.
    TODO(verify): UBN check rule (divisible by 5) as read in the FIA notice, not marked official."""
    return check_tax_id(
        raw,
        name="Unified Business Number",
        hint=UBN_HINT,
        pattern=UBN_RE,
        checksum=ubn_checks_out,
        checksum_status=ChecksumStatus.UNOFFICIAL,
    )


def validate_uniform_invoice_number(raw: str) -> Result[str]:
    """A uniform invoice number: 2 letters (the track) then 8 digits; upper-cased."""
    name = "Uniform invoice number"
    value = _SPACES.sub("", raw).upper()
    if not value:
        return failed(ValidationCode.REQUIRED, field=name)
    if UNIFORM_INVOICE_RE.fullmatch(value) is None:
        return failed(ValidationCode.TAX_ID_FORMAT, name=name, hint=UNIFORM_INVOICE_HINT)
    return passed(value)


UBN: Final = TaxIdType(
    "UBN",
    "Unified Business Number",
    validate_ubn,
    checksum=ChecksumStatus.UNOFFICIAL,
    hint=UBN_HINT,
)

REGISTRATIONS: Final = (
    # TODO(verify): BOFT importer/exporter registration number shape and validity not stated
    RegistrationType(
        "BOFT_REGISTRATION",
        "Importer/exporter registration (Bureau of Foreign Trade)",
        hint="the registration as issued in the BOFT importer/exporter registration system",
    ),
)
