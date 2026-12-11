"""Bangladesh: pack framework v2 facts (ADR 0230), verified ones only (Standard pack). Source:
docs/product/research/global/south-asia.md (Bangladesh rows)."""

from __future__ import annotations

# TODO(verify): no statutory invoice numbering pattern found (the Act requires a serially numbered
# tax invoice; Mushak 6.3 rules not read), so no NumberingRule is stated.
# `NoRule` for "no published check digit" waits: tests/packs/test_pack_tiers.py pins `no_rules == ()`
# on every real pack.
from typing import Final

from app.packs.base import TRADE_RECORD_TYPES
from app.packs.facts import (
    Destination,
    HolidaySource,
    PackCalendar,
    Residency,
    ResidencyRule,
    RetentionRule,
    StartEvent,
    TaxEffect,
    TaxTreatment,
    Weekday,
    to_verify,
    verified,
)

VAT_ACT_GOV: Final = "https://bdlaws.minlaw.gov.bd/act-1180.html"  # not opened in a browser
CCIE: Final = "https://ccie.gov.bd"
CABINET: Final = "https://cabinet.gov.bd"
DPP: Final = "https://dpp.gov.bd"
VAT_ACT: Final = "https://bangladeshtradeportal.gov.bd/kcfinder/upload/files/Value%20Added%20Tax%20and%20Supplementary%20Duty%20Act,%202012%20English.pdf"

TAX_TREATMENTS: Final = (
    TaxTreatment(
        code="EXPORT_ZERO_RATED",
        name="Export, zero-rated",
        applies_when="Supply of goods for export, other than goods exported for re-import",
        legal_basis="VAT and Supplementary Duty Act 2012 s.21(1), s.23(1)",
        destinations=(Destination.ABROAD,),
        effect=TaxEffect.ZERO_RATED,
        provenance=verified(VAT_ACT),
    ),
)

RETENTION: Final = (
    RetentionRule(
        code="VAT_RECORDS",
        name="Accounts, documents and records, customs documentation included",
        years=5,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        legal_basis="VAT and Supplementary Duty Act 2012 s.107(1), (2)(d): up to 5 years, "
        "including all customs documentation on imports and exports",
        document_types=tuple(sorted(TRADE_RECORD_TYPES)),
        provenance=to_verify(
            VAT_ACT,
            VAT_ACT_GOV,
            what=(
                "s.107(1) read 2026-12-11 in the 2012 text as enacted: 'Every taxpayer shall, in "
                "such form and manner as may be prescribed, keep, upto 5 (five) years, all "
                "accounts, documents, and other records'; s.107(2)(d) 'all customs documentation "
                "relating to imports and exports of goods by the person'. Later amendments not "
                "checked. No start of the period is named, so the end of the calendar year is "
                "assumed (later than the record date, never earlier); confirm the start."
            ),
        ),
    ),
)

RESIDENCY: Final = Residency(
    # Reasoning (the owner decides cells): in-1 is the nearest cell to Dhaka; the Personal Data
    # Protection Ordinance 2025 reportedly requires "confidential" and "restricted" personal data
    # to be stored in Bangladesh, which neither cell satisfies, so the localisation scope decides
    # whether a Bangladesh cell is needed.
    suggested_cells=("in-1",),
    rules=(
        ResidencyRule(
            code="PDP_ORDINANCE_LOCALISATION",
            summary=(
                "Personal Data Protection Ordinance 2025 (No. 61 of 2025, gazetted 6 November "
                "2025) and the Personal Data Protection Bill 2026: 'confidential' and "
                "'restricted' personal data must be stored in Bangladesh; other transfers abroad "
                "need equivalent protection."
            ),
            legal_basis="Personal Data Protection Ordinance 2025 (Ordinance No. 61 of 2025)",
            provenance=to_verify(
                DPP,
                what=(
                    "No official text was read: the gazette site (dpp.gov.bd) gave only its home "
                    "page, and the summary comes from news reports (not sources). Confirm the "
                    "Ordinance's text or the enacted 2026 Act, which data classes must stay in "
                    "Bangladesh and whether a 2026 amendment narrowed localisation."
                ),
            ),
        ),
    ),
)

CALENDAR: Final = (
    PackCalendar(
        weekend=(Weekday.FRI, Weekday.SAT),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="BD",
        notes=(
            "Government offices and customs work Sunday to Thursday; Friday and Saturday are the "
            "weekly holidays.",
            "The fixed national days (21 Feb, 26 Mar, 1 May, 5 Aug, 16 Dec, 25 Dec) come from the "
            "holidays package. Lunar holidays (Eid, Shab-e-Barat, Ashura and the like) are "
            "approximate there and each year's cabinet notice, with its extra executive-order "
            "days, may differ (for example the Eid-ul-Azha block).",
        ),
        provenance=to_verify(
            CABINET,
            what=(
                "The official 2026 and 2027 holiday notices (Cabinet Division / Ministry of "
                "Public Administration) could not be read: only the home page was reachable and "
                "news reports are not sources. Compare the package's 2026 and 2027 dates, lunar "
                "holidays and executive-order days with the notices, and confirm Friday-Saturday "
                "as the weekend for customs deadlines."
            ),
        ),
    ),
)
