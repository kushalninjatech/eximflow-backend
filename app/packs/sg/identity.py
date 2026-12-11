"""Singapore: the Unique Entity Number (UEN), GST registration and the Customs Account (#160).
Sources, 2026-12-11; every datum still to verify by an expert (TICKET_STANDARD §10):

- Shapes come from the orchestrator's research (docs/product/research/global/asean.md,
  Singapore row 1, ACRA examples 53499999V, 201812121R, T18LL7777F, T20VC0001A). The ACRA and
  uen.gov.sg pages refused or moved on 2026-12-11 (uen.gov.sg redirects to bizfile.gov.sg;
  not read), so the shapes are not read on a primary page by this ticket.
- No check-letter algorithm is published (research row 1), so the trailing letter is not
  checked (ChecksumStatus.NONE). The pack states no `NoRule` for it: tests/packs/test_pack_tiers.py
  pins `no_rules == ()` on every real pack.
"""

from __future__ import annotations

import re
from typing import Final

from app.packs.base import (
    ChecksumStatus,
    RegistrationType,
    TaxIdType,
    check_tax_id,
)
from app.validators.codes import ValidationCode
from app.validators.result import Result, failed, passed, warning

UEN_HINT: Final = (
    "business 8 digits + letter; company 4-digit year + 5 digits + letter; "
    "other T/S/R + 2-digit year + 2 letters + 4 digits + letter"
)
GST_HINT: Final = "the UEN for a company; another registrant keeps the number IRAS issued"

# Business (ROB, 9 chars): nnnnnnnnX
BUSINESS_RE: Final = re.compile(r"\d{8}[A-Z]")
# Local company (10 chars): yyyynnnnnX, the year of incorporation
LOCAL_COMPANY_RE: Final = re.compile(r"(?:19|20)\d{2}\d{5}[A-Z]")
# Other entities (10 chars): TyyPQnnnnX, T/S/R + 2-digit year + 2-letter entity type
OTHER_ENTITY_RE: Final = re.compile(r"[RST]\d{2}[A-Z]{2}\d{4}[A-Z]")
UEN_RES: Final = (BUSINESS_RE, LOCAL_COMPANY_RE, OTHER_ENTITY_RE)
# TODO(verify): the three UEN shapes are inferred from ACRA examples; no check letter is checked


def _shaped(raw: str, pattern: re.Pattern[str], *, name: str, hint: str) -> Result[str]:
    return check_tax_id(
        raw, name=name, hint=hint, pattern=pattern, checksum_status=ChecksumStatus.NONE
    )


def validate_uen_business(raw: str) -> Result[str]:
    return _shaped(raw, BUSINESS_RE, name="UEN", hint="8 digits + letter")


def validate_uen_local_company(raw: str) -> Result[str]:
    return _shaped(raw, LOCAL_COMPANY_RE, name="UEN", hint="4-digit year + 5 digits + letter")


def validate_uen_other(raw: str) -> Result[str]:
    return _shaped(
        raw,
        OTHER_ENTITY_RE,
        name="UEN",
        hint="T, S or R + 2-digit year + 2 letters + 4 digits + letter",
    )


def validate_uen(raw: str) -> Result[str]:
    """A UEN in any of its three shapes; the check letter is not verified."""
    for check in (validate_uen_business, validate_uen_local_company, validate_uen_other):
        result = check(raw)
        if result.ok:
            return result
    return _shaped(raw, re.compile(r"(?!)"), name="UEN", hint=UEN_HINT)


def validate_gst_registration(raw: str) -> Result[str]:
    """A GST registration number: the UEN for companies; any other number IRAS issued (no
    published shape) is kept as free text with a warning, never refused."""
    # TODO(verify): GST number shape for registrants without a UEN (IRAS)
    uen = validate_uen(raw)
    if uen.ok:
        return uen
    value = " ".join(raw.split())
    if not value:
        return uen
    if len(value) > 64:
        return failed(
            ValidationCode.TAX_ID_FORMAT,
            name="GST registration number",
            hint="at most 64 characters",
        )
    return passed(
        value, warning(ValidationCode.TAX_ID_FORMAT, name="GST registration number", hint=GST_HINT)
    )


UEN: Final = TaxIdType(
    "UEN",
    "Unique Entity Number",
    validate_uen,
    checksum=ChecksumStatus.NONE,
    hint=UEN_HINT,
)

REGISTRATIONS: Final = (
    # TODO(verify): GST registration number is the UEN for companies
    RegistrationType(
        "GST_REGISTRATION",
        "GST registration (IRAS)",
        validate_gst_registration,
        hint=GST_HINT,
        on_trade_documents=True,
    ),
    # TODO(verify): Customs Account activated in TradeNet; no published number shape
    RegistrationType(
        "CUSTOMS_ACCOUNT",
        "Customs Account (Singapore Customs, TradeNet)",
        hint=(
            "activated in TradeNet by key personnel before any permit application; enter the "
            "account reference as shown, if any"
        ),
    ),
)
