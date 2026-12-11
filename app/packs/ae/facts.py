"""United Arab Emirates: pack framework v2 facts (ADR 0230), verified ones only (Standard pack
today; Deep from G2). Source: docs/product/research/global/middle-east-africa.md (AE rows)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Final

from app.core.constants import TradeDirection
from app.packs.base import TRADE_RECORD_TYPES
from app.packs.facts import (
    CUSTOMS_VALUE,
    CustomsValueRule,
    Deadline,
    Destination,
    DocumentLanguageRule,
    EInvoicePhase,
    EInvoiceScheme,
    EvidenceRule,
    HolidaySource,
    ImportLevy,
    PackCalendar,
    Residency,
    RetentionRule,
    StartEvent,
    TaxEffect,
    TaxTreatment,
    ValueBasis,
    Weekday,
    to_verify,
    verified,
)

AE_EINVOICE_GUIDELINES: Final = (
    "https://mof.gov.ae/wp-content/uploads/2026/10/UAE-Electronic-Invoicing-Guidelines_En.pdf"
)
PINT_AE_BTAE_07: Final = (
    "https://docs.peppol.eu/poac/ae/pint-ae/trn-invoice/semantic-model/btae-07/"
)
AE_EINVOICE_READ_ON: Final = "(read 2026-12-05)"

E_INVOICE: Final = (
    EInvoiceScheme(
        code="UAE_E_INVOICE",
        name="Electronic invoicing system",
        issued_through="An Accredited Service Provider (ASP)",
        destinations=(Destination.DOMESTIC, Destination.ABROAD),
        reference_label="UUID (BTAE-07)",
        phases=(
            EInvoicePhase(
                starts=date(2027, 1, 1),
                scope=(
                    "Businesses with revenue of AED 50 million or more (Accredited Service "
                    "Provider appointed by 30 Oct 2026)"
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
            "Ministerial Decisions 243 and 244 of 2025 as amended by Decisions 66 and 197 of "
            "2026: every business transaction of a person doing business in the State, exports "
            "included; voluntary use and a pilot from 1 Jul 2026.",
            "Excluded: sovereign government activity, airline passenger tickets and EMDs, airline "
            "air waybills (for 24 months), exempt or zero-rated financial services, and "
            "transactions between members of the same tax group (for 24 months from "
            "1 Jan 2027); B2C transactions and B2C-only businesses wait for a later decision.",
            "Issue and transmit within 14 business days of the transaction (the VAT Law's "
            "timeline applies to registrants); keep records for the Tax Procedures Law period.",
            "The reference is the PINT AE UUID (BTAE-07) the Accredited Service Provider "
            "generates for each e-invoice; the FTA issues no identifier. Not the invoice number "
            "(IBT-001) or an ASP message id. An export to a buyer without a Peppol id uses "
            "endpoint 0235:9900000099.",
        ),
        provenance=verified(
            "https://mof.gov.ae/wp-content/uploads/2025/09/Ministerial-Decision-no.-243-of-2025-on-the-Electronic-Invoicing-System.pdf",
            "https://mof.gov.ae/wp-content/uploads/2025/09/Ministerial-Decision-No.-244-of-2025-on-the-Implementation-of-the-Electronic-Invoicing-System.pdf",
            "https://mof.gov.ae/wp-content/uploads/2026/05/Ministerial-Resolution-No.-66-of-2026-Amending-Certain-Provisions-of-Ministerial-Resolution-No.-244-of-2025-Regarding-the-Implementation-of-the-Electronic-Invoicing-System-En-20260514.pdf",
            "https://mof.gov.ae/wp-content/uploads/2026/10/Ministerial-Decision-No.-197-of-2026-%E2%80%93-Amending-Certain-Provisions-of-Ministerial-Decision-No.-243-of-2025-on-the-Electronic-Invoicing-System_En.pdf",
            # Reference label (#527): Guidelines V 2.1 (25 Nov 2026) §3 glossary "UUID", §5.1
            # steps 8-10, §5.2 row 7, §10.4 scenario 8 and §18.3.3 (0235:9900000099); PINT AE
            # Billing 1.0.4 BTAE-07, cbc:UUID 1..1, no syntax rule, so no reference_pattern.
            f"{AE_EINVOICE_GUIDELINES} {AE_EINVOICE_READ_ON}",
            f"{PINT_AE_BTAE_07} {AE_EINVOICE_READ_ON}",
        ),
    ),
)

RESIDENCY: Final = Residency(suggested_cells=("me-1",))


# --- #113 UAE identity and record keeping: calendar, retention, record languages. Every fact is
# to verify until an expert signs it off (TICKET_STANDARD §10); each cites the source URL and the
# date it was read.

ACCESSED: Final = "2026-12-04"

# Federal Decree-Law No. 47 of 2022 on the Taxation of Corporations and Businesses (MoF English
# translation), arts. 53 (return due 9 months after the tax period), 56 (record keeping), 57 (tax
# period = financial year) and 58 (the FTA may approve a different tax period).
CT_LAW: Final = (
    "https://mof.gov.ae/wp-content/uploads/2022/12/Federal-Decree-Law-No.-47-of-2022-EN.pdf"
)
CT_LAW_READ: Final = f"Federal Decree-Law No. 47 of 2022 arts. 53 and 56-58, accessed {ACCESSED}"
# FTA Decision No. 5 of 2023 on the Conditions for Change in Tax Period (art. 58): a current tax
# period may be extended to at most 18 months, a next one shortened to 6-12 months.
TAX_PERIOD_CHANGE: Final = (
    "https://tax.gov.ae/Datafolder/Files/Legislation/Corporate%20Tax/26%20april%20leg%20CT/"
    "FTA%20Decision%20No.%205%20of%202023%20on%20the%20Conditions%20for%20Change%20in%20Tax%20"
    "Period%20-%20for%20publishing.pdf"
)
TAX_PERIOD_CHANGE_READ: Final = (
    f"FTA Decision No. 5 of 2023 (change in tax period, at most 18 months), accessed {ACCESSED}"
)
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
# The official list of UAE public holidays; python-holidays (AE) is the data EximFlow loads.
PUBLIC_HOLIDAYS: Final = (
    "https://u.ae/en/information-and-services/public-holidays-and-religious-affairs/public-holidays"
)
PUBLIC_HOLIDAYS_READ: Final = f"u.ae, public holidays, accessed {ACCESSED}"
HOLIDAYS: Final = "https://holidays.readthedocs.io/en/latest/"
HOLIDAYS_READ: Final = f"python-holidays supported countries (AE), accessed {ACCESSED}"
# --- #978 Federal announcements of the 2026 dates (FAHR, under Cabinet Resolution No. 27 of 2024
# on official holidays), read 2026-12-11. The pack adds no dates: see the calendar notes.
FAHR_NEWS: Final = "https://www.fahr.gov.ae/en/news/"
NEW_YEAR_2026: Final = (
    f"{FAHR_NEWS}fahr-announces-new-year-2026-holiday-for-the-federal-government/"
)
EID_AL_FITR_2026: Final = (
    "https://www.fahr.gov.ae/wp-content/uploads/2026/02/"
    "Circular-No.-2-of-2026-Regarding-the-Eid-Al-Fitr-Holiday-for-the-Year-1447H.pdf"
)
EID_AL_ADHA_2026: Final = (
    f"{FAHR_NEWS}the-federal-authority-for-human-resources-announces-the-eid-al-adha-holiday-"
    "for-the-federal-government-from-may-25-29-2026/"
)
PROPHET_BIRTHDAY_2026: Final = (
    "https://www.fahr.gov.ae/wp-content/uploads/2026/08/"
    "Circular-No.-11-of-2026-Regarding-The-Holiday-of-the-Prophet-Mohammads-Birthday-1448-AH.pdf"
)
NATIONAL_DAY_2026: Final = (
    f"{FAHR_NEWS}federal-government-holiday-for-the-uaes-55th-eid-al-etihad-to-run-from-2-to-4-"
    "december-2026/"
)
HOLIDAYS_2026_READ: Final = (
    "FAHR, 2026 holiday announcements for the federal government (New Year 1 Jan; Eid Al Fitr "
    "19-22 Mar; Arafat Day and Eid Al Adha 25-29 May; Prophet's Birthday 28 Aug; Eid Al Etihad "
    "2-4 Dec), accessed 2026-12-11"
)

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
        # Art. 56 counts from the end of the tax period. Art. 57 makes it the financial year (or
        # part of it), but art. 58 lets the FTA approve a different one, up to 18 months (FTA
        # Decision 5/2023), so the close of a 12-month fiscal year can come before the period's
        # end. `StartEvent` has no "end of tax period": the pack counts from the filing deadline
        # of that period's return (9 months after it ends, art. 53(1)), never earlier, as
        # TAX_RECORDS does.
        start=StartEvent.FILING_DEADLINE,
        legal_basis="Federal Decree-Law No. 47 of 2022 (Corporate Tax) art. 56(1)",
        document_types=TAX_RECORD_TYPES,
        notes=(
            "The law keeps them 7 years following the end of the tax period they relate to, "
            "notwithstanding the Tax Procedures Law; EximFlow counts from the filing deadline of "
            "that period's return (9 months after it ends, art. 53(1)), which is never earlier.",
            "The tax period is the financial year or part of it (art. 57); the FTA may approve a "
            "different one (art. 58), extended to at most 18 months (FTA Decision 5/2023).",
            "An exempt person keeps the records showing its exempt status for the same 7 years "
            "(art. 56(2)).",
        ),
        provenance=to_verify(
            CT_LAW,
            CT_LAW_READ,
            TAX_PERIOD_CHANGE,
            TAX_PERIOD_CHANGE_READ,
            what=(
                "Tax adviser, United Arab Emirates: confirm the 7 years following the end of the "
                "tax period (art. 56, against the Arabic text and later amendments), that counting "
                "from the filing deadline of the period's corporate tax return is never earlier, "
                "that no tax period (first, changed or transitional) runs longer than 18 months, "
                "and that the trade record types are the records art. 56 covers."
            ),
        ),
    ),
)

# TODO(verify): AE federal holiday days beyond the u.ae list (25 May, 4 Dec 2026), the 2026 Hijri
# New Year date and the 2027 announcements (no official 2027 list yet), #978.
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
            "Public holidays are those of Cabinet Resolution No. 27 of 2024 (the u.ae list, for "
            "the public and private sectors), dated by the federal government's (FAHR) "
            "announcements. 2026 as announced: New Year 1 Jan, Eid Al Fitr 19-22 Mar, Prophet's "
            "Birthday 28 Aug and Eid Al Etihad 2-4 Dec, as in python-holidays except Friday "
            "4 Dec: the u.ae list names 2 and 3 Dec, so 4 Dec (federal offices only) stays a "
            "business day. FAHR announced 25-29 May for Arafat Day and "
            "Eid Al Adha without saying which days the resolution covers; python-holidays has "
            "26-29 May. No official 2026 Hijri New Year announcement was read; python-holidays "
            "has 15 Jun. These are kept as python-holidays has them until verified.",
            "2027: no official list is published (each holiday is announced near its date), so "
            "the Islamic holidays are python-holidays' estimates until announced.",
        ),
        provenance=to_verify(
            WORKING_WEEK,
            WORKING_WEEK_READ,
            PUBLIC_HOLIDAYS,
            PUBLIC_HOLIDAYS_READ,
            HOLIDAYS,
            HOLIDAYS_READ,
            NEW_YEAR_2026,
            EID_AL_FITR_2026,
            EID_AL_ADHA_2026,
            PROPHET_BIRTHDAY_2026,
            NATIONAL_DAY_2026,
            HOLIDAYS_2026_READ,
            what=(
                "Customs broker, United Arab Emirates: confirm the Saturday-Sunday weekend (since "
                "1 Jan 2022, federal government) applies to customs (Dubai Customs, Abu Dhabi "
                "Customs) and banks for working-day deadlines, how Sharjah's Friday-Sunday "
                "weekend and the Friday half day should count, and that python-holidays' AE list "
                "matches the official u.ae public holidays and each year's announcements."
            ),
        ),
    ),
)

# Record languages: none modelled. Art. 5 of the Tax Procedures Executive Regulation lets the FTA
# accept records and other tax documents in English and ask for an Arabic translation of some or
# all of them, approved under the State's translation law; it requires no language to keep
# records in. `DocumentLanguageRule.languages` means the languages records must be kept in, so an
# "ar" row would overstate the source. Tax-invoice language (VAT Executive Regulation) unread.
# TODO(verify): whether UAE tax records or tax invoices must be kept or issued in Arabic (Tax
# Procedures Law language article, VAT Executive Regulation); art. 5 only allows a translation on
# request.
DOCUMENT_LANGUAGES: Final[tuple[DocumentLanguageRule, ...]] = ()
# --- end #113

# --- #114 UAE customs: the customs value and the levies on imports. Every fact is to verify until
# an expert signs it off (TICKET_STANDARD §10); each cites the source URL and the date it was read.

# Dubai Customs' FAQ: customs duty is 5% of the CIF value (alcohol 50%, cigarettes 100%), and the
# customs value of goods imported to Dubai is based on CIF.
DUBAI_CUSTOMS_FAQ: Final = "https://www.dubaicustoms.gov.ae/en/mobile/Pages/faq.aspx"
DUBAI_CUSTOMS_FAQ_READ: Final = (
    f"Dubai Customs FAQ (rate of customs duty; customs value based on CIF), accessed {ACCESSED}"
)
# GCC Common Customs Law art. 26 (value under the Rules of Implementation), arts. 9-10 (duties of
# the customs tariff, ad valorem or specific) and the Rules of Implementation, chapter 1 art. 1
# IV.B.1 (vii)-(viii): transport, loading, unloading, handling and insurance to the port or place
# of importation are added to the price (Oman Customs copy of the unified law).
GCC_CUSTOMS_LAW: Final = "https://customs.gov.om/media/tkdjyd2u/law.pdf"
GCC_CUSTOMS_LAW_READ: Final = (
    f"GCC Common Customs Law arts. 9, 10 and 26; Rules of Implementation ch. 1 art. 1 IV.B.1 "
    f"(vii)-(viii), accessed {ACCESSED}"
)
# Federal Decree-Law No. 8 of 2017 on VAT as amended (MoF consolidation 3.12.25): art. 3 (5%
# standard rate on supplies and imports), art. 35 (import value: the customs value including
# insurance and freight, plus customs duties and excise tax paid on import), art. 48(1) (reverse
# charge for a taxable person importing for business), art. 49 (unregistered importers pay on
# import).
VAT_LAW: Final = (
    "https://mof.gov.ae/wp-content/uploads/2025/12/"
    "Federal-Decree-Law-No.-8-of-2017-and-amendments-en-3.12.25.pdf"
)
VAT_LAW_READ: Final = (
    f"Federal Decree-Law No. 8 of 2017 (VAT) as amended, arts. 3, 35, 48 and 49, "
    f"accessed {ACCESSED}"
)
# VAT Executive Regulation art. 48(1): the reverse charge on imports needs the importer's tax
# registration and its customs registration number; art. 50: otherwise VAT is paid before release.
VAT_REGULATION: Final = (
    "https://tax.gov.ae/datafolder/Files/Legislation/2026/"
    "Law-No-8-of-2017-and-its-amendments--09-2026.pdf"
)
VAT_REGULATION_READ: Final = (
    f"VAT Executive Regulation (Cabinet Decision 52/2017 as amended) arts. 48 and 50, accessed "
    f"{ACCESSED}"
)

CUSTOMS_DUTY: Final = "CUSTOMS_DUTY"

CUSTOMS_VALUE_RULES: Final = (
    CustomsValueRule(
        basis=ValueBasis.CIF,
        description=(
            "Transaction value plus transport, loading, unloading, handling and insurance to the "
            "port or place of importation (CIF)"
        ),
        legal_basis=(
            "GCC Common Customs Law art. 26 and its Rules of Implementation (value of goods for "
            "customs purposes); Federal Decree-Law No. 8 of 2017 (VAT) arts. 3 and 35"
        ),
        levies=(
            ImportLevy(
                code=CUSTOMS_DUTY,
                name="Customs duty (GCC Common Customs Tariff)",
                base=(CUSTOMS_VALUE,),
                rate=Decimal("5"),
                provenance=to_verify(
                    DUBAI_CUSTOMS_FAQ,
                    DUBAI_CUSTOMS_FAQ_READ,
                    GCC_CUSTOMS_LAW,
                    GCC_CUSTOMS_LAW_READ,
                    what=(
                        "Customs broker, United Arab Emirates: confirm 5% of the CIF value is the "
                        "general rate of the GCC Common Customs Tariff in every emirate, and which "
                        "lines differ (exempt, alcohol 50%, tobacco 100%, specific duties)."
                    ),
                ),
            ),
            ImportLevy(
                code="IMPORT_VAT",
                name="VAT on imports",
                base=(CUSTOMS_VALUE, CUSTOMS_DUTY),
                rate=Decimal("5"),
                provenance=to_verify(
                    VAT_LAW,
                    VAT_LAW_READ,
                    VAT_REGULATION,
                    VAT_REGULATION_READ,
                    what=(
                        "Tax adviser, United Arab Emirates: confirm import VAT is 5% of the "
                        "customs value plus customs duty (and excise tax where due) (arts. 3 and "
                        "35), reverse-charged on the VAT return by a registered importer that "
                        "gives the FTA its customs registration number (art. 48; Executive "
                        "Regulation art. 48(1)) and paid before release otherwise."
                    ),
                ),
            ),
        ),
        notes=(
            "Customs duty: 5% of the CIF value is the general rate; the tariff line's rate "
            "applies where it differs (exempt goods, alcohol 50%, cigarettes 100%).",
            "Import VAT is 5% of the customs value plus customs duty and any excise tax paid on "
            "import (VAT Decree-Law art. 35).",
            "A VAT-registered importer reverse-charges import VAT on its VAT return when it gives "
            "the FTA its customs registration number for the import (VAT Decree-Law art. 48(1); "
            "Executive Regulation art. 48(1)); otherwise the VAT is paid before the goods are "
            "released (Executive Regulation art. 50).",
        ),
        provenance=to_verify(
            DUBAI_CUSTOMS_FAQ,
            DUBAI_CUSTOMS_FAQ_READ,
            GCC_CUSTOMS_LAW,
            GCC_CUSTOMS_LAW_READ,
            what=(
                "Customs broker, United Arab Emirates: confirm the customs value of imports is the "
                "CIF value (transaction value plus transport, handling and insurance to the place "
                "of importation) in Dubai and Abu Dhabi, against the UAE text of the GCC Common "
                "Customs Law's Rules of Implementation."
            ),
        ),
    ),
)
# --- end #114

# --- #126 UAE VAT on exports: the zero rate for exported goods and its 90-day evidence. Every
# fact is to verify until an expert signs it off (TICKET_STANDARD §10); each cites the source URL
# and the date it was read. The e-invoice scheme (`E_INVOICE`) is verified on Ministerial
# Decisions 243 and 244 of 2025 as amended by Decision 66 of 2026 (ASP appointment for revenue of
# AED 50 million or more by 30 Oct 2026; go-live 1 Jan 2027 unchanged) and Decision 197 of 2026
# (in force 1 Oct 2026: same-tax-group transactions excluded for 24 months from 1 Jan 2027,
# 14 business days to issue, storage no longer tied to the State). Re-read against the Ministry's
# published texts and its Electronic Invoicing Guidelines v2.1 (25 Nov 2026) on 2026-12-05;
# owner decision on #126. Its reference label "UUID (BTAE-07)" was added on the owner decision of
# 2026-12-05 (#527).

VAT_LAW_EXPORT_READ: Final = (
    f"Federal Decree-Law No. 8 of 2017 (VAT) as amended, arts. 3 (5% standard rate) and 45(1) "
    f"(zero rate on the export of goods outside the Implementing States), accessed {ACCESSED}"
)
VAT_REGULATION_EXPORT_READ: Final = (
    f"VAT Executive Regulation (Cabinet Decision 52/2017 as amended, art. 30 as amended by Cabinet "
    f"Decision 100/2024 from 15 Nov 2024), art. 30(1), (3), (4), (7) and (9), accessed {ACCESSED}"
)

# Proof of export (#516): any one of art. 30(1)(b)'s combinations, read 2026-12-05 in the MoF
# consolidation of the Executive Regulation (up to Cabinet Decision 149/2026; "not an official
# translation"). Art. 30(1)(b) as amended from 15 Nov 2024: "The exporter retains any of
# the following: 1) a customs declaration, and Commercial Evidence that proves the Export, 2) a
# Shipping Certificate and Official Evidence that prove the Export, or 3) a customs declaration
# that proves the suspension arrangement of customs duties, in case the Goods are put into customs
# suspension."
VAT_REGULATION_MOF: Final = (
    "https://mof.gov.ae/wp-content/uploads/2026/10/"
    "Cabinet-Decision-No.-52-of-2017-of-the-Executive-Regulation-of-Federal-Decree-Law-No-8-of-"
    "2017-and-its-amendments_En.pdf"
)
VAT_REGULATION_MOF_READ: Final = (
    "VAT Executive Regulation (Cabinet Decision 52/2017, MoF consolidation up to Cabinet Decision "
    "149/2026, not an official translation), art. 30(1)(a) and (b), (4)(a) to (c), (7) and (9), "
    "read 2026-12-05"
)
# The FTA's guide: before 15 Nov 2024 both Official and Commercial Evidence were required, and
# the amendment is not retroactive. EximFlow holds no invoices from before then, so no dated rule.
FTA_ADMIN_EXCEPTIONS_GUIDE: Final = (
    "https://tax.gov.ae/Datafolder/Files/Pdf/2025/"
    "VAT%20Administrative%20Exceptions%20Guide%20-%20EN%20-%2005%2012%202025.pdf"
)
FTA_ADMIN_EXCEPTIONS_GUIDE_READ: Final = (
    "FTA VAT Administrative Exceptions Guide (05 Dec 2025), exports before and from "
    "15 Nov 2024, read 2026-12-05"
)
# The Executive Regulation before Cabinet Decision 100/2024 (FTA publication of 17 Nov 2022).
VAT_REGULATION_PRE_2024: Final = (
    "https://tax.gov.ae/Datafolder/Files/Legislation/"
    "Executive%20Regulation%20of%20Federal%20Decree%20Law%20No%208%20of%202017%20-%20"
    "Publish%2017112022.pdf"
)
VAT_REGULATION_PRE_2024_READ: Final = (
    "VAT Executive Regulation before Cabinet Decision 100/2024 (FTA publication 17 Nov 2022), "
    "art. 30(4)(b), read 2026-12-05"
)

# Each set below is enough on its own (EvidenceRule.any_of, #511):
# - Route 1, a customs declaration with Commercial Evidence (art. 30(4)(b)): "1) Air waybill or
#   air manifest. 2) Sea waybill or sea manifest. 3) Land waybill, or land manifest." SWB, AWB
#   and CMR are the sea, air and land waybills; manifests have no document type.
# - BL, the sea carrier's bill of lading, is kept beside them as route 1's sea document.
# TODO(verify): "BL" is not in art. 30(4)(b) since 15 Nov 2024; the pre-2024 text listed
# "1) Airway bill. 2) Bill of lading. 3) Consignment note. 4) Certificate of shipment."
# (VAT_REGULATION_PRE_2024, read 2026-12-05). Kept as Commercial Evidence until a tax adviser
# confirms a bill of lading still proves the export.
# - Route 2, a Shipping Certificate (the carrier's "equivalent of a commercial evidence where it
#   is not available", art. 30(4)(c)) with Official Evidence (customs' export or exit
#   certificate, art. 30(4)(a)). The Shipping Certificate has no document type, so the
#   alternative is the Official Evidence alone, EXIT_CONFIRMATION (#513).
# TODO(verify): route 2 closes on customs' exit certificate alone; the shipping certificate that
# art. 30(1)(b)(2) asks for with it is not tracked as a document.
# - Route 3, a customs declaration proving customs suspension, is not an alternative: a bare
#   CUSTOMS_DEC would close every task. It stays in the deadline rule and the "Evidence:" note.
EXPORT_EVIDENCE: Final = (
    ("CUSTOMS_DEC", "SWB"),
    ("CUSTOMS_DEC", "AWB"),
    ("CUSTOMS_DEC", "CMR"),
    ("CUSTOMS_DEC", "BL"),
    ("EXIT_CONFIRMATION",),
)

TAX_TREATMENTS: Final = (
    TaxTreatment(
        code="EXPORT_ZERO_RATED",
        name="Export of goods (zero-rated)",
        applies_when=(
            "Goods physically exported to a place outside the GCC Implementing States, or put "
            "into a customs suspension regime under the GCC Common Customs Law, within 90 days "
            "of the date of supply"
        ),
        legal_basis="Federal Decree-Law 8/2017 art. 45(1); Executive Regulation art. 30",
        destinations=(Destination.ABROAD,),
        effect=TaxEffect.ZERO_RATED,
        direction=TradeDirection.EXPORT,
        legend=None,  # no mandated invoice wording found
        e_invoice="UAE_E_INVOICE",  # from the workspace's phase start (Decision 244/2025 art. 5)
        evidence=EvidenceRule(
            documents=(),
            any_of=EXPORT_EVIDENCE,  # #516: any one combination of art. 30(1)(b)
            deadline=Deadline(
                start=StartEvent.TIME_OF_SUPPLY,
                days=90,
                rule=(
                    "The goods are exported, or put into customs suspension, within 90 days of "
                    "the date of supply, and the exporter keeps the customs declaration with "
                    "commercial evidence, a shipping certificate with official evidence, or, "
                    "for goods put into customs suspension, the customs declaration proving the "
                    "suspension of customs duties (art. 30(1)(b)); the FTA may extend the 90 "
                    "days on a written application (art. 30(7))"
                ),
            ),
            consequence=(
                "Standard rate (5%) applies: without export within 90 days, or the longer period "
                "the FTA allowed, VAT is charged as on a supply in the State (art. 30(9))."
            ),
            provenance=to_verify(
                VAT_REGULATION,
                VAT_REGULATION_EXPORT_READ,
                VAT_REGULATION_MOF,
                VAT_REGULATION_MOF_READ,
                FTA_ADMIN_EXCEPTIONS_GUIDE,
                FTA_ADMIN_EXCEPTIONS_GUIDE_READ,
                VAT_REGULATION_PRE_2024,
                VAT_REGULATION_PRE_2024_READ,
                what=(
                    "Tax adviser, United Arab Emirates: confirm the 90 days from the date of "
                    "supply (art. 30(1)(a)); that any one of these proves the export "
                    "(art. 30(1)(b)): the customs declaration with a sea, air or land waybill "
                    "(art. 30(4)(b)), or a shipping certificate with customs' exit certificate "
                    "as the official evidence (art. 30(4)(a) and (c)); EximFlow closes that "
                    "second route on the exit certificate alone, and the shipping certificate "
                    "is also needed. Confirm a bill of lading still counts as commercial "
                    "evidence: art. 30(4)(b) has not listed it since 15 Nov 2024. Exports "
                    "before 15 Nov 2024 needed both official and commercial evidence (FTA "
                    "guide: the amendment is not retroactive); EximFlow holds no invoices from "
                    "before then, so no dated rule is kept. Confirm a late export is charged "
                    "at 5% (art. 30(9))."
                ),
            ),
        ),
        notes=(
            "Evidence: the customs declaration and commercial evidence (air, sea or land waybill "
            "or manifest), a shipping certificate and official evidence (customs' export or "
            "exit certificate, or the destination authority's entry certificate), or, for goods "
            "put into customs suspension, the customs declaration proving the suspension of "
            "customs duties (art. 30(1)(b) and (4)).",
            "The evidence identifies the supplier, the consignor, the goods, the value, the "
            "destination, and the mode of transport and route (art. 30(5)).",
            "An indirect export (the overseas customer exports) is zero-rated on the same 90 "
            "days when the customer gives the supplier a copy of the evidence, the goods are "
            "not used or altered before export and don't leave with a passenger or crew member "
            "(art. 30(2)).",
            "Moving goods into, or supplying goods to, a Designated Zone from the State is not "
            "an export (art. 30(3)).",
        ),
        provenance=to_verify(
            VAT_LAW,
            VAT_LAW_EXPORT_READ,
            VAT_REGULATION,
            VAT_REGULATION_EXPORT_READ,
            what=(
                "Tax adviser, United Arab Emirates: confirm exported goods are zero-rated under "
                "art. 45(1) on the conditions of Executive Regulation art. 30 as amended by "
                "Cabinet Decision 100/2024, that no invoice legend or registration is required "
                "for it, and that an in-scope supplier's export invoices need the e-invoice."
            ),
        ),
    ),
)
# TODO(verify): no DESIGNATED_ZONE treatment: how supplies into and between Designated Zones are
# taxed (VAT Decree-Law arts. 50-52, Executive Regulation art. 51) was not read for this ticket.
# --- end #126
