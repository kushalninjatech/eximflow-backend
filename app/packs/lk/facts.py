"""Sri Lanka pack: pack framework v2 facts (ADR 0230) for identity and records (#307). Sources
read 2026-12-11; every fact is to verify until an expert reviews it (TICKET_STANDARD §10).

TODO(verify): no Customs Ordinance record-keeping period for import and export declarations found
TODO(verify): the `holidays` package has no Sri Lanka dates for 2027; POYA_DAYS holds them
"""

from __future__ import annotations

from datetime import date
from typing import Final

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

IRA_ACT: Final = (
    "https://www.ird.gov.lk/en/publications/Acts_Income%20Tax_2017/IRA_Cons_Act_-_2025_Changes.pdf"
)
VAT_ACT: Final = (
    "https://www.ird.gov.lk/en/publications/Value%20Added%20Tax_Acts/"
    "VAT_Act_No_14[E]_2002_(Consolidation_2014).pdf"
)
# TODO(verify): swap for the documents.gov.lk copy of 2438/22 (its link carries a timestamp, not found)
HOLIDAYS_GAZETTE_2026: Final = (
    "https://srilankamirror.com/media/wordpress/uploads/2025/05/5bbb0b29bc2aca2d7a08-2438-22_E.pdf"
)
HOLIDAYS_GAZETTE_2027: Final = (
    "https://documents.gov.lk/api/content-file-proxy?file=%2Fextra-gazette-content%2F"
    "2493-05_E_1784568247.pdf"
)
PDPA_ACT: Final = "https://www.dpa.gov.lk/acts/Data%20Protection%20Act%20SL%20-%20English%20(2).pdf"
PDPA_AMENDMENT_2025: Final = "https://www.dpa.gov.lk/acts/22-2025_E_251104_201549%20(1).pdf"

# Full Moon Poya days declared Public and Bank Holidays: Gazette Extraordinary 2438/22 (27 May
# 2025, year 2026) and 2493/05 (16 June 2026, year 2027), Holidays Act No. 29 of 1971 s.4.
# 2026 has an Adhi Poson Poya (30 May) as well as Poson (29 June).
POYA_DAYS: Final = {
    2026: (
        date(2026, 1, 3), date(2026, 2, 1), date(2026, 3, 2), date(2026, 4, 1),
        date(2026, 5, 1), date(2026, 5, 30), date(2026, 6, 29), date(2026, 7, 29),
        date(2026, 8, 27), date(2026, 9, 26), date(2026, 10, 25), date(2026, 11, 24),
        date(2026, 12, 23),
    ),
    2027: (
        date(2027, 1, 22), date(2027, 2, 20), date(2027, 3, 22), date(2027, 4, 20),
        date(2027, 5, 19), date(2027, 6, 18), date(2027, 7, 18), date(2027, 8, 16),
        date(2027, 9, 15), date(2027, 10, 15), date(2027, 11, 13), date(2027, 12, 13),
    ),
}  # fmt: skip

# Every Public and Bank Holiday in the two gazettes (Poya days included).
PUBLIC_HOLIDAYS: Final = {
    2026: (
        date(2026, 1, 3), date(2026, 1, 15), date(2026, 2, 1), date(2026, 2, 4),
        date(2026, 2, 15), date(2026, 3, 2), date(2026, 3, 21), date(2026, 4, 1),
        date(2026, 4, 3), date(2026, 4, 13), date(2026, 4, 14), date(2026, 5, 1),
        date(2026, 5, 2), date(2026, 5, 28), date(2026, 5, 30), date(2026, 6, 29),
        date(2026, 7, 29), date(2026, 8, 26), date(2026, 8, 27), date(2026, 9, 26),
        date(2026, 10, 25), date(2026, 11, 8), date(2026, 11, 24), date(2026, 12, 23),
        date(2026, 12, 25),
    ),
    2027: (
        date(2027, 1, 15), date(2027, 1, 22), date(2027, 2, 4), date(2027, 2, 20),
        date(2027, 3, 6), date(2027, 3, 10), date(2027, 3, 22), date(2027, 3, 26),
        date(2027, 4, 13), date(2027, 4, 14), date(2027, 4, 20), date(2027, 5, 1),
        date(2027, 5, 17), date(2027, 5, 19), date(2027, 5, 20), date(2027, 6, 18),
        date(2027, 7, 18), date(2027, 8, 15), date(2027, 8, 16), date(2027, 9, 15),
        date(2027, 10, 15), date(2027, 10, 28), date(2027, 11, 13), date(2027, 12, 13),
        date(2027, 12, 25),
    ),
}  # fmt: skip

RETENTION: Final = (
    RetentionRule(
        code="BUSINESS_RECORDS",
        name="Records of transactions, with their source documents, invoices and receipts",
        years=5,
        start=StartEvent.ISSUE,
        legal_basis=(
            "Inland Revenue Act No. 24 of 2017 s.120(5)-(6): records and source documents kept "
            "5 years from the date of the transaction, or longer until the assessment time limit "
            "and any related proceedings end"
        ),
        document_types=("CI", "PL", "CUSTOMS_DEC", "PAYMENT_ADVICE", "LC"),
        notes=(
            "Records are kept in Sri Lanka at the place of business unless the Commissioner-"
            "General approves another place (s.120(1), (4)).",
            "The VAT tax invoice duplicate has its own rule, VAT_TAX_INVOICE (s.20(4)).",
        ),
        provenance=to_verify(
            IRA_ACT,
            VAT_ACT,
            what=(
                "Read in the consolidated Act up to 2025: s.120(6) says 5 years from the date of "
                "the transaction, or longer (a); confirm the longer limit, which has no fixed "
                "length here. Confirm whether the VAT Act s.20(4) rule, counted from the end of "
                "the taxable period, needs its own rule; no Customs Ordinance period was found."
            ),
        ),
    ),
    RetentionRule(
        code="VAT_TAX_INVOICE",
        name="Duplicate of the tax invoice",
        years=5,
        start=StartEvent.END_OF_TAX_YEAR,
        legal_basis=(
            "Value Added Tax Act No. 14 of 2002 s.20(4): the supplier keeps the duplicate tax "
            "invoice 5 years after the expiry of the taxable period in which it was issued"
        ),
        document_types=("CI",),
        notes=(
            "The statute counts from the end of the taxable period (a month or quarter); the "
            "closest start event is the end of the tax year, which is later, so it errs on "
            "the side of keeping.",
        ),
        provenance=to_verify(
            VAT_ACT,
            what=(
                "Read in the 2014 consolidation of the VAT Act; confirm s.20(4) is unchanged by "
                "later amendments and whether the end of the tax year (31 March) is an "
                "acceptable stand-in for the end of the taxable period."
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
                "No data localisation for private controllers. Since the Personal Data "
                "Protection (Amendment) Act No. 22 of 2025, a controller or processor may send "
                "personal data abroad if it complies with Parts I and II and sections 20 to 25 "
                "and adopts the instruments the Data Protection Authority specifies, or on "
                "explicit consent, contract necessity and the other listed grounds. The earlier "
                "rule that public authorities process data only in Sri Lanka was replaced."
            ),
            legal_basis="Personal Data Protection Act No. 9 of 2022 s.26, as replaced by Act No. 22 of 2025 s.10",
            tenant_duty=(
                "Adopt the Authority's specified transfer instruments (or rely on consent or "
                "another listed ground) before personal data leaves Sri Lanka."
            ),
            provenance=to_verify(
                PDPA_ACT,
                PDPA_AMENDMENT_2025,
                what=(
                    "Which Parts of the Act are in operation and from when (phased dates), what "
                    "directives the Authority has issued under s.33(c), and whether any adequacy "
                    "or localisation rule applies. Which cell suits Sri Lankan tenants is the "
                    "owner's choice; ap-1 is a placeholder."
                ),
            ),
        ),
    ),
)

CALENDAR: Final = (
    PackCalendar(
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="LK",
        notes=(
            "Every Full Moon Poya day is a Public and Bank Holiday under the Holidays Act; the "
            "2026 and 2027 gazettes list 13 and 12 (2026 has an Adhi Poson Poya on 30 May).",
            "The holidays package (0.109) matches the 2026 gazette; it has no Sri Lanka dates "
            "for 2027, so 2027 business days ignore holidays until the package catches up. The "
            "2027 dates are in `app.packs.lk.facts.PUBLIC_HOLIDAYS`.",
            "Vesak Poya and May Day both fall on 1 May 2026; the day after is 2 May.",
        ),
        provenance=to_verify(
            HOLIDAYS_GAZETTE_2026,
            HOLIDAYS_GAZETTE_2027,
            what=(
                "Dates were read from Gazette Extraordinary 2438/22 (2026) and 2493/05 (2027). "
                "Confirm no later gazette moves a holiday, and with a customs broker that Saturday "
                "is not a working day for Customs deadlines."
            ),
        ),
    ),
)
