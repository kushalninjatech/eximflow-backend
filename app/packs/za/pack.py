"""South Africa (ZA)."""

from __future__ import annotations

import re

from app.core.constants import TradeDirection
from app.packs.base import (
    ChecksumStatus,
    CountryPack,
    DeclarationType,
    IncentiveProgram,
    ProgrammeKind,
    TariffSchedule,
    TaxIdHolder,
    TaxIdType,
    check_tax_id,
)
from app.packs.za.facts import (
    RESIDENCY,
    RETENTION,
    TAX_TREATMENTS,
)
from app.validators.checksums import luhn_valid
from app.validators.result import Result

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT
VAT_RE = re.compile(r"4\d{9}")
INCOME_TAX_RE = re.compile(r"[01239]\d{9}")


def validate_vat(raw: str) -> Result[str]:
    """SARS VAT vendor number: 10 digits starting with 4. The Luhn check is reported by
    secondary sources but not stated by SARS for VAT numbers, hence UNOFFICIAL."""
    return check_tax_id(
        raw,
        name="VAT number",
        hint="10 digits starting with 4",
        pattern=VAT_RE,
        checksum=luhn_valid,
        checksum_status=ChecksumStatus.UNOFFICIAL,
    )


def validate_income_tax_reference(raw: str) -> Result[str]:
    """SARS income tax reference: 10 digits starting 0, 1, 2, 3 or 9; modulus 10 (Luhn) check
    per the SARS external BRS."""
    return check_tax_id(
        raw,
        name="Income tax reference number",
        hint="10 digits starting with 0, 1, 2, 3 or 9",
        pattern=INCOME_TAX_RE,
        checksum=luhn_valid,
        checksum_status=ChecksumStatus.VERIFIED,
    )


PACK = CountryPack(
    code="ZA",
    name="South Africa",
    default_currency="ZAR",
    fiscal_year_start_month=3,
    # TODO(verify): tariff lines carry a check digit ("CD" column) after the 8 digits; its
    # algorithm is not implemented, so 9-digit codes are accepted on shape only.
    tariff=TariffSchedule(name="Customs and Excise Act Schedule 1", import_digits=(8, 9)),
    tax_ids=(
        TaxIdType(
            "VAT",
            "VAT registration number",
            validate_vat,
            checksum=ChecksumStatus.UNOFFICIAL,
            hint="10 digits starting with 4",
        ),
        TaxIdType(
            "INCOME_TAX",
            "Income tax reference number",
            validate_income_tax_reference,
            TaxIdHolder.ANY,
            ChecksumStatus.VERIFIED,
            "10 digits",
        ),
    ),
    declarations=(
        DeclarationType(
            "EXPORT_DECLARATION", "Customs declaration, export (SAD500)", EXPORT, "SARS customs"
        ),
        DeclarationType(
            "IMPORT_DECLARATION", "Customs declaration, import (SAD500)", IMPORT, "SARS customs"
        ),
    ),
    incentive_programs=(
        IncentiveProgram(
            "SCHEDULE_4_REBATE", "Schedule 4 rebates", IMPORT, kind=ProgrammeKind.RELIEF
        ),
        IncentiveProgram(
            "SCHEDULE_5_DRAWBACK", "Schedule 5 drawbacks", kind=ProgrammeKind.DRAWBACK
        ),
        IncentiveProgram("SEZ", "Special economic zones", IMPORT, kind=ProgrammeKind.RELIEF),
    ),
    customs_systems=("SARS eFiling (customs)",),
    notes=(
        "Companies choose their financial year; a February year-end (March start) is common. "
        "The government's year starts 1 April.",
        # TODO(verify): customs client number format (not validated yet).
        "Importers and exporters register for a customs client number.",
    ),
    sources=(
        "https://www.sars.gov.za/wp-content/uploads/Docs/3rdParty/SARS_External-BRS-Insurance-Payments-INS_v1.0.3.pdf",
        "https://www.sars.gov.za/legal-lprim-ce-sch1p1chpt1-to-99-schedule-no-1-part-1-chapters-1-to-99",
    ),
    tax_treatments=TAX_TREATMENTS,
    retention=RETENTION,
    residency=RESIDENCY,
)
