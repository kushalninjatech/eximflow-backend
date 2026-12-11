"""Bangladesh: the e-TIN, the BIN and the trader registrations (ERC, IRC) a trading house holds
(#262). Sources read 2026-12-11, every datum still to verify by an expert (TICKET_STANDARD §10):

- e-TIN: 12 digits (NBR; shape from the research notes, south-asia.md Bangladesh row 1).
- BIN: 13 digits, a 9-digit core plus a 4-digit VAT division code; older 9-digit forms are still
  accepted. No check-digit algorithm is published, so the shape is checked and nothing else
  (ChecksumStatus.NONE).
- ERC / IRC: issued by the Office of the Chief Controller of Imports and Exports (CCI&E) under
  the Importers, Exporters and Indentors (Registration) Order, 2023. The Order's text and its
  validity/renewal clause could not be read on an official page (ccie.gov.bd home page only), so
  no validity period is modelled: the person enters the expiry printed on the certificate and the
  expiry reminders run from it.
"""

from __future__ import annotations

import re
from typing import Final

from app.packs.base import ChecksumStatus, RegistrationType, TaxIdHolder, TaxIdType, check_tax_id
from app.validators.result import Result

# VAT & SD Act 2012 BIN: 9-digit core (8 serial + check digit, algorithm unpublished) + 4-digit
# VAT division code; older 9-digit forms still appear.
BIN_RE: Final = re.compile(r"\d{9}(?:\d{4})?")
ETIN_RE: Final = re.compile(r"\d{12}")
BIN_HINT: Final = "13 digits (9 + 4)"
ETIN_HINT: Final = "12 digits"


def validate_bin(raw: str) -> Result[str]:
    """TODO(verify): BIN is 13 digits (9-digit core + 4-digit division code) with no published
    check digit; the older 9-digit form is accepted."""
    return check_tax_id(raw, name="BIN", hint=BIN_HINT, pattern=BIN_RE)


def validate_etin(raw: str) -> Result[str]:
    """TODO(verify): e-TIN is 12 digits with no published check digit."""
    return check_tax_id(raw, name="e-TIN", hint=ETIN_HINT, pattern=ETIN_RE)


BIN: Final = TaxIdType(
    "BIN",
    "Business Identification Number (VAT)",
    validate_bin,
    checksum=ChecksumStatus.NONE,
    hint=BIN_HINT,
)

ETIN: Final = TaxIdType(
    "ETIN",
    "e-TIN (taxpayer identification number)",
    validate_etin,
    TaxIdHolder.ANY,
    ChecksumStatus.NONE,
    ETIN_HINT,
)

REGISTRATIONS: Final = (
    # TODO(verify): ERC/IRC validity and renewal under the 2023 Order; number shape not found
    RegistrationType(
        "ERC",
        "Export Registration Certificate (CCI&E)",
        hint="the certificate number as issued by the Chief Controller of Imports and Exports",
        expires=True,
    ),
    RegistrationType(
        "IRC",
        "Import Registration Certificate (CCI&E)",
        hint="the certificate number as issued by the Chief Controller of Imports and Exports",
        expires=True,
    ),
)
