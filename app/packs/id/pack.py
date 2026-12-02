"""Indonesia (ID)."""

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
from app.packs.facts import Residency
from app.validators.checksums import luhn_valid
from app.validators.result import Result

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT
# 16 digits since 14 Jul 2022 (NIK for resident individuals; "0" + legacy 15 for others);
# legacy 15 digits (2 type + 6 serial + 1 check + 3 office + 3 branch).
NPWP_RE = re.compile(r"\d{15,16}")


def npwp_check_ok(value: str) -> bool:
    """Luhn over the type + serial + check block of legacy-derived numbers. A 16-digit number not
    starting with 0 is a NIK, which has no check digit."""
    if len(value) == 15:
        return luhn_valid(value[:9])
    if value[0] == "0":
        return luhn_valid(value[1:10])
    return True


def validate_npwp(raw: str) -> Result[str]:
    return check_tax_id(
        raw,
        name="NPWP",
        hint="16 digits (or legacy 15)",
        pattern=NPWP_RE,
        checksum=npwp_check_ok,
        checksum_status=ChecksumStatus.UNOFFICIAL,
    )


def npwp16(value: str) -> str:
    """The 16-digit form of a (normalised) NPWP: legacy 15-digit numbers get a leading 0."""
    return "0" + value if len(value) == 15 else value


PACK = CountryPack(
    code="ID",
    name="Indonesia",
    default_currency="IDR",
    fiscal_year_start_month=1,
    tariff=TariffSchedule(name="BTKI 2022 (AHTN)", import_digits=(8,)),
    tax_ids=(
        TaxIdType(
            "NPWP",
            "Taxpayer identification number (NPWP)",
            validate_npwp,
            TaxIdHolder.ANY,
            ChecksumStatus.UNOFFICIAL,
            "16 digits",
        ),
    ),
    declarations=(
        DeclarationType("PEB", "Export declaration (PEB, BC 3.0)", EXPORT, "CEISA 4.0"),
        DeclarationType("PIB", "Import declaration (PIB, BC 2.0)", IMPORT, "CEISA 4.0"),
    ),
    incentive_programs=(
        IncentiveProgram(
            "KITE", "KITE (import facility for export purposes)", IMPORT, kind=ProgrammeKind.RELIEF
        ),
        IncentiveProgram(
            "BONDED_ZONE", "Kawasan Berikat (bonded zones)", IMPORT, kind=ProgrammeKind.RELIEF
        ),
        IncentiveProgram("KEK", "Special economic zones (KEK)", IMPORT, kind=ProgrammeKind.RELIEF),
        IncentiveProgram("FTZ", "Free trade zones", IMPORT, kind=ProgrammeKind.RELIEF),
    ),
    customs_systems=("CEISA 4.0", "INSW / LNSW"),
    notes=(
        "Branches are identified by NITKU (NPWP + 6-digit suffix).",
        "Calendar year by default; companies may choose another 12-month book year.",
    ),
    sources=(
        "https://www.oecd.org/content/dam/oecd/en/topics/policy-issue-focus/aeoi/indonesia-tin.pdf",
        "https://pajak.go.id/en/node/114311",
    ),
    residency=Residency(suggested_cells=("ap-1",)),
)
