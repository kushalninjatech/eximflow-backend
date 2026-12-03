"""Saudi Arabia: pack framework v2 facts (ADR 0230, ADR 0329). Every fact is to verify until an
expert signs it off (TICKET_STANDARD §10); each cites the source URL and the date it was read.
Research starting point: docs/product/research/global/middle-east-africa.md (Saudi Arabia rows 1,
2, 8, 9)."""

from __future__ import annotations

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

ACCESSED: Final = "2026-12-03"

# ZATCA, VAT Implementing Regulations (English translation, 8th edition, 09/11/2021G), art. 66.
VAT_IR: Final = (
    "https://zatca.gov.sa/en/RulesRegulations/Taxes/Documents/"
    "Implmenting%20Regulations%20of%20the%20VAT%20Law_EN.pdf"
)
VAT_IR_READ: Final = f"ZATCA VAT Implementing Regulations art. 66, accessed {ACCESSED}"
# ZATCA, Guideline for Tax Invoicing and Records under VAT Provisions (v3, May 2026), §8.
RECORDS_GUIDE: Final = (
    "https://zatca.gov.sa/en/HelpCenter/guidelines/Documents/"
    "Guideline-for-Tax-Invoicing-and-Records-under-VAT-Provisions.pdf"
)
RECORDS_GUIDE_READ: Final = (
    f"ZATCA Guideline for Tax Invoicing and Records under VAT Provisions v3 §8, accessed {ACCESSED}"
)
# Personal Data Protection Law (Royal Decree M/19 of 9/2/1443H), English text on misa.gov.sa.
PDPL: Final = "https://misa.gov.sa/app/uploads/2025/08/PersonalDataProtectionLaw.pdf"
PDPL_READ: Final = f"Personal Data Protection Law art. 29, accessed {ACCESSED}"
# Secondary: the Transfer Regulation's safeguards and risk assessment (SDAIA's site refused the
# download on the access date).
TRANSFER_NOTE: Final = (
    "https://www.kslaw.com/insights/articles/"
    "international-personal-data-transfers-under-saudi-arabias-data-protection-law"
)
TRANSFER_NOTE_READ: Final = (
    f"King & Spalding note on the PDPL Transfer Regulation, accessed {ACCESSED}"
)
# Weekend: Ministry of Health page citing the royal decree; Arab News on the 2013 Royal Order.
WEEKEND_MOH: Final = (
    "https://www.moh.gov.sa/en/Ministry/MediaCenter/News/Pages/News-2014-03-23-001.aspx"
)
WEEKEND_NEWS: Final = "https://www.arabnews.com/news/455923"
WEEKEND_READ: Final = f"Friday-Saturday weekend (Royal Order of 23 June 2013), accessed {ACCESSED}"
HOLIDAYS: Final = "https://holidays.readthedocs.io/en/latest/"
HOLIDAYS_READ: Final = f"python-holidays supported countries (SA), accessed {ACCESSED}"

# Art. 66(1) covers "invoices, books, records and accounting documents"; the guideline (§8.2)
# lists import, export and shipping documents and bank statements among them: the trade record
# types (ADR 0230 §4, "all business/transaction records").
VAT_RECORD_TYPES: Final = tuple(sorted(TRADE_RECORD_TYPES))

RETENTION: Final = (
    RetentionRule(
        code="VAT_RECORDS",
        name="VAT invoices, books, records and accounting documents",
        years=6,
        # The law counts from the end of the tax period the record relates to; `StartEvent` has
        # no "end of tax period", so the pack counts from the filing deadline of that period's
        # return, which falls after the period ends by definition, so never earlier (ADR 0329).
        start=StartEvent.FILING_DEADLINE,
        legal_basis="VAT Implementing Regulations art. 66(1)",
        document_types=VAT_RECORD_TYPES,
        notes=(
            "The law keeps them at least 6 years from the end of the tax period they relate to; "
            "EximFlow counts from the filing deadline of that period's VAT return, which is "
            "never earlier.",
        ),
        provenance=to_verify(
            VAT_IR,
            VAT_IR_READ,
            RECORDS_GUIDE,
            RECORDS_GUIDE_READ,
            what=(
                "Tax adviser, Saudi Arabia: confirm the 6 years from the end of the tax period "
                "(art. 66(1), against the current Arabic text and the April 2025 amendments), "
                "that counting from the filing deadline of the period's VAT return is never "
                "earlier, that no VAT tax period is longer than 12 months (workspace deletion "
                "keeps the records 7 years from issue), and that the "
                "trade record types (invoices, customs, transport, payment and origin documents) "
                "are the records art. 66 covers."
            ),
        ),
    ),
)

CALENDAR: Final = (
    PackCalendar(
        weekend=(Weekday.FRI, Weekday.SAT),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="SA",
        notes=(
            "Eid al-Fitr and Eid al-Adha follow the Hijri calendar, so their Gregorian dates move "
            "every year.",
        ),
        provenance=to_verify(
            WEEKEND_MOH,
            WEEKEND_NEWS,
            WEEKEND_READ,
            HOLIDAYS,
            HOLIDAYS_READ,
            what=(
                "Customs broker, Saudi Arabia: confirm on an official text the Friday-Saturday "
                "weekend (Royal Order of 23 June 2013, in force 29 June 2013 for ministries and "
                "financial institutions), whether customs (ZATCA, FASAH) and banks keep it, and "
                "that python-holidays' SA list matches the official holiday announcements."
            ),
        ),
    ),
)

RESIDENCY: Final = Residency(
    suggested_cells=("sa-1",),
    rules=(
        ResidencyRule(
            code="VAT_RECORDS_IN_KINGDOM",
            summary=(
                "VAT invoices, records and documents are kept in the Kingdom, on paper or "
                "electronically through a terminal or access point in the Kingdom; for a resident "
                "taxable person the computer or server is in the Kingdom."
            ),
            legal_basis="VAT Implementing Regulations art. 66(3)",
            records_in_country=True,
            authorisation=(
                "A taxable person with a permanent establishment in the Kingdom may keep a "
                "central system abroad if a workstation in the Kingdom gives access to all its "
                "VAT data."
            ),
            provenance=to_verify(
                VAT_IR,
                VAT_IR_READ,
                RECORDS_GUIDE,
                RECORDS_GUIDE_READ,
                what=(
                    "Lawyer, Saudi Arabia: confirm that a resident taxable person's electronic "
                    "VAT records must sit on a server in the Kingdom (guideline §8.3.1), whether "
                    "records hosted by EximFlow in the sa-1 cell meet art. 66(3), and the "
                    "permanent-establishment exception."
                ),
            ),
        ),
        ResidencyRule(
            code="PDPL_TRANSFERS",
            summary=(
                "Personal data may leave the Kingdom only for the purposes PDPL art. 29 lists, "
                "without prejudice to national security or the Kingdom's vital interests, with "
                "an adequate level of protection abroad, and limited to the minimum needed."
            ),
            legal_basis=(
                "Personal Data Protection Law (Royal Decree M/19 of 9/2/1443H) art. 29; "
                "Regulation on Personal Data Transfer outside the Kingdom"
            ),
            tenant_duty=(
                "As controller, assess the transfer and use the safeguards the Transfer "
                "Regulation sets (such as SDAIA's standard contractual clauses) before personal "
                "data leaves the Kingdom."
            ),
            provenance=to_verify(
                PDPL,
                PDPL_READ,
                TRANSFER_NOTE,
                TRANSFER_NOTE_READ,
                what=(
                    "Lawyer, Saudi Arabia: read the Transfer Regulation (as amended, in force "
                    "1 Sep 2024) on sdaia.gov.sa: the adequacy list, the safeguards (standard "
                    "contractual clauses), when a risk assessment is required, and whether "
                    "hosting outside the sa-1 cell is a transfer."
                ),
            ),
        ),
    ),
)

DOCUMENT_LANGUAGES: Final = (
    DocumentLanguageRule(
        document=RECORDS,
        languages=("ar",),
        rule=(
            "Records are kept in Arabic; records kept electronically are entered in Arabic as far "
            "as practicable."
        ),
        provenance=to_verify(
            VAT_IR,
            VAT_IR_READ,
            RECORDS_GUIDE,
            RECORDS_GUIDE_READ,
            what=(
                "Tax adviser, Saudi Arabia: confirm art. 66(2)-(3) (records in Arabic, electronic "
                "entries in Arabic as far as practicable) and whether a bilingual record with an "
                "Arabic part meets it."
            ),
        ),
    ),
)
