"""China (CN)."""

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
from app.packs.cn.facts import (
    RESIDENCY,
    RETENTION,
    TAX_TREATMENTS,
)
from app.packs.cn.rebate import PARAMETERS, VAT_REBATE
from app.validators.result import Result

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT

# GB 32100-2015: 31 characters, I O Z S V excluded.
USCC_ALPHABET: Final = "0123456789ABCDEFGHJKLMNPQRTUWXY"
_C = "[0-9A-HJ-NPQRTUWXY]"
USCC_RE = re.compile(f"{_C}{{2}}\\d{{6}}{_C}{{10}}")
USCC_WEIGHTS: Final = tuple(pow(3, i, 31) for i in range(17))


def uscc_check_char(first17: str) -> str:
    """ISO 7064 MOD 31-3 style: Σ value·3^i mod 31, check = (31 - Σ mod 31) mod 31."""
    total = sum(USCC_ALPHABET.index(c) * w for c, w in zip(first17, USCC_WEIGHTS, strict=True))
    return USCC_ALPHABET[(31 - total % 31) % 31]


def validate_uscc(raw: str) -> Result[str]:
    """Unified Social Credit Code (统一社会信用代码): registration authority, entity type,
    6-digit administrative division, 9-character organisation code, check character."""
    return check_tax_id(
        raw,
        name="Unified Social Credit Code",
        hint="18 characters",
        pattern=USCC_RE,
        checksum=lambda v: uscc_check_char(v[:17]) == v[17],
        checksum_status=ChecksumStatus.VERIFIED,
    )


PACK = CountryPack(
    code="CN",
    name="China",
    default_currency="CNY",
    fiscal_year_start_month=1,
    # 10-digit commodity code; 13 with the 3-digit CIQ code used on declarations since 2018.
    tariff=TariffSchedule(
        name="China Customs Tariff", import_digits=(10, 13), export_digits=(10, 13)
    ),
    tax_ids=(
        TaxIdType(
            "USCC",
            "Unified Social Credit Code",
            validate_uscc,
            checksum=ChecksumStatus.VERIFIED,
            hint="18 characters",
        ),
    ),
    declarations=(
        DeclarationType(
            "EXPORT_DECLARATION",
            "Export goods declaration (出口货物报关单)",
            EXPORT,
            "China International Trade Single Window",
        ),
        DeclarationType(
            "IMPORT_DECLARATION",
            "Import goods declaration (进口货物报关单)",
            IMPORT,
            "China International Trade Single Window",
        ),
    ),
    incentive_programs=(
        VAT_REBATE,
        IncentiveProgram(
            "PROCESSING_TRADE",
            "Processing trade (bonded materials)",
            IMPORT,
            kind=ProgrammeKind.RELIEF,
        ),
        IncentiveProgram(
            "BONDED_ZONE", "Comprehensive bonded zones", IMPORT, kind=ProgrammeKind.RELIEF
        ),
        IncentiveProgram("FTZ", "Pilot free trade zones", IMPORT, kind=ProgrammeKind.RELIEF),
    ),
    parameters=PARAMETERS,
    customs_systems=("China International Trade Single Window", "GACC H2018"),
    notes=("Fiscal year is the calendar year.",),
    sources=(
        "https://zh.wikipedia.org/wiki/统一社会信用代码",
        "https://www.china-briefing.com/news/hs-codes-in-china-guide/",
        "https://fgk.chinatax.gov.cn/zcfgk/c102416/c5247437/content.html",
    ),
    tax_treatments=TAX_TREATMENTS,
    retention=RETENTION,
    residency=RESIDENCY,
)
