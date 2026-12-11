"""Taiwan: pack framework v2 facts (ADR 0230) for identity and records (#144). Sources read
2026-12-11; every fact is to verify until an expert reviews it (TICKET_STANDARD §10).

TODO(verify): no customs record-keeping period for import and export declarations found
TODO(verify): no uniform-invoice retention period found beyond the general voucher rule
"""

from __future__ import annotations

import re
from typing import Final

from app.packs.facts import (
    HolidaySource,
    NumberingRule,
    PackCalendar,
    Residency,
    ResidencyRule,
    RetentionRule,
    StartEvent,
    Weekday,
    to_verify,
)
from app.packs.tw.identity import UNIFORM_INVOICE_SHAPE

BOOKS_RULES: Final = "https://law-out.mof.gov.tw/LawContent.aspx?id=FL005942"
PDPA: Final = "https://law.moj.gov.tw/eng/LawClass/LawAll.aspx?PCode=I0050021"
CALENDAR_2026: Final = "https://www.dgpa.gov.tw/information?uid=30&pid=12573"
CALENDAR_2027: Final = "https://www.dgpa.gov.tw/information?uid=30&pid=12982"

_RULES = "稅捐稽徵機關管理營利事業會計帳簿憑證辦法"
_START_NOTE = (
    "The rules count from the end of the closing procedures of the fiscal year, which the "
    "model has no event for; the due date of the annual return, which falls after them, is used."
)

RETENTION: Final = (
    RetentionRule(
        code="ACCOUNTING_BOOKS",
        name="Books of account",
        years=10,
        start=StartEvent.ANNUAL_RETURN_DUE,
        legal_basis=f"{_RULES} art. 26: at least 10 years after the fiscal-year closing procedures",
        notes=(
            _START_NOTE,
            "Records of unsettled accounting matters are kept until settled.",
            "With the tax authority's approval books may be stored electronically after the "
            "year's income tax return is approved.",
        ),
        provenance=to_verify(
            BOOKS_RULES,
            what=(
                "Art. 26 read on the MOF law database 2026-12-11: 'at least 10 years' after the "
                "closing procedures. Confirm the start (closing completion, counted here from the "
                "annual return due date) and the Business Entity Accounting Act's own period."
            ),
        ),
    ),
    RetentionRule(
        code="ACCOUNTING_VOUCHERS",
        name="Accounting vouchers, uniform invoices and their supporting documents",
        years=5,
        start=StartEvent.ANNUAL_RETURN_DUE,
        legal_basis=f"{_RULES} art. 27: at least 5 years after the fiscal-year closing procedures",
        document_types=("CI", "PL", "CUSTOMS_DEC", "PAYMENT_ADVICE", "LC"),
        notes=(
            _START_NOTE,
            "Vouchers that must be kept permanently, and those of unsettled matters, are "
            "outside the 5 years.",
        ),
        provenance=to_verify(
            BOOKS_RULES,
            what=(
                "Art. 27 read 2026-12-11: 'at least 5 years' after the closing procedures; "
                "no article on uniform invoices alone was found, so the voucher rule is applied. "
                "Confirm the start, the permanent-keep list and the Business Tax Act duties."
            ),
        ),
    ),
)

NUMBERING: Final = (
    NumberingRule(
        document="CI",
        rule=(
            "No format is enforced on a commercial invoice. A uniform invoice (統一發票) carries "
            "a 2-letter track and an 8-digit number, from tracks the tax authority prescribes "
            "by month and invoice type; check one with validate_uniform_invoice_number."
        ),
        # Not guessed: the uniform invoice shape was read only in a 2013 upload guideline.
        pattern=re.compile(r"\S(?:.*\S)?"),
        example="INV-2026-0001",
        provenance=to_verify(
            UNIFORM_INVOICE_SHAPE,
            what=(
                "Guideline art. 22(4) (2013 text) says 'invoice track is two letters, invoice "
                "number eight digits'; who allocates tracks was not stated. Confirm on the "
                "current Uniform Invoice Use Regulations and whether an exporter's commercial "
                "invoice needs any number format."
            ),
        ),
    ),
)

RESIDENCY: Final = Residency(
    suggested_cells=("ap-1",),
    rules=(
        ResidencyRule(
            code="PDPA_TRANSFERS",
            summary=(
                "No data localisation was found. The competent authority may restrict a "
                "non-government body's cross-border transfer of personal data on stated grounds "
                "(national interests, a treaty, weak protection in the receiving country, or "
                "evasion through a third place)."
            ),
            legal_basis="Personal Data Protection Act art. 21",
            provenance=to_verify(
                PDPA,
                what=(
                    "The law database page was unreachable on 2026-12-11; art. 21 was seen "
                    "only in a web search result snippet. Read the current Chinese text, check "
                    "which amended provisions are in force, and any sector restriction that "
                    "binds trading houses."
                ),
            ),
        ),
    ),
)

CALENDAR: Final = (
    PackCalendar(
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="TW",
        notes=(
            "Government office calendars 2026 (ROC 115) and 2027 (ROC 116) from the DGPA: the "
            "weekday holidays equal the holidays package's Taiwan list, so the package lacks no "
            "date for 2026 or 2027.",
            "Neither calendar has a make-up working Saturday, so no date needs adding.",
            "Pack-supplied dates (make-up workdays, typhoon closures) come later (#970, #978).",
        ),
        provenance=to_verify(
            CALENDAR_2026,
            CALENDAR_2027,
            what=(
                "Read the DGPA xlsx calendars 2026-12-11 (shaded days are holidays; no Saturday "
                "is a working day). Confirm for customs and banks, whose days may differ."
            ),
        ),
    ),
)
