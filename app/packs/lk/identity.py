"""Sri Lanka: the TIN and the registrations an exporter or importer holds (#307). Sources read
2026-12-11, every datum still to verify by an expert (TICKET_STANDARD §10):

- TIN: "The Taxpayer Identification Number (TIN) of the supplier, consisting of nine (9) digits,
  issued by the Commissioner General of Inland Revenue" (IRD Gazette Extraordinary 2481/22 of
  2026). No check digit is published.
- VAT: Sri Lanka Customs' e-Registration FAQ (2021): "If you wish to import or export goods, you
  should have a valid VAT certificate. It may be either a temporary (ends with 2525) or a
  permanent (ends with 7000) VAT." and "Characteristically, the 1st nine digits of the TIN and VAT
  should tally" and "The usual VAT certificate should contain a 13-digit number."
- Customs e-Registration (ereg.customs.gov.lk), the ASYCUDA World user registration and the Web
  VAT Database registration are the Customs Registration Guide's registration pathways for
  traders; no number shape is published for any of them.
"""

from __future__ import annotations

import re
from typing import Final

from app.packs.base import ChecksumStatus, RegistrationType, TaxIdType, check_tax_id
from app.validators.result import Result

IRD_TIN_GAZETTE: Final = (
    "https://www.ird.gov.lk/en/publications/Gazette_Documents/2026_2481-22_E.pdf"
)
CUSTOMS_EREG_FAQ: Final = "https://www.customs.gov.lk/wp-content/uploads/2021/06/eReg-FAQs.pdf"
CUSTOMS_REGISTRATION_GUIDE: Final = "https://www.customs.gov.lk/services/registration-guide/"
CUSTOMS_EREG_PORTAL: Final = "https://ereg.customs.gov.lk/registrations/login"
CUSTOMS_VAT_DATABASE: Final = "http://adp.customs.gov.lk/vat/"
CUSTOMS_ICT_DIRECTORATE: Final = (
    "https://www.customs.gov.lk/about-us/directorates-and-divisions/ict-directorate/"
)

TIN_HINT: Final = "9 digits"
VAT_HINT: Final = "13 digits; the first 9 are the TIN (permanent numbers end 7000, temporary 2525)"
TIN_RE: Final = re.compile(r"\d{9}")
VAT_RE: Final = re.compile(r"\d{13}")


def validate_tin(raw: str) -> Result[str]:
    """The IRD Taxpayer Identification Number: 9 digits, spaces, dashes, dots and slashes ignored.
    TODO(verify): 9 digits with no published check digit (ChecksumStatus.NONE)."""
    return check_tax_id(
        raw,
        name="Taxpayer Identification Number",
        hint=TIN_HINT,
        pattern=TIN_RE,
        checksum_status=ChecksumStatus.NONE,
    )


def validate_vat_registration(raw: str) -> Result[str]:
    """The VAT registration number as printed on the IRD certificate: 13 digits.
    TODO(verify): 13 digits, first 9 equal to the TIN (Customs FAQ, 2021), 7000 or 2525 at the end;
    only the length is checked."""
    return check_tax_id(
        raw,
        name="VAT registration number",
        hint=VAT_HINT,
        pattern=VAT_RE,
        checksum_status=ChecksumStatus.NONE,
    )


TIN: Final = TaxIdType(
    "TIN",
    "Taxpayer Identification Number (TIN)",
    validate_tin,
    checksum=ChecksumStatus.NONE,
    hint=TIN_HINT,
)

REGISTRATIONS: Final = (
    # TODO(verify): VAT registration is mandatory for persons importing or exporting goods for
    # commercial purposes (secondary sources); Customs requires a valid VAT certificate to register
    RegistrationType(
        "VAT_REGISTRATION",
        "VAT registration (IRD)",
        validate_vat_registration,
        hint=VAT_HINT,
        on_trade_documents=True,
    ),
    # TODO(verify): number shape of the Customs e-Registration; free text
    RegistrationType(
        "CUSTOMS_E_REGISTRATION",
        "Customs e-Registration (importer or exporter)",
        hint="the registration number or reference issued through ereg.customs.gov.lk",
    ),
    # TODO(verify): ASYCUDA World user registration is free text
    RegistrationType(
        "ASYCUDA_USER",
        "ASYCUDA World user registration",
        hint="the user or account id issued by Sri Lanka Customs' ICT Directorate",
    ),
    # TODO(verify): Web VAT Database registration is free text
    RegistrationType(
        "WEB_VAT_DATABASE",
        "Web VAT Database registration (Customs)",
        hint="the registration reference issued by Sri Lanka Customs",
    ),
)
