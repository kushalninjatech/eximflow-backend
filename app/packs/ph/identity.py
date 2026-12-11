"""Philippines: the BIR TIN and the registrations a trader holds (#243). Sources searched
2026-12-11, every datum still to verify by an expert (TICKET_STANDARD §10). The BIR and BOC pages
could mostly not be opened (403), so the points below come from search snippets of official
documents, not from a clause read in full:

- TIN: "nine (9)-digit Taxpayer Identification Number (TIN) with five (5)-digit Branch Code of the
  Seller" (BIR RMC 5-2021 Annex B); "the branch code consists of five digits (i.e. 00000)"
  (BIR eBIRForms installation guide); older BIR forms and eFPS help call the last 3 digits of the
  12-digit TIN the branch code, "defaulted to 000" when blank. BIR publishes no check digit, so the
  TIN is format-checked only (ChecksumStatus.NONE).
- BOC accreditation: enrolment in the Client Profile Registration System (CPRS) is mandatory for
  the automated cargo clearance system; an importer's accreditation runs 3 years from issuance
  (BOC CAO 01-2026, amending CAO 07-2022). The certificate number has no published shape (free
  text).
- SEC (companies) and DTI (sole proprietors, business names) registration numbers have no
  published shape here (free text).
"""

from __future__ import annotations

import re
from typing import Final

from app.packs.base import ChecksumStatus, RegistrationType, TaxIdType, check_tax_id
from app.validators.result import Result

BIR_RMC_5_2021: Final = "https://bir-cdn.bir.gov.ph/local/pdf/RMC%20No.%205-2021%20Annex%20B.pdf"
BOC_CAO_01_2026: Final = "https://customs.gov.ph/wp-content/uploads/2026/04/2026CAO-01-2026.pdf"

TIN_HINT: Final = "9 digits and a 3- or 5-digit branch code, e.g. 123-456-789-000"
# 9 digits, then a branch code of 3 (older) or 5 (newer) digits: 12 or 14 digits in all.
TIN_RE: Final = re.compile(r"\d{9}(?:\d{3}|\d{5})")


def validate_tin(raw: str) -> Result[str]:
    """The BIR TIN: nine digits plus a 3- or 5-digit branch code (000 / 00000 for the head
    office); spaces, dashes and dots ignored.
    TODO(verify): PH TIN shape, 9 digits + 3- or 5-digit branch, no published check digit."""
    return check_tax_id(
        raw,
        name="TIN",
        hint=TIN_HINT,
        pattern=TIN_RE,
        checksum_status=ChecksumStatus.NONE,
    )


TIN: Final = TaxIdType(
    "TIN",
    "Tax Identification Number (BIR TIN)",
    validate_tin,
    checksum=ChecksumStatus.NONE,
    hint=TIN_HINT,
)

REGISTRATIONS: Final = (
    # TODO(verify): BOC accreditation through CPRS, valid 3 years; certificate number free text
    RegistrationType(
        "BOC_ACCREDITATION",
        "Bureau of Customs accreditation (CPRS importer / exporter)",
        hint="the accreditation or CPRS registration number as the BOC issued it; renew when it lapses",
        expires=True,
    ),
    # TODO(verify): SEC registration number format (companies, partnerships)
    RegistrationType(
        "SEC_REGISTRATION",
        "SEC registration (companies)",
        hint="the registration number on the SEC certificate of incorporation",
    ),
    # TODO(verify): DTI business name registration number and its validity (sole proprietors)
    RegistrationType(
        "DTI_REGISTRATION",
        "DTI business name registration (sole proprietors)",
        hint="the business name registration number on the DTI certificate; renew when it lapses",
        expires=True,
    ),
)
