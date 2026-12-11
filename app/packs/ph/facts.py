"""Philippines: pack framework v2 facts (ADR 0230) for identity and records (#243). Sources
searched 2026-12-11; every fact is to verify until an expert reviews it (TICKET_STANDARD §10).

TODO(verify): PH invoice numbering (BIR serially numbered, registered invoices) shape and legal basis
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

# Supreme Court e-library copy of RR 5-2014 (read 2026-12-11); the BIR's own PDF was not found.
RR_5_2014: Final = "https://elibrary.judiciary.gov.ph/thebookshelf/showdocsfriendly/10/78650"
RR_17_2013: Final = "https://elibrary.judiciary.gov.ph/thebookshelf/showdocs/10/67442"
BIR_RMC_5_2021: Final = "https://bir-cdn.bir.gov.ph/local/pdf/RMC%20No.%205-2021%20Annex%20B.pdf"
DPA: Final = "https://privacy.gov.ph/data-privacy-act/"
PROCLAMATION_2026: Final = (
    "https://www.officialgazette.gov.ph/2025/09/03/proclamation-no-1006-s-2025/"
)
PROCLAMATIONS: Final = "https://www.officialgazette.gov.ph/section/proclamations/"
SKELETON_RESEARCH: Final = (
    "https://github.com/Eximflow/eximflow-backend/blob/dev/docs/product/research/global/"
    "asean.md#philippines-ph"
)

RETENTION: Final = (
    RetentionRule(
        code="BOOKS_AND_RECORDS",
        name="Books of accounts, subsidiary books and other accounting records",
        years=10,
        start=StartEvent.FILING_DEADLINE,
        legal_basis="NIRC s. 235; RR 17-2013 as amended by RR 5-2014: 10 years",
        document_types=("CI", "PAYMENT_ADVICE"),
        notes=(
            "The 10 years run from the day after the deadline for filing the return, or from the "
            "actual filing date when the return is filed late. Hard copies are kept for the first "
            "5 years; after that an electronic copy in a compliant storage system is enough.",
        ),
        provenance=to_verify(
            RR_5_2014,
            RR_17_2013,
            what=(
                "RR 5-2014 (adopted 30 July 2014) reads 'for a period of ten (10) years reckoned "
                "from the day following the deadline in filing a return' or, 'if filed after the "
                "deadline, from the date of the filing of the return'; hard copies 'within the "
                "first five (5) years', thereafter 'only an electronic copy'. The research's "
                "'5 years' is the hard-copy part, not the whole period. Confirm that no later "
                "issuance changed it, and that the start is modelled right (filing deadline of "
                "the return the record supports)."
            ),
        ),
    ),
)

RESIDENCY: Final = Residency(
    # Notes only: the owner decides cells; `ap-1` is the cell this country would use.
    suggested_cells=("ap-1",),
    rules=(
        ResidencyRule(
            code="DPA_2012",
            summary=(
                "No data localisation and no transfer approval: personal data may be kept or sent "
                "abroad. The Act reaches processing abroad of data of Philippine citizens and "
                "residents (s. 6), and the controller stays accountable for data transferred to "
                "a third party, using contractual or other reasonable means to give a comparable "
                "level of protection (s. 21)."
            ),
            legal_basis="Data Privacy Act of 2012 (RA 10173) ss. 6 and 21",
            tenant_duty=(
                "Keep a contract with the processor (EximFlow) that gives comparable protection; "
                "the tenant stays accountable as the controller."
            ),
            provenance=to_verify(
                DPA,
                SKELETON_RESEARCH,
                what=(
                    "privacy.gov.ph answered 403 on 2026-12-11; the rule is the research's "
                    "reading (asean.md row 9) of ss. 6 and 21. Confirm the text, the NPC's "
                    "implementing rules on outsourcing and transfers, and that no localisation "
                    "or approval rule exists."
                ),
            ),
        ),
    ),
)

NUMBERING: Final = (
    NumberingRule(
        document="CI",
        rule=(
            "Invoices are serially numbered and registered with the BIR (authority to print, or "
            "the Electronic Invoicing System). No other statutory shape or length is known, so "
            "any trimmed reference from the tenant's series is accepted."
        ),
        pattern=re.compile(r"\S(?:.*\S)?"),
        example="0000123",
        provenance=to_verify(
            BIR_RMC_5_2021,
            SKELETON_RESEARCH,
            what=(
                "The BIR pages could not be read in full on 2026-12-11. Confirm the serial-number "
                "requirement, its legal basis (NIRC s. 237 and the EOPT Act changes), whether an "
                "invoice must carry the registered series range, and whether the EIS sets a "
                "format."
            ),
        ),
    ),
)

CALENDAR: Final = (
    PackCalendar(
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="PH",
        notes=(
            "2026 (Proclamation 1006): regular holidays 1 Jan, 2 Apr, 3 Apr, 9 Apr, 1 May, 12 "
            "Jun, 31 Aug, 30 Nov, 25 Dec, 30 Dec; special non-working days 21 Aug, 1 Nov, 8 Dec, "
            "31 Dec and, additionally, 17 Feb, 4 Apr, 2 Nov, 24 Dec. 25 Feb is a special working "
            "day.",
            "2027 (Proclamation 1427, signed 8 September 2026): regular holidays 1 Jan, 25 Mar, "
            "26 Mar, 9 Apr, 1 May, 12 Jun, last Monday of August (30 Aug), 30 Nov, 25 Dec, 30 "
            "Dec; special non-working days 21 Aug, 1 Nov, 8 Dec, 31 Dec.",
            "Eid'l Fitr and Eid'l Adha are set by separate proclamations; the holidays package "
            "estimates them. Local special days (cities, provinces) are not modelled.",
        ),
        provenance=to_verify(
            PROCLAMATION_2026,
            PROCLAMATIONS,
            what=(
                "officialgazette.gov.ph answered 403 on 2026-12-11. The dates are from a "
                "reproduction of Proclamation 1006 (2026) and 1427 (2027) on a legal database "
                "(not an official page) and match the holidays package. The 2027 reproduction "
                "lists Chinese New Year (6 Feb), Black Saturday (27 Mar), All Souls' Day (2 Nov) "
                "and Christmas Eve (24 Dec) under 'Special (Working)' while the package, and the "
                "2026 proclamation, treat such days as special non-working: confirm their 2027 "
                "type. Confirm every date against the Gazette text. The package carries all of "
                "them as public holidays, so special working days (25 Feb) are not in it."
            ),
        ),
    ),
)
