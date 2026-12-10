"""Hong Kong: pack framework v2 facts (ADR 0230) for identity and records (#48). Sources read
2026-12-10; every fact is to verify until an expert reviews it (TICKET_STANDARD §10).

TODO(verify): no customs (C&ED) record-keeping period for import and export declarations found
TODO(verify): Hong Kong has no statutory invoice numbering rule

`NoRule` facts for "no BRN check digit" and "no invoice numbering rule" wait until
tests/packs/test_pack_tiers.py lets a real pack state one (it pins `no_rules == ()` on every pack).
"""

from __future__ import annotations

from typing import Final

from app.packs.facts import (
    RECORDS,
    DocumentLanguageRule,
    HolidaySource,
    PackCalendar,
    Residency,
    ResidencyRule,
    RetentionRule,
    StartEvent,
    Weekday,
    to_verify,
)

RECORD_KEEPING: Final = "https://www.ird.gov.hk/eng/tax/bus_rke.htm"
RECORD_KEEPING_GUIDE: Final = "https://www.ird.gov.hk/eng/pdf/51c_pam.pdf"
GENERAL_HOLIDAYS_2026: Final = "https://www.gov.hk/en/about/abouthk/holiday/2026.htm"
GENERAL_HOLIDAYS_2027: Final = "https://www.gov.hk/en/about/abouthk/holiday/2027.htm"
PCPD_CROSS_BORDER: Final = (
    "https://www.pcpd.org.hk/english/resources_centre/publications/guidance/files/"
    "GN_crossborder_e.pdf"
)
PCPD_MODEL_CLAUSES: Final = (
    "https://www.pcpd.org.hk/english/resources_centre/publications/files/"
    "guidance_model_contractual_clauses.pdf"
)

S51C: Final = "Inland Revenue Ordinance (Cap. 112) s.51C"

RETENTION: Final = (
    RetentionRule(
        code="BUSINESS_RECORDS",
        name="Records of income and expenditure, with their vouchers, invoices and receipts",
        years=7,
        start=StartEvent.ISSUE,
        legal_basis=f"{S51C}: records kept not less than 7 years",
        document_types=("CI", "PL", "CUSTOMS_DEC", "PAYMENT_ADVICE", "LC"),
        notes=(
            "Kept even after the business ceases, until the 7 years have run.",
            "Where losses of earlier years are set off against later profits, IRD advises keeping "
            "the records until 7 years after the end of the year in which the losses are fully "
            "set off.",
        ),
        provenance=to_verify(
            RECORD_KEEPING,
            RECORD_KEEPING_GUIDE,
            what=(
                "IRD pages state 'not less than 7 years' and 'seven years from the transaction "
                "date'; confirm the start in s.51C itself (counted here from the record's date) "
                "and whether the loss-carry-forward extension is a legal duty or IRD advice."
            ),
        ),
    ),
)

DOCUMENT_LANGUAGES: Final = (
    DocumentLanguageRule(
        document=RECORDS,
        languages=("en", "zh"),
        rule="Business records are kept in English or Chinese (either one suffices).",
        provenance=to_verify(
            RECORD_KEEPING,
            what=(
                "IRD's record-keeping page reads 'sufficient records in the English or Chinese "
                "language'; confirm against s.51C that either language alone is enough."
            ),
        ),
    ),
)

RESIDENCY: Final = Residency(
    suggested_cells=("ap-1",),
    rules=(
        ResidencyRule(
            code="PDPO_TRANSFERS",
            summary=(
                "No data localisation: personal data may be kept outside Hong Kong. PDPO s.33, "
                "which would restrict transfers abroad, has never been brought into force; the "
                "PCPD's model contractual clauses for cross-border transfers are recommended, "
                "not required."
            ),
            legal_basis="Personal Data (Privacy) Ordinance (Cap. 486) s.33 (not in force)",
            provenance=to_verify(
                PCPD_CROSS_BORDER,
                PCPD_MODEL_CLAUSES,
                what=(
                    "PCPD pages refused automated reads on 2026-12-10; confirm that s.33 is "
                    "still not in force and that no PDPO amendment since 2022 restricts "
                    "cross-border transfers or requires local storage."
                ),
            ),
        ),
    ),
)

CALENDAR: Final = (
    PackCalendar(
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="HK",
        holiday_categories=("optional",),
        notes=(
            "Every Sunday is a general holiday; the government works Monday to Friday.",
            "General holidays 2026 and 2027 as published by GovHK; a holiday falling on a Sunday "
            "moves to the next day that is not a general holiday.",
            "The calendar reads the holidays package's `optional` category for Hong Kong, which "
            "includes Good Friday and the day following it (3-4 April 2026, 26-27 March 2027) "
            "and matches the GovHK lists; the package's default (`public`) category omits them.",
        ),
        provenance=to_verify(
            GENERAL_HOLIDAYS_2026,
            GENERAL_HOLIDAYS_2027,
            what=(
                "Dates match GovHK's general holiday lists for 2026 and 2027 (the holidays "
                "package's `optional` category). Confirm "
                "with a customs broker that Saturday is not a working day for C&ED deadlines."
            ),
        ),
    ),
)
