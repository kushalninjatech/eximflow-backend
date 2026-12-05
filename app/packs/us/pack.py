"""United States (US)."""

from __future__ import annotations

import re
from typing import Final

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
from app.packs.us import customs, export_controls
from app.packs.us.drawback import DRAWBACK, PARAMETERS
from app.packs.us.facts import (
    ADVANCE_FILINGS,
    CALENDAR,
    CUSTOMS_VALUE_RULES,
    DE_MINIMIS_PARAMETERS,
    DOCUMENT_LANGUAGES,
    NOTES,
    RESIDENCY,
    RETENTION,
    TAX_TREATMENTS,
)
from app.packs.us.registrations import REGISTRATIONS
from app.validators.result import Result

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT
EIN_RE = re.compile(r"\d{9}")


def _ranges(*spans: tuple[int, int]) -> frozenset[str]:
    return frozenset(f"{n:02d}" for lo, hi in spans for n in range(lo, hi + 1))


# IRS "How EINs are assigned and valid EIN prefixes".
VALID_EIN_PREFIXES: Final[frozenset[str]] = _ranges(
    (1, 6), (10, 16), (20, 27), (30, 48), (50, 68), (71, 77), (80, 88), (90, 95), (98, 99)
)


def validate_ein(raw: str) -> Result[str]:
    """Employer Identification Number: 9 digits (NN-NNNNNNN), campus prefix per IRS; no check
    digit. Also the importer-of-record number on CBP Form 5106."""
    return check_tax_id(
        raw,
        name="EIN",
        hint="9 digits, like 12-3456789",
        pattern=EIN_RE,
        bad_prefix=lambda v: None if v[:2] in VALID_EIN_PREFIXES else v[:2],
    )


def format_ein(value: str) -> str:
    return f"{value[:2]}-{value[2:]}"


PACK = CountryPack(
    code="US",
    name="United States",
    default_currency="USD",
    fiscal_year_start_month=1,
    tariff=TariffSchedule(
        name="HTSUS", import_digits=(10,), export_name="Schedule B", export_digits=(10,)
    ),
    tax_ids=(
        TaxIdType(
            "EIN",
            "Employer Identification Number",
            validate_ein,
            checksum=ChecksumStatus.NONE,
            hint="9 digits",
        ),
    ),
    declarations=(
        DeclarationType(
            "EEI", "Electronic Export Information (AESDirect)", EXPORT, "ACE", schema=customs.EEI
        ),
        DeclarationType(
            "CBP_3461",
            "Entry / immediate delivery (CBP Form 3461)",
            IMPORT,
            "ACE",
            schema=customs.ENTRY,
        ),
        DeclarationType(
            "CBP_7501",
            "Entry summary (CBP Form 7501)",
            IMPORT,
            "ACE",
            schema=customs.ENTRY_SUMMARY,
        ),
        DeclarationType(
            "ISF", "Importer Security Filing (10+2)", IMPORT, "ACE", schema=customs.ISF
        ),
    ),
    incentive_programs=(
        DRAWBACK,
        IncentiveProgram("FTZ", "Foreign-Trade Zones", IMPORT, kind=ProgrammeKind.RELIEF),
        IncentiveProgram(
            "BONDED_WAREHOUSE", "Bonded warehouses", IMPORT, kind=ProgrammeKind.RELIEF
        ),
        IncentiveProgram(
            "TIB", "Temporary importation under bond", IMPORT, kind=ProgrammeKind.RELIEF
        ),
    ),
    parameters=(*PARAMETERS, *DE_MINIMIS_PARAMETERS),
    customs_systems=("CBP ACE", "AESDirect"),
    notes=(
        "Corporations may choose their tax year; calendar year is the default. "
        "The federal government's fiscal year starts 1 October.",
        *NOTES,
    ),
    sources=(
        "https://www.irs.gov/businesses/small-businesses-self-employed/how-eins-are-assigned-and-valid-ein-prefixes",
        "https://hts.usitc.gov/",
        "https://www.law.cornell.edu/uscode/text/19/1313",
    ),
    tax_treatments=TAX_TREATMENTS,
    retention=RETENTION,
    customs_value=CUSTOMS_VALUE_RULES,
    advance_filings=ADVANCE_FILINGS,
    calendar=CALENDAR,
    residency=RESIDENCY,
    registrations=REGISTRATIONS,
    document_languages=DOCUMENT_LANGUAGES,
    export_control_regimes=export_controls.REGIMES,
)
