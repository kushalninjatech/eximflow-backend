"""South Africa: company registrations beyond the tax ids (ADR 0078).

- Customs client number: SARS allocates it when a business registers as an importer (client type
  4A1, annexure DA 185.4A1) or an exporter (client type 4A2, DA 185.4A2), now on the RLA eFiling
  platform. Goods declarations carry it as the importer code (SAD box 8) and the exporter code
  (SAD box 2), both "N 8": eight digits. An existing client quotes the same number when it
  registers for another client type, so one number covers importing and exporting.
  70707070 is SARS's general code for declarants who aren't registered; it is not a
  registration, so it is refused here.

Sources, accessed 2026-12-04:
- SARS SC-CF-55-A01 Completion of Goods Declarations, external annexure, revision 6 (effective
  14 August 2026), §1.15.1 Importer Code and the Exporter Code field ("Type and length: N 8").
- SARS SC-CF-23 Completion of DA 185 and DA 186, external manual (effective 9 May 2014), DA 185
  box 2 and the 4A1 / 4A2 annexures.
- SARS Registration, Licensing and Accreditation page (RLA, DA 185 forms).
"""

from __future__ import annotations

import re
from typing import Final

from app.packs.base import RegistrationType, check_tax_id
from app.validators.codes import ValidationCode
from app.validators.result import Result, failed

GOODS_DECLARATIONS: Final = (
    "https://www.sars.gov.za/sc-cf-55-a01-completion-of-goods-declarations-external-annexure/"
)
DA185_MANUAL: Final = (
    "https://www.sars.gov.za/wp-content/uploads/Ops/Manuals/"
    "SC-CF-23-Completion-of-DA-185-and-DA-186-External-Manual.pdf"
)
RLA: Final = "https://www.sars.gov.za/customs-and-excise/registration-licensing-and-accreditation/"

CUSTOMS_CLIENT_RE: Final = re.compile(r"\d{8}")
CUSTOMS_CLIENT_NAME: Final = "SARS customs client number"
CUSTOMS_CLIENT_HINT: Final = "8 digits, as allocated by SARS customs"
# The general customs client number for declarants without their own registration.
GENERAL_CLIENT_NUMBER: Final = "70707070"


def validate_customs_client(raw: str) -> Result[str]:
    """SARS customs client number: eight digits (importer and exporter code, N 8).
    TODO(verify): the customs client number is 8 digits (N 8 in SARS SC-CF-55-A01) and one number
    covers both client types (importer 4A1 and exporter 4A2); confirm on RLA."""
    result = check_tax_id(
        raw, name=CUSTOMS_CLIENT_NAME, hint=CUSTOMS_CLIENT_HINT, pattern=CUSTOMS_CLIENT_RE
    )
    if result.ok and result.value == GENERAL_CLIENT_NUMBER:
        return failed(
            ValidationCode.TAX_ID_FORMAT,
            name=CUSTOMS_CLIENT_NAME,
            hint="the number SARS allocated to the business, not the general code 70707070",
        )
    return result


CUSTOMS_CLIENT: Final = RegistrationType(
    "CUSTOMS_CLIENT",
    "SARS customs client number (importer/exporter)",
    validate_customs_client,
    hint=CUSTOMS_CLIENT_HINT,
    on_trade_documents=True,
)

REGISTRATIONS: Final = (CUSTOMS_CLIENT,)
SOURCES: Final = (GOODS_DECLARATIONS, DA185_MANUAL, RLA)
