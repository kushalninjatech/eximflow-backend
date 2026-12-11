"""Australia: pack framework v2 facts (ADR 0230) for identity and records (#341). Sources read
2026-12-11; every fact is to verify until an expert reviews it (TICKET_STANDARD §10).

TODO(verify): Australia has no statutory tax invoice numbering rule (ATO page not readable)
TODO(verify): AU financial year runs 1 July to 30 June (no official page read)

A `NoRule` for numbering waits: tests/packs/test_pack_tiers.py pins `no_rules == ()` on every
real pack, so the statement lives in docs/reference/verify_register.yaml (AU-INVOICE-NUMBERING).
"""

from __future__ import annotations

from typing import Final

from app.core.constants import TradeDirection
from app.packs.facts import (
    HolidaySource,
    PackCalendar,
    Residency,
    ResidencyRule,
    RetentionRule,
    StartEvent,
    Weekday,
    to_verify,
)

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT

CUSTOMS_ACT_S240: Final = (
    "https://www.legislation.gov.au/C1901A00006/2022-01-01/2022-01-01/text/1/epub/OEBPS/"
    "document_2/document_2.html"
)
EXPORTER_OBLIGATIONS: Final = (
    "https://www.abf.gov.au/exporting-subsite/files/fact-sheets/"
    "exporter-obligations-reporting-requirements.pdf"
)
ATO_RECORD_KEEPING: Final = (
    "https://www.ato.gov.au/businesses-and-organisations/preparing-lodging-and-paying/"
    "record-keeping-for-business"
)
OAIC_APP8: Final = (
    "https://www.oaic.gov.au/privacy/australian-privacy-principles/"
    "australian-privacy-principles-guidelines/"
    "chapter-8-app-8-cross-border-disclosure-of-personal-information"
)
PUBLIC_HOLIDAYS: Final = "https://www.fairwork.gov.au/employment-conditions/public-holidays"
SKELETON_RESEARCH: Final = (
    "https://github.com/Eximflow/eximflow-backend/blob/dev/docs/product/research/global/"
    "east-asia-oceania.md#australia-au"
)

RETENTION: Final = (
    RetentionRule(
        code="CUSTOMS_IMPORT_DOCUMENTS",
        name="Commercial documents of imported goods",
        years=5,
        start=StartEvent.IMPORT_ENTRY,
        direction=IMPORT,
        legal_basis="Customs Act 1901 s 240(1AA), (1B): 5 years",
        document_types=("CUSTOMS_DEC", "CI", "PL"),
        notes=(
            "s 240(1AA) counts the 5 years from the return given to the Department (s 69, 70 or "
            "105C); s 240(1B) from the time the goods were imported. Brokers who make entries "
            "also keep them.",
        ),
        provenance=to_verify(
            CUSTOMS_ACT_S240,
            EXPORTER_OBLIGATIONS,
            what=(
                "s 240(1AA) reads 'until the end of the period of 5 years after the giving of the "
                "return' and (1B) '5 years from the time when the goods were imported'; confirm "
                "which start applies to an importer's own records (modelled as the import entry) "
                "and that the 2022 text read is still current."
            ),
        ),
    ),
    RetentionRule(
        code="CUSTOMS_EXPORT_DOCUMENTS",
        name="Commercial documents of exported goods",
        years=5,
        start=StartEvent.EXPORT,
        direction=EXPORT,
        legal_basis="Customs Act 1901 s 240(1A): 5 years after the goods were exported",
        document_types=("CUSTOMS_DEC", "CI", "PL"),
        provenance=to_verify(
            CUSTOMS_ACT_S240,
            EXPORTER_OBLIGATIONS,
            what=(
                "s 240(1A) reads 'for the period of 5 years after the time when the goods were "
                "exported from Australia'; confirm the 2022 text read is still current."
            ),
        ),
    ),
    RetentionRule(
        code="TAX_RECORDS",
        name="Records of income and expenditure, with their invoices and receipts",
        years=5,
        start=StartEvent.TRANSACTION_END,
        legal_basis="Income Tax Assessment Act 1936 s 262A: 5 years",
        document_types=("CI", "PAYMENT_ADVICE"),
        provenance=to_verify(
            ATO_RECORD_KEEPING,
            what=(
                "The ATO page answered 403 on 2026-12-11 and s 262A itself was not read; the 5 "
                "years come from the research, counted from the completion of the transactions "
                "(s 262A), modelled as the transaction end. Confirm the period, "
                "the start, and the GST (A New Tax System (Goods and Services Tax) Act 1999 "
                "s 382-5) record period."
            ),
        ),
    ),
)

RESIDENCY: Final = Residency(
    # Notes only: the owner decides cells; `au-1` is the cell this country would use.
    suggested_cells=("au-1",),
    rules=(
        ResidencyRule(
            code="APP_8",
            summary=(
                "No data localisation: personal information may be kept or disclosed overseas. "
                "Before disclosing it to an overseas recipient, take reasonable steps so the "
                "recipient does not breach the Australian Privacy Principles; the entity stays "
                "accountable for the recipient's breaches unless an APP 8.2 exception applies "
                "(for example informed consent)."
            ),
            legal_basis="Privacy Act 1988 APP 8 and s 16C",
            tenant_duty=(
                "Take reasonable steps (usually a contract) before disclosing personal "
                "information to an overseas recipient, or obtain informed consent."
            ),
            provenance=to_verify(
                OAIC_APP8,
                SKELETON_RESEARCH,
                what=(
                    "The OAIC page answered 403 on 2026-12-11; the rule is the research's "
                    "reading of APP 8 guidelines v1.3 (Oct 2025). Confirm APP 8 and s 16C "
                    "still read this way after the Privacy and Other Legislation Amendment Act "
                    "2024 and that the small-business exemption (AUD 3m turnover) is out of "
                    "scope for the tenant."
                ),
            ),
        ),
    ),
)

CALENDAR: Final = (
    PackCalendar(
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="AU",
        notes=(
            "National holidays 2026 and 2027: New Year's Day, Australia Day (26 January), Good "
            "Friday, Easter Monday, Anzac Day (25 April), Christmas Day, Boxing Day.",
            "State and territory holidays (Easter Saturday, King's Birthday, Labour Day, show "
            "days) are not modelled: they differ by state and none is sourced per state yet.",
        ),
        provenance=to_verify(
            PUBLIC_HOLIDAYS,
            what=(
                "The Fair Work pages could not be read on 2026-12-11 (403 or timeout), so the dates (2026: 1 Jan, 26 "
                "Jan, 3 Apr, 6 Apr, 25 Apr, 25 and 26 Dec; 2027: 1 Jan, 26 Jan, 26 Mar, 29 Mar, "
                "25 Apr, 25 and 26 Dec) are the holidays package's national set, not read from "
                "an official list. Confirm them. Substitute days when a holiday falls on a "
                "weekend (Boxing Day 2026 is a Saturday, Christmas Day 2027 a Saturday) are not "
                "modelled and may be missing."
            ),
        ),
    ),
)
