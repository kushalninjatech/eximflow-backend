"""Japan: the Qualified Invoice Issuer registration number and the NACCS trader code (#117).
Sources read 2026-12-11, every datum still to verify by an expert (TICKET_STANDARD §10):

- NTA invoice publication site, "What is a registration number" (invoice-kohyo.nta.go.jp,
  about-toroku): a taxable business holding a Corporate Number has "T" + the Corporate Number
  (13 digits); any other taxable business (sole proprietors, associations without legal
  personality) has "T" + 13 digits that are not a My Number and do not repeat a Corporate Number.
  So the check digit of the Corporate Number holds only for corporations: a mismatch warns.
- The same site's search page: the registration number is "T" plus 13 half-width digits.
- NACCS importer/exporter code: no published shape was read, so it is free text.
"""

from __future__ import annotations

import re
from typing import Final

from app.packs.base import ChecksumStatus, RegistrationType, TaxIdType, check_tax_id
from app.packs.jp.corporate import corporate_number_check_digit
from app.validators.result import Result

# TODO(verify): JP-INVOICE-NUMBERING no invoice numbering rule is modelled (the qualified invoice's
# contents are Consumption Tax Act art. 57-4(1); no sequential number is among them).
# TODO(verify): JP-QUALIFIED-INVOICE-NUMBER T followed by 13 digits, check digit only warns
QUALIFIED_INVOICE_RE: Final = re.compile(r"T\d{13}")
QUALIFIED_INVOICE_HINT: Final = "T followed by 13 digits, e.g. T1234567890123"


def validate_qualified_invoice_number(raw: str) -> Result[str]:
    """`T` + 13 digits. A corporation's digits are its Corporate Number, whose check digit is
    tried and only warns when it fails (a sole proprietor's number is not a Corporate Number)."""
    return check_tax_id(
        raw,
        name="Qualified invoice issuer number",
        hint=QUALIFIED_INVOICE_HINT,
        pattern=QUALIFIED_INVOICE_RE,
        checksum=lambda v: corporate_number_check_digit(v[2:]) == int(v[1]),
        checksum_status=ChecksumStatus.UNOFFICIAL,
    )


QUALIFIED_INVOICE_ISSUER: Final = TaxIdType(
    "QUALIFIED_INVOICE_ISSUER",
    "Qualified invoice issuer number (適格請求書発行事業者登録番号)",
    validate_qualified_invoice_number,
    checksum=ChecksumStatus.UNOFFICIAL,
    hint=QUALIFIED_INVOICE_HINT,
    on_trade_documents=True,
)

REGISTRATIONS: Final = (
    # TODO(verify): no published shape for the NACCS importer/exporter code was read; free text
    RegistrationType(
        "NACCS_TRADER_CODE",
        "NACCS importer/exporter code (輸出入者コード)",
        hint="the code as issued for NACCS; no shape is checked",
    ),
)
