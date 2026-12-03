"""United Kingdom: pack framework v2 facts (ADR 0230) for the pack's identity: business calendar,
residency, invoice numbering and document languages. Customs, tax treatments and retention follow
in the other GB tickets (epic #8).

Every fact is `to_verify` (TICKET_STANDARD §10): each was read on a primary source, cited with
its access date, but only a qualified expert's sign-off makes it verified. Research starting
point: docs/product/research/global/europe.md §2 (United Kingdom).
"""

from __future__ import annotations

import re
from typing import Final

from app.packs.facts import (
    DocumentLanguageRule,
    HolidaySource,
    NumberingRule,
    PackCalendar,
    Residency,
    ResidencyRule,
    Weekday,
    to_verify,
)

BANK_HOLIDAYS: Final = "https://www.gov.uk/bank-holidays (read 2026-12-03)"
ICO_TRANSFERS: Final = (
    "https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/international-transfers/"
    "international-transfers-a-guide/ (read 2026-12-03)"
)
ICO_ADEQUACY: Final = (
    "https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/international-transfers/"
    "adequacy-regulations/is-the-restricted-transfer-covered-by-adequacy-regulations/ "
    "(read 2026-12-03)"
)
ICO_FROM_EEA: Final = (
    "https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/international-transfers/"
    "receiving-personal-information-from-the-eea/ (read 2026-12-03)"
)
ICO_DUAA: Final = (
    "https://ico.org.uk/about-the-ico/what-we-do/legislation-we-cover/data-use-and-access-act-2025/"
    " (read 2026-12-03)"
)
NOTICE_700: Final = "https://www.gov.uk/guidance/vat-guide-notice-700 (read 2026-12-03)"
NOTICE_700_21: Final = (
    "https://www.gov.uk/guidance/record-keeping-for-vat-notice-70021 (read 2026-12-03)"
)

CALENDAR: Final = (
    PackCalendar(
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="GB",
        holiday_subdivision="GB-ENG",
        notes=(
            "England and Wales bank holidays by default; Scotland and Northern Ireland have their "
            "own (Scotland: 2 January and St Andrew's Day; Northern Ireland: St Patrick's Day and "
            "the Battle of the Boyne).",
            "When a bank holiday falls on a weekend, a substitute weekday, normally the following "
            "Monday, becomes a bank holiday.",
        ),
        provenance=to_verify(
            BANK_HOLIDAYS,
            what=(
                "Customs broker (UK): confirm Saturday and Sunday are the weekend and that England "
                "and Wales bank holidays are the right default for customs and bank deadlines."
            ),
        ),
    ),
)

RESIDENCY: Final = Residency(
    # No UK cell exists (KNOWN_CELLS); the EU cell is suggested on the strength of the adequacy
    # rules below (GLOBAL_PLAN §5.8, ADR 0325).
    suggested_cells=("eu-1",),
    rules=(
        ResidencyRule(
            code="UK_GDPR_TRANSFERS",
            summary=(
                "Personal data sent outside the UK (a restricted transfer) must be covered by UK "
                "adequacy regulations, appropriate safeguards (the IDTA, the International Data "
                "Transfer Addendum or binding corporate rules, with a transfer risk assessment) "
                "or an exception. Every EEA country has full UK adequacy, so data held in the EU "
                "needs no extra safeguards. No rule requires the data to stay in the UK."
            ),
            legal_basis=(
                "UK GDPR Chapter V and the Data Protection Act 2018, as amended by the Data (Use "
                "and Access) Act 2025 (Royal Assent 19 June 2025)"
            ),
            provenance=to_verify(
                ICO_TRANSFERS,
                ICO_ADEQUACY,
                ICO_DUAA,
                what=(
                    "Lawyer (UK data protection): confirm transfers to an EU cell rely on the UK "
                    "adequacy regulations for the EEA without a transfer risk assessment, and how "
                    "the Data (Use and Access) Act 2025 changes the adequacy test for transfers."
                ),
            ),
        ),
        ResidencyRule(
            code="EU_ADEQUACY_FOR_UK",
            summary=(
                "The European Commission renewed its adequacy decisions for the UK on 19 December "
                "2025; they last until 27 December 2031, so personal data can flow from an EU "
                "cell back to the UK without extra safeguards."
            ),
            legal_basis="European Commission adequacy decisions for the UK (GDPR and LED)",
            provenance=to_verify(
                ICO_FROM_EEA,
                what=(
                    "Lawyer (UK data protection): confirm the renewed EU adequacy decisions for "
                    "the UK (adopted 19 December 2025, until 27 December 2031) on the Official "
                    "Journal text."
                ),
            ),
        ),
    ),
)

NUMBERING: Final = (
    NumberingRule(
        document="CI",
        rule=(
            "A VAT invoice carries a sequential number based on one or more series which "
            "uniquely identifies the document (VAT Notice 700/21 §4.1, VAT Notice 700 §16.3.1). "
            "No statutory format or length."
        ),
        # The law sets no shape: any trimmed, non-empty reference from the tenant's series.
        pattern=re.compile(r"\S(?:.*\S)?"),
        example="INV-2026-0001",
        provenance=to_verify(
            NOTICE_700_21,
            NOTICE_700,
            what=(
                "Tax adviser (UK): confirm a full VAT invoice needs only a unique sequential "
                "number in one or more series, with no format or length rule."
            ),
        ),
    ),
)

DOCUMENT_LANGUAGES: Final = (
    DocumentLanguageRule(
        document="CI",
        languages=("en",),
        rule=(
            "An invoice may be written in another language, but the supplier must be able to "
            "give HMRC an English translation of specific invoices within 30 days of a request "
            "(VAT Notice 700 §16.2.4)."
        ),
        translations_allowed=True,
        provenance=to_verify(
            NOTICE_700,
            what=(
                "Tax adviser (UK): confirm invoices may be issued in any language with an "
                "English translation on request within 30 days, and that English is the "
                "language to record for UK invoices."
            ),
        ),
    ),
)
