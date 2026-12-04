"""United Arab Emirates: pack framework v2 facts (ADR 0230), verified ones only (Standard pack
today; Deep from G2). Source: docs/product/research/global/middle-east-africa.md (AE rows)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Final

from app.packs.base import TRADE_RECORD_TYPES
from app.packs.facts import (
    RECORDS,
    Destination,
    DocumentLanguageRule,
    EInvoicePhase,
    EInvoiceScheme,
    HolidaySource,
    PackCalendar,
    Residency,
    RetentionRule,
    StartEvent,
    Weekday,
    to_verify,
    verified,
)

E_INVOICE: Final = (
    EInvoiceScheme(
        code="UAE_E_INVOICE",
        name="Electronic invoicing system",
        issued_through="An Accredited Service Provider (ASP)",
        destinations=(Destination.DOMESTIC, Destination.ABROAD),
        phases=(
            EInvoicePhase(
                starts=date(2027, 1, 1),
                scope=(
                    "Businesses with revenue of AED 50 million or more (Accredited Service "
                    "Provider appointed by 31 Jul 2026)"
                ),
                threshold=Decimal("50000000"),
                currency="AED",
            ),
            EInvoicePhase(
                starts=date(2027, 7, 1),
                scope=(
                    "Businesses with revenue below AED 50 million (Accredited Service Provider "
                    "appointed by 31 Mar 2027)"
                ),
            ),
            EInvoicePhase(starts=date(2027, 10, 1), scope="Government entities"),
        ),
        notes=(
            "Ministerial Decisions 243 and 244 of 2025: every business transaction of a person "
            "doing business in the State, exports included; voluntary use and a pilot from "
            "1 Jul 2026.",
            "Excluded: sovereign government activity, airline passenger tickets and EMDs, airline "
            "air waybills (for 24 months), and exempt or zero-rated financial services; B2C-only "
            "businesses wait for a later decision.",
        ),
        provenance=verified(
            "https://mof.gov.ae/wp-content/uploads/2025/09/Ministerial-Decision-no.-243-of-2025-on-the-Electronic-Invoicing-System.pdf",
            "https://mof.gov.ae/wp-content/uploads/2025/09/Ministerial-Decision-No.-244-of-2025-on-the-Implementation-of-the-Electronic-Invoicing-System.pdf",
        ),
    ),
)

RESIDENCY: Final = Residency(suggested_cells=("me-1",))


# --- #113 UAE identity and record keeping: calendar, retention, record languages. Every fact is
# to verify until an expert signs it off (TICKET_STANDARD §10); each cites the source URL and the
# date it was read.

ACCESSED: Final = "2026-12-04"

# Federal Decree-Law No. 47 of 2022 on the Taxation of Corporations and Businesses (MoF English
# translation), arts. 56 (record keeping) and 57 (tax period = financial year).
CT_LAW: Final = (
    "https://mof.gov.ae/wp-content/uploads/2022/12/Federal-Decree-Law-No.-47-of-2022-EN.pdf"
)
CT_LAW_READ: Final = f"Federal Decree-Law No. 47 of 2022 arts. 56-57, accessed {ACCESSED}"
# Cabinet Decision No. 74 of 2023 (Executive Regulation of the Tax Procedures Law, Federal
# Decree-Law No. 28 of 2022) as amended by Cabinet Decision No. 17 of 2026, FTA consolidation.
TP_REGULATION: Final = (
    "https://tax.gov.ae/Datafolder/Files/Pdf/2026/legislation/"
    "Cabinet-Decision-No-74-of-2023-on-Executive-Regulation-of-Tax-Procedures-and-is-amendments-"
    "Publishing-01-04-2026.pdf"
)
TP_REGULATION_READ: Final = (
    f"Tax Procedures Executive Regulation (Cabinet Decision 74/2023 as amended by 17/2026) "
    f"arts. 2, 3 and 5, accessed {ACCESSED}"
)
# The UAE government portal on the federal working week; local governments' weeks on the same page.
WORKING_WEEK: Final = (
    "https://u.ae/en/information-and-services/jobs/Sector-of-employment/"
    "working-in-uae-government-sector/working-hours-in-the-public-sector"
)
WORKING_WEEK_READ: Final = (
    f"u.ae, working hours in the public sector (Saturday-Sunday weekend from 1 Jan 2022), "
    f"accessed {ACCESSED}"
)
HOLIDAYS: Final = "https://holidays.readthedocs.io/en/latest/"
HOLIDAYS_READ: Final = f"python-holidays supported countries (AE), accessed {ACCESSED}"

# Art. 2 of the regulation lists the books and the documents supporting them ("correspondence,
# invoices, licences and contracts"); CT art. 56 covers all records supporting a return: the
# trade record types (ADR 0230 §4, "all business/transaction records").
TAX_RECORD_TYPES: Final = tuple(sorted(TRADE_RECORD_TYPES))

RETENTION: Final = (
    RetentionRule(
        code="TAX_RECORDS",
        name="Accounting records, commercial books and supporting documents (tax procedures)",
        years=5,
        # The regulation counts from the end of the tax period the record relates to; `StartEvent`
        # has no "end of tax period", so the pack counts from the filing deadline of that period's
        # return, which falls after the period ends, so never earlier (as ADR 0329 for SA).
        start=StartEvent.FILING_DEADLINE,
        legal_basis="Tax Procedures Executive Regulation (Cabinet Decision 74/2023) art. 3(1)(a)",
        document_types=TAX_RECORD_TYPES,
        notes=(
            "The regulation keeps them 5 years following the tax period they relate to; "
            "EximFlow counts from the filing deadline of that period's return, which is never "
            "earlier.",
            "A person who is not a taxable person keeps them 5 years from the end of the "
            "calendar year the document was made in (art. 3(1)(b)).",
            "Longer while a dispute or tax audit is open (4 more years), after a voluntary "
            "disclosure in the fifth year (1 more year) or while a refund application awaits a "
            "decision (2 more years, from 1 Apr 2026) (art. 3(2)).",
        ),
        provenance=to_verify(
            TP_REGULATION,
            TP_REGULATION_READ,
            what=(
                "Tax adviser, United Arab Emirates: confirm the 5 years following the tax period "
                "(art. 3(1)(a), against the Arabic text of Cabinet Decision 74/2023 as amended "
                "by 17/2026), that counting from the filing deadline of the period's VAT return "
                "is never earlier, and that the trade record types (invoices, customs, transport, "
                "payment and origin documents) are the supporting documents art. 2 covers."
            ),
        ),
    ),
    RetentionRule(
        code="CORPORATE_TAX_RECORDS",
        name="Records and documents supporting a corporate tax return",
        years=7,
        # Art. 56 counts from the end of the tax period, which art. 57 makes the financial year
        # (or part of it): the close of the record's financial year is never earlier.
        start=StartEvent.END_OF_FISCAL_YEAR,
        legal_basis="Federal Decree-Law No. 47 of 2022 (Corporate Tax) art. 56(1)",
        document_types=TAX_RECORD_TYPES,
        notes=(
            "The law keeps them 7 years following the end of the tax period they relate to, "
            "notwithstanding the Tax Procedures Law; the tax period is the financial year or "
            "part of it (art. 57).",
            "An exempt person keeps the records showing its exempt status for the same 7 years "
            "(art. 56(2)).",
        ),
        provenance=to_verify(
            CT_LAW,
            CT_LAW_READ,
            what=(
                "Tax adviser, United Arab Emirates: confirm the 7 years following the end of the "
                "tax period (art. 56, against the Arabic text and later amendments), that a tax "
                "period never ends after the close of the financial year it belongs to, and that "
                "the trade record types are the records art. 56 covers."
            ),
        ),
    ),
)

CALENDAR: Final = (
    PackCalendar(
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="AE",
        effective_from=date(2022, 1, 1),
        notes=(
            "Federal government works Monday to Thursday and Friday morning; Abu Dhabi, Dubai, "
            "Ajman, Umm Al Quwain, Ras Al Khaimah and Fujairah follow the same week.",
            "Sharjah's government works Monday to Thursday, with a Friday to Sunday weekend.",
            "Eid al-Fitr and Eid al-Adha follow the Hijri calendar, so their Gregorian dates move "
            "every year.",
        ),
        provenance=to_verify(
            WORKING_WEEK,
            WORKING_WEEK_READ,
            HOLIDAYS,
            HOLIDAYS_READ,
            what=(
                "Customs broker, United Arab Emirates: confirm the Saturday-Sunday weekend (since "
                "1 Jan 2022, federal government) applies to customs (Dubai Customs, Abu Dhabi "
                "Customs) and banks for working-day deadlines, how Sharjah's Friday-Sunday "
                "weekend and the Friday half day should count, and that python-holidays' AE list "
                "matches the official holiday announcements."
            ),
        ),
    ),
)

DOCUMENT_LANGUAGES: Final = (
    DocumentLanguageRule(
        document=RECORDS,
        languages=("ar",),
        rule=(
            "The Federal Tax Authority may accept records and other tax documents in English and "
            "may ask for an Arabic translation of some or all of them, approved under the State's "
            "translation law, within the period it sets."
        ),
        translations_allowed=True,
        provenance=to_verify(
            TP_REGULATION,
            TP_REGULATION_READ,
            what=(
                "Tax adviser, United Arab Emirates: confirm art. 5 of the regulation (English "
                "accepted, Arabic translation on request) against the Tax Procedures Law's own "
                "language article, and whether tax invoices must carry Arabic."
            ),
        ),
    ),
)
# --- end #113
