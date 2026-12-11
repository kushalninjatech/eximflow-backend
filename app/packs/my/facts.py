"""Malaysia: pack framework v2 facts (ADR 0230) for identity and records (#212). Sources read
2026-12-11; every fact is to verify until an expert reviews it (TICKET_STANDARD §10).

TODO(verify): no statutory invoice numbering pattern modelled; ITA s.82(1)(b) asks for "a printed receipt serially numbered" above the turnover thresholds, which has no pattern to state
TODO(verify): no customs (JKDM) record-keeping period found for K1/K2 declarations

`NoRule` facts wait until tests/packs/test_pack_tiers.py lets a real pack state one.
"""

from __future__ import annotations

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

# The Income Tax Act 1967 (Act 53) as published by LHDN, s.82 read in full 2026-12-11.
INCOME_TAX_ACT: Final = (
    "https://www.hasil.gov.my/wp-content/uploads/20240521-akta-cukai-pendapatan-1967-akta-53.pdf"
)
# Personal Data Protection (Amendment) Act 2024 (Act A1727), read in full 2026-12-11.
PDPA_AMENDMENT: Final = "https://www.pdp.gov.my/wp-content/uploads/2024/11/Act-A1727.pdf"
# Ministry of Foreign Affairs, High Commission in Abuja: "List of public holidays 2026".
HOLIDAYS_2026: Final = "https://www.kln.gov.my/web/nga_abuja/holidays"

# Prime Minister's Department list for 2027: did not load on 2026-12-11, not opened.
HOLIDAYS_2027: Final = "https://www.kabinet.gov.my/storage/2026/08/HKA_2027.pdf"

S82: Final = "Income Tax Act 1967 s.82"

RETENTION: Final = (
    RetentionRule(
        code="BUSINESS_RECORDS",
        name="Records of a business's income and expenditure",
        years=7,
        start=StartEvent.END_OF_TAX_YEAR,
        legal_basis=(
            f"{S82}(1)(a): sufficient records kept 'for a period of seven years from the end of "
            "the year to which any income from that business relates'"
        ),
        document_types=("CI", "PL", "CUSTOMS_DEC", "PAYMENT_ADVICE", "LC"),
        notes=(
            "s.82(1A): where no return has been furnished for a year, the seven years run from "
            "the end of the year in which the return is furnished.",
            "s.82(7): electronic records stay readable and convertible into writing; paper "
            "originals are kept if they were digitised afterwards.",
            "The records must be kept in Malaysia (s.82(8)); see the residency rule.",
        ),
        provenance=to_verify(
            INCOME_TAX_ACT,
            what=(
                "Text of s.82(1)(a) and (1A) read in LHDN's PDF of the Act. Confirm that the "
                "'year' is the basis year of the year of assessment (counted here from the end of "
                "the tax year) and that the listed document types are 'records' under s.82(9)."
            ),
        ),
    ),
)

RESIDENCY: Final = Residency(
    suggested_cells=("my-1",),
    rules=(
        ResidencyRule(
            code="ITA_RECORDS_IN_MALAYSIA",
            summary=(
                "Records that relate to a business in Malaysia are kept and retained in Malaysia. "
                "A Malaysian tenant's books and the documents behind them (invoices, declarations, "
                "payment advices) belong in the Malaysian cell, my-1. The Director General may waive s.82(1) "
                "(the 7-year duty) under s.82(4), but that power does not reach s.82(8); the Act "
                "states no route to keep records abroad."
            ),
            legal_basis=f"{S82}(8): 'All records that relate to any business in Malaysia shall be kept and retained in Malaysia.'",
            records_in_country=True,
            provenance=to_verify(
                INCOME_TAX_ACT,
                what=(
                    "s.82(8) read in the Act. Look in LHDN's public rulings on record keeping. Ask LHDN or a tax adviser whether cloud storage "
                    "abroad with a local copy satisfies it, and whether a s.82(4) waiver has ever "
                    "been given for it; if so, model that condition exactly (it changes the cell "
                    "decision)."
                ),
            ),
        ),
        ResidencyRule(
            code="PDPA_TRANSFERS",
            summary=(
                "No data localisation in the PDPA. Since the 2024 amendment (Act A1727) the "
                "Minister's whitelist (s.129(1)) is gone: a data controller may transfer personal "
                "data abroad to a place with a law substantially similar to the PDPA or an adequate "
                "level of protection, or under the s.129(3) exceptions (consent, contract "
                "necessity and so on)."
            ),
            legal_basis=(
                "Personal Data Protection Act 2010 s.129 as amended by Act A1727 (2024) s.12; the "
                "amending Act comes into operation on a date the Minister appoints by gazette "
                "notification, and different provisions may start on different dates (s.1(2))"
            ),
            tenant_duty=(
                "Before moving personal data abroad, check the destination's law or protection "
                "level, or rely on a s.129(3) exception such as the person's consent."
            ),
            provenance=to_verify(
                PDPA_AMENDMENT,
                what=(
                    "Act A1727 s.1(2) and s.12 read in the Act. The commencement notices were not "
                    "read: find the date s.129 as amended took effect, and the Commissioner's "
                    "Guideline 3/2025 on cross-border transfers (not opened)."
                ),
            ),
        ),
    ),
)

CALENDAR: Final = (
    PackCalendar(
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="MY",
        notes=(
            "Federal public holidays; states add their own (sultans' birthdays, state days, "
            "Thaipusam in some states) and a few states keep a different weekend, so a state's "
            "deadline can fall on another day. State holidays are not modelled.",
            "Public holidays 2026 on the Ministry of Foreign Affairs list: 1 Jan, 17 Feb (Chinese "
            "New Year), 20 Mar (Hari Raya Aidilfitri), 1 May, 27 May (Hari Raya Aidiladha), 31 May "
            "(Wesak), 1 Jun (Agong's birthday), 17 Jun (Awal Muharam), 25 Aug (Maulidur Rasul), "
            "31 Aug (National Day), 16 Sep (Malaysia Day), 8 Nov (Deepavali), 25 Dec. Second days "
            "of Chinese New Year and Hari Raya, and substitute days, follow the gazette.",
            "National holidays 2027 as quoted by a trade-association circular: 6-7 Feb (Chinese New Year), 10-11 Mar (Hari Raya Aidilfitri), "
            "1 May, 17 May (Hari Raya Aidiladha), 20 May (Wesak), 6 Jun (Awal Muharam), 7 Jun "
            "(Agong's birthday), 15 Aug (Maulidur Rasul), 31 Aug, 16 Sep, 28 Oct (Deepavali), "
            "25 Dec. A holiday on a weekly rest day moves to the next day.",
            "Gaps: 1 Jan 2026, 8-9 Nov 2026 (Deepavali and its substitute day) and 28 Oct 2027 "
            "(Deepavali) count as business days, because the holidays package holds them only as "
            "state holidays. Packs cannot add dates yet (follow-up #970).",
        ),
        provenance=to_verify(
            HOLIDAYS_2026,
            HOLIDAYS_2027,
            what=(
                "2026 dates from the Ministry of Foreign Affairs public holiday list (a federal "
                "list for embassies, not the gazette). The Prime Minister's Department (Cabinet, "
                "Constitution and Inter-Governmental Relations Division) list for 2027 "
                "(kabinet.gov.my, HKA_2027.pdf) did not load and was not opened; the 2027 dates "
                "come from a trade-association circular quoting it. Confirm both years and the "
                "substitute days against the official gazette."
            ),
        ),
    ),
)
