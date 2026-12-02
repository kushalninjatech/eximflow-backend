"""Morocco (MA)."""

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
    TaxIdType,
    check_tax_id,
)
from app.packs.facts import Residency
from app.validators.result import Result

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT
ICE_RE = re.compile(r"\d{15}")


def validate_ice(raw: str) -> Result[str]:
    """Identifiant Commun de l'Entreprise: 9-digit enterprise + 4-digit establishment +
    2 control digits; the whole number is divisible by 97 (ISO 7064 MOD 97-10 style)."""
    return check_tax_id(
        raw,
        name="ICE",
        hint="15 digits",
        pattern=ICE_RE,
        checksum=lambda v: int(v) % 97 == 0,
        checksum_status=ChecksumStatus.VERIFIED,
    )


def ice_check_digits(first13: str) -> str:
    return f"{(97 - int(first13) * 100 % 97) % 97:02d}"


PACK = CountryPack(
    code="MA",
    name="Morocco",
    default_currency="MAD",
    fiscal_year_start_month=1,
    tariff=TariffSchedule(
        name="Moroccan customs nomenclature", import_digits=(10,), export_digits=(10,)
    ),
    tax_ids=(
        TaxIdType(
            "ICE",
            "Identifiant Commun de l'Entreprise",
            validate_ice,
            checksum=ChecksumStatus.VERIFIED,
            hint="15 digits",
        ),
    ),
    declarations=(
        DeclarationType(
            "DUM_EXPORT", "Déclaration unique de marchandises (export)", EXPORT, "BADR"
        ),
        DeclarationType(
            "DUM_IMPORT", "Déclaration unique de marchandises (import)", IMPORT, "BADR"
        ),
    ),
    incentive_programs=(
        IncentiveProgram(
            "ACCELERATION_ZONE", "Industrial acceleration zones", IMPORT, kind=ProgrammeKind.RELIEF
        ),
        IncentiveProgram(
            "TEMPORARY_ADMISSION",
            "Admission temporaire (AT/ATPA)",
            IMPORT,
            kind=ProgrammeKind.RELIEF,
        ),
        IncentiveProgram(
            "CUSTOMS_WAREHOUSE", "Customs warehouses", IMPORT, kind=ProgrammeKind.RELIEF
        ),
        IncentiveProgram("DRAWBACK", "Drawback", kind=ProgrammeKind.DRAWBACK),
    ),
    customs_systems=("BADR", "PortNet"),
    notes=(
        "Calendar year by default; companies may choose another 12-month financial year.",
        "ICE is mandatory on invoices and in BADR; companies also hold an IF (tax id) and RC.",
    ),
    sources=(
        "https://www.ice.gov.ma/ICE/Guide_ICE.pdf",
        "https://mag.wcoomd.org/magazine/wco-news-94/dematerialization-of-customs-procedures-morocco/",
    ),
    residency=Residency(suggested_cells=("me-1",)),
)
