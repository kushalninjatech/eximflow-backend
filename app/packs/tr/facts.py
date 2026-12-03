"""Türkiye: pack framework v2 facts (ADR 0230, ADR 0328).

Every fact is `to_verify` until a tax adviser or lawyer in Türkiye signs it off, even where it was
read on the primary source (TICKET_STANDARD §10). The statutes were read on mevzuat.gov.tr, the
official legislation portal, on `ACCESSED`; each fact cites the URL and that date.
"""

from __future__ import annotations

from datetime import date
from typing import Final

from app.packs.base import TRADE_RECORD_TYPES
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

ACCESSED: Final = "accessed 2026-12-03"
# Vergi Usul Kanunu (Tax Procedure Law) 213: art. 174 (accounting period), 215 (Turkish books),
# 253 (keeping books and documents).
VUK_213: Final = "https://www.mevzuat.gov.tr/MevzuatMetin/1.4.213.pdf"
# Türk Ticaret Kanunu (Turkish Commercial Code) 6102: art. 65 (books in Turkish), 82 (retention).
TTK_6102: Final = "https://www.mevzuat.gov.tr/MevzuatMetin/1.5.6102.pdf"
# Kisisel Verilerin Korunmasi Kanunu (KVKK) (Personal Data Protection Law) 6698, art. 9 as rewritten by
# Law 7499; in force 1 Jun 2024 (Law 7499 table at the end of the text).
KVKK_6698: Final = "https://www.mevzuat.gov.tr/MevzuatMetin/1.5.6698.pdf"
# Ulusal Bayram ve Genel Tatiller Hakkinda Kanun (public holidays) 2429: art. 2 and 3.
LAW_2429: Final = "https://www.mevzuat.gov.tr/MevzuatMetin/1.5.2429.pdf"
PYTHON_HOLIDAYS: Final = "https://pypi.org/project/holidays/"
TRADE_RECORDS: Final = tuple(sorted(TRADE_RECORD_TYPES))
KVKK_ART_9_IN_FORCE: Final = date(2024, 6, 1)


def sources(*urls: str) -> tuple[str, ...]:
    """The URLs a fact was read on, then the date they were read."""
    return (*urls, ACCESSED)


RETENTION: Final = (
    RetentionRule(
        code="VUK_BOOKS_AND_DOCUMENTS",
        name="Tax books and the documents behind them",
        years=5,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        legal_basis=(
            "Vergi Usul Kanunu 213 art. 253: five years starting from the calendar year after the "
            "year the books and documents relate to"
        ),
        document_types=TRADE_RECORDS,
        notes=(
            "Five years from 1 January of the following year end on 31 December of the fifth "
            "year: a record of 2026 is kept until 31 December 2031.",
            "Art. 254: businesses not required to keep books keep the invoices they must obtain "
            "for the same five years.",
        ),
        provenance=to_verify(
            *sources(VUK_213),
            what=(
                "A tax adviser in Türkiye confirms that VUK art. 253's five years run from "
                "1 January of the year after the record's year (31 December of the record's year "
                "plus five years), and which trade documents it covers."
            ),
        ),
    ),
    RetentionRule(
        code="TTK_COMMERCIAL_RECORDS",
        name="Commercial books, financial statements, commercial letters and vouchers",
        years=10,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        legal_basis=(
            "Türk Ticaret Kanunu 6102 art. 82(1)(a)-(d) and (5): ten years, counted from the end "
            "of the calendar year of the last entry, the statement, the letter or the voucher "
            "(art. 82(6))"
        ),
        document_types=TRADE_RECORDS,
        notes=(
            "Art. 82(1)(d) covers the documents behind the journal entries, so invoices, "
            "transport, customs and payment documents are kept ten years.",
            "Art. 82(3): except opening and interim balance sheets and financial statements, the "
            "records may be kept as images or on data carriers.",
        ),
        provenance=to_verify(
            *sources(TTK_6102),
            what=(
                "A lawyer in Türkiye confirms that TTK art. 82(1)(d) covers the trade documents "
                "listed (invoices, transport, customs and payment documents) and the start in "
                "art. 82(6)."
            ),
        ),
    ),
)

CALENDAR: Final = (
    PackCalendar(
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="TR",
        notes=(
            "Law 2429 art. 3: the weekly holiday is Sunday, starting at 13:00 on Saturday at the "
            "latest.",
            "Ramazan Bayram\u0131 and Kurban Bayram\u0131 follow the lunar calendar, so their dates move "
            "every year; each starts at 13:00 on its eve (Law 2429 art. 2).",
        ),
        provenance=to_verify(
            *sources(LAW_2429, PYTHON_HOLIDAYS),
            what=(
                "Law 2429 makes only Sunday the weekly holiday; confirm that Saturday is a "
                "non-working day for customs, tax and bank deadlines, and that python-holidays' "
                "religious holiday dates match the ones announced each year."
            ),
        ),
    ),
)

RESIDENCY: Final = Residency(
    suggested_cells=("eu-1",),
    rules=(
        ResidencyRule(
            code="KVKK_TRANSFERS_ABROAD",
            summary=(
                "Personal data may leave Türkiye on an adequacy decision of the Personal Data "
                "Protection Board; without one, only with an appropriate safeguard (a standard "
                "contract announced by the Board, binding corporate rules or a written "
                "undertaking the Board approves) or, occasionally, a listed exception such as "
                "explicit consent or the performance of a contract."
            ),
            legal_basis="KVKK (Law 6698) art. 9, as rewritten by Law 7499 (in force 1 June 2024)",
            tenant_duty=(
                "Notify the Personal Data Protection Authority of a signed standard contract "
                "within five business days (art. 9(5))."
            ),
            effective_from=KVKK_ART_9_IN_FORCE,
            provenance=to_verify(
                *sources(KVKK_6698),
                what=(
                    "A lawyer in Türkiye confirms that hosting a Turkish tenant in the EU cell "
                    "is a transfer abroad under art. 9, which safeguard applies (no adequacy "
                    "decision found) and who notifies the standard contract."
                ),
            ),
        ),
    ),
)

DOCUMENT_LANGUAGES: Final = (
    DocumentLanguageRule(
        document=RECORDS,
        languages=("tr",),
        rule=(
            "Books and records are kept in Turkish (TTK art. 65(1), VUK art. 215(1)); entries in "
            "another language may be added alongside the Turkish ones."
        ),
        provenance=to_verify(
            *sources(TTK_6102, VUK_213),
            what=(
                "A tax adviser in Türkiye confirms the books and records rule and whether trade "
                "documents (invoices, packing lists) must also be in Turkish."
            ),
        ),
    ),
)
