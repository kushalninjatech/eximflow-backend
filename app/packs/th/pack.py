"""Thailand (TH)."""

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
from app.packs.th.facts import (
    RESIDENCY,
    TAX_TREATMENTS,
)
from app.validators.checksums import weighted_sum
from app.validators.result import Result

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT
# First digit 0: juristic person (DBD); 1-8: personal id categories.
TIN_RE = re.compile(r"[0-8]\d{12}")


def tin_check_digit(first12: str) -> int:
    """Weights 13…2; check = (11 - sum mod 11) mod 10."""
    return (11 - weighted_sum(first12, range(13, 1, -1)) % 11) % 10


def validate_tin(raw: str) -> Result[str]:
    """13-digit tax id: the juristic person registration number for companies (first digit 0)
    or the personal id number."""
    return check_tax_id(
        raw,
        name="Tax ID",
        hint="13 digits",
        pattern=TIN_RE,
        checksum=lambda v: tin_check_digit(v[:12]) == int(v[12]),
        checksum_status=ChecksumStatus.VERIFIED,
    )


PACK = CountryPack(
    code="TH",
    name="Thailand",
    default_currency="THB",
    fiscal_year_start_month=1,
    # AHTN 8 digits + 3-digit statistical code.
    tariff=TariffSchedule(name="Thai Customs Tariff (AHTN)", import_digits=(8, 11)),
    tax_ids=(
        TaxIdType(
            "TIN",
            "Tax identification number",
            validate_tin,
            TaxIdHolder.ANY,
            ChecksumStatus.VERIFIED,
            "13 digits",
        ),
    ),
    declarations=(
        DeclarationType(
            "EXPORT_DECLARATION", "Export declaration (ใบขนสินค้าขาออก)", EXPORT, "e-Customs"
        ),
        DeclarationType(
            "IMPORT_DECLARATION", "Import declaration (ใบขนสินค้าขาเข้า)", IMPORT, "e-Customs"
        ),
    ),
    incentive_programs=(
        IncentiveProgram("BOI", "Board of Investment promotion", IMPORT, kind=ProgrammeKind.RELIEF),
        IncentiveProgram("IEAT_FREE_ZONE", "IEAT free zones", IMPORT, kind=ProgrammeKind.RELIEF),
        IncentiveProgram(
            "SECTION_19_BIS", "Section 19 bis duty drawback", kind=ProgrammeKind.DRAWBACK
        ),
        IncentiveProgram(
            "BONDED_WAREHOUSE", "Bonded warehouses", IMPORT, kind=ProgrammeKind.RELIEF
        ),
    ),
    customs_systems=("Thai NSW", "e-Customs"),
    notes=(
        "Companies choose any 12-month accounting period; the government's year starts 1 October.",
        # TODO(verify): 8 + 3 statistical digits per secondary sources.
        "Declarations use the 8-digit AHTN code plus a 3-digit statistical code.",
    ),
    sources=(
        "https://www.dhl.com/discover/en-th/logistics-advice/import-export-advice/understanding-hs-codes-clearance",
        "https://www.dbd.go.th/",
    ),
    tax_treatments=TAX_TREATMENTS,
    residency=RESIDENCY,
)
