"""India: company registrations beyond the tax ids (ADR 0078).

- AD code (Authorised Dealer code): issued by the exporter's bank, registered with customs (ICEGATE)
  for each port of export; links shipping bills to the bank for realisation. 14 digits.
  TODO(verify): some banks quote it as 7 + 7 digits; we accept both groupings, 14 digits in all.
- LUT (Letter of Undertaking, GST RFD-11): lets exports go out without paying IGST; valid for one
  financial year. Identified by its GST ARN (15 characters, two letters first).
  TODO(verify): the ARN's inner structure (state code + date + serial) before checking more.
- RCMC (Registration-cum-Membership Certificate): issued by an Export Promotion Council, valid
  five years; numbers are council-specific (free text).
- AEO (Authorised Economic Operator, CBIC): certificate number as issued (free text); tiers have
  their own validity.
"""

from __future__ import annotations

import re
from typing import Final

from app.packs.base import RegistrationType, check_tax_id
from app.validators.result import Result

AD_CODE_RE: Final = re.compile(r"\d{14}")
LUT_ARN_RE: Final = re.compile(r"[A-Z]{2}[0-9A-Z]{13}")


def validate_ad_code(raw: str) -> Result[str]:
    return check_tax_id(raw, name="AD code", hint="14 digits", pattern=AD_CODE_RE)


def validate_lut_arn(raw: str) -> Result[str]:
    return check_tax_id(
        raw, name="LUT ARN", hint="15 characters, starting with two letters", pattern=LUT_ARN_RE
    )


# --- #685 REX statements: the registered exporter number an Indian exporter quotes on a statement
# on origin (EU, Swiss and Norwegian GSP). The Export Inspection Council (a REX competent
# authority) gives the shape as "INREX+10 digit IEC number+ Competent Authority code+ Local
# Authority code", e.g. INREX0345679308EC001 (EIC, "Registered Exporter System" presentation,
# https://www.eicindia.gov.in/WebApp1/resources/PDF/EUGSPPresentation.pdf, read 2026-12-10).
# TODO(verify): IN-REX-NUMBER the Indian REX number's exact shape; we accept INREX + 1-30 letters
# or digits (as the EU's own shape), not only the 20-character EIC example.
IN_REX_RE: Final = re.compile(r"INREX[A-Z0-9]{1,30}")
IN_REX_HINT: Final = "INREX + your IEC + the authority codes, e.g. INREX0345679308EC001"


def validate_in_rex(raw: str) -> Result[str]:
    return check_tax_id(raw, name="REX number", hint=IN_REX_HINT, pattern=IN_REX_RE)


# --- end #685


REGISTRATIONS: Final = (
    RegistrationType(
        "AD_CODE",
        "AD code (authorised dealer bank code)",
        validate_ad_code,
        hint="14 digits, one per port of export",
        multiple=True,
    ),
    RegistrationType(
        "LUT",
        "Letter of Undertaking (GST, export without IGST)",
        validate_lut_arn,
        hint="the ARN of the filed LUT; renew every financial year",
        expires=True,
    ),
    RegistrationType(
        "RCMC",
        "Registration-cum-Membership Certificate",
        hint="as issued by the export promotion council; valid 5 years",
        expires=True,
        multiple=True,
    ),
    RegistrationType(
        "AEO",
        "Authorised Economic Operator certificate",
        hint="certificate number as issued by CBIC",
        expires=True,
    ),
    # --- #685 REX statements (a REX number has no expiry: the EU's REX guidance, ADR 0713)
    RegistrationType(
        "REX", "Registered exporter (REX) number", validate_in_rex, hint=IN_REX_HINT, expires=False
    ),
    # --- end #685
)
