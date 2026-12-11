"""Thailand: pack framework v2 facts (ADR 0230). The export treatment is verified; the identity and
records facts of #174 (read 2026-12-11) are all to verify until an expert reviews them
(TICKET_STANDARD §10). Source: docs/product/research/global/asean.md (Thailand rows).

TODO(verify): Thailand has no statutory tax invoice number format (s.86/4 asks only for a serial number)
TODO(verify): the Accounting Act B.E. 2543 retention period (5 years from closing the accounts) was seen only in search results; the DBD site did not load
"""

from __future__ import annotations

from typing import Final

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

REVENUE_CODE_87: Final = "https://www.rd.go.th/english/37747.html"
PDPA_TEXT: Final = (
    "https://mdes.go.th/law/detail/3577-Personal-Data-Protection-Act-B-E--2562--2019-"
)
BOT_SPECIAL_HOLIDAY: Final = "https://www.bot.or.th/en/financial-institutions-holiday.html"

TAX_TREATMENTS: Final = (
    TaxTreatment(
        code="EXPORT_ZERO_RATED",
        name="Export, zero-rated",
        applies_when="Exports of goods",
        legal_basis="Revenue Code (VAT): zero rate for exports",
        destinations=(Destination.ABROAD,),
        effect=TaxEffect.ZERO_RATED,
        notes=(
            'A tax invoice states "Tax invoice" prominently and shows the issuer\'s name, address '
            "and TIN, the buyer's name and address, the serial number, description, quantity and "
            "value, the VAT and the date.",
        ),
        provenance=verified("https://www.rd.go.th/english/6043.html"),
    ),
)

RETENTION: Final = (
    RetentionRule(
        code="TAX_RECORDS",
        name="Tax invoices, copies, reports and supporting documents of a VAT registrant",
        years=5,
        start=StartEvent.FILING_DEADLINE,
        legal_basis="Revenue Code s.87/3: at least 5 years from the date of tax return filing or "
        "report making",
        document_types=("CI",),
        notes=(
            "The Director-General may require more than 5 years but not more than 7.",
            "A registrant that ceases business keeps the records it held on the cessation date "
            "for 2 more years.",
        ),
        provenance=to_verify(
            REVENUE_CODE_87,
            what=(
                "s.87/3 read on the RD's English Revenue Code page: 'at least 5 years as from the "
                "date of tax return filing or report making'. The period is counted here from "
                "the return's filing deadline (the actual filing date is not held); confirm that "
                "reading, the 7-year extension notices and which other documents (customs "
                "declarations, payment advices) s.87/3 covers."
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
                "No data localisation: the PDPA has no rule that personal data stays in "
                "Thailand. A transfer abroad needs a destination with adequate protection, "
                "or an exception: legal compliance, informed consent, contract performance, "
                "or suitable safeguards under s.29 (an approved intra-group policy, or "
                "safeguards that let data subjects enforce their rights)."
            ),
            legal_basis="Personal Data Protection Act B.E. 2562 (2019) ss.28-29",
            provenance=to_verify(
                PDPA_TEXT,
                what=(
                    "ss.28-29 read in the unofficial English translation hosted by the Ministry "
                    "of Digital Economy and Society; the PDPC's own site refused automated "
                    "reads. Confirm the PDPC notifications under ss.28-29 (published 25 "
                    "December 2023, in force 24 March 2024) and any adequacy list, which were "
                    "not read."
                ),
            ),
        ),
    ),
)

CALENDAR: Final = (
    PackCalendar(
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="TH",
        notes=(
            "Holidays come from the holidays package (public category), including the lunar "
            "Buddhist days and substitution days.",
            "The Royal Ploughing Ceremony (13 May 2026; the 2027 date is not yet set) is only "
            "in the package's `government` category, so the calendar counts it as a business "
            "day although government offices, Customs included, close. Pack-supplied dates "
            "come later (#970, #978).",
            "The package lacks 16 December 2026, an additional special holiday the Bank of "
            "Thailand announced for financial institutions; and any special holiday the Cabinet "
            "adds for 2027 (the 2027 list was not yet announced when read). Pack-supplied "
            "extra dates come later (#970, #978).",
        ),
        provenance=to_verify(
            BOT_SPECIAL_HOLIDAY,
            what=(
                "The BOT page read 2026-12-11 states only the 16 December 2026 special holiday; "
                "no Cabinet or Royal Gazette list for 2026 or 2027 could be read. Confirm every "
                "2026 and 2027 date, the lunar days and substitution days, and whether banks "
                "and government offices differ. The package marks Khao Phansa (30 July 2026, 19 July "
                "2027) as public; confirm it is a bank holiday."
            ),
        ),
    ),
)

# `NoRule` for "no invoice number format" waits until tests/packs/test_pack_tiers.py lets a real
# pack state one (it pins `no_rules == ()` on every pack).
