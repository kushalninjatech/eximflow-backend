"""India: pack framework v2 facts (ADR 0230). Sources: docs/product/research/global/south-asia.md
(India rows) and GLOBAL_PLAN §5.3-5.4; each fact cites the primary source it was read on, or says
what is still to verify."""

from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal
from typing import Final

from app.core.constants import TradeDirection
from app.packs.base import TRADE_RECORD_TYPES, PackParameter
from app.packs.facts import (
    CUSTOMS_VALUE,
    AdvanceFiling,
    CustomsValueRule,
    Deadline,
    DeadlineEvent,
    Destination,
    EInvoicePhase,
    EInvoiceScheme,
    EvidenceRule,
    FilingDeadline,
    FilingParty,
    HolidaySource,
    ImportLevy,
    NumberingRule,
    PackCalendar,
    PackHoliday,
    Residency,
    ResidencyRule,
    RetentionRule,
    StartEvent,
    TaxEffect,
    TaxTreatment,
    TransportMode,
    ValueBasis,
    Weekday,
    to_verify,
    verified,
)

RULE_46: Final = (
    "https://gstcouncil.gov.in/sites/default/files/2024-04/notfctn-17-central-tax-english.pdf"
)
# CGST Rules r.46 as currently in force (CBIC tax information portal), read 2026-12-09.
CGST_RULE_46: Final = "https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter6/rule46_v1.00.html"
LUT_LEGEND: Final = (
    "SUPPLY MEANT FOR EXPORT/SUPPLY TO SEZ UNIT OR SEZ DEVELOPER FOR AUTHORISED OPERATIONS UNDER "
    "BOND OR LETTER OF UNDERTAKING WITHOUT PAYMENT OF INTEGRATED TAX"
)
IGST_LEGEND: Final = (
    "SUPPLY MEANT FOR EXPORT/SUPPLY TO SEZ UNIT OR SEZ DEVELOPER FOR AUTHORISED OPERATIONS ON "
    "PAYMENT OF INTEGRATED TAX"
)
# CGST Rule 46 (as substituted for exports): recipient name and address, delivery address and
# destination country.
EXPORT_INVOICE_FIELDS: Final = (
    "recipient_name_and_address",
    "delivery_address",
    "destination_country",
)

# CGST Rules r.96A and r.96 (CBIC tax information portal), read 2026-12-05.
CGST_RULE_96A: Final = "https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter10/rule96a_v1.00.html"
CGST_RULE_96: Final = "https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter10/rule96_v1.00.html"
IGST_ACT_S16: Final = "https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/acts/2017_IGST_Act/active/chaptervii/section16_v1.00.html"
# CGST Act as consolidated on 28-09-2022 (CBIC); later amendments not confirmed. Read for s.54(1)
# on 2026-12-05 and for s.2(62) and s.16(1) on 2026-12-12 (the per-section pages of the active
# Act did not load: HTTP 500 / request rejected).
CGST_ACT_2022: Final = "https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/acts/2017_CGST_act/documents/Central_Goods_and_Services_Tax_Act__2017_28-September-2022.html"
CGST_ACT_S54_2022: Final = CGST_ACT_2022
# CGST Rules r.36 as currently in force (CBIC tax information portal), read 2026-12-12.
CGST_RULE_36: Final = "https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter5/rule36_v1.00.html"

_LUT_EXPORT_WINDOW = EvidenceRule(
    documents=("CUSTOMS_DEC",),
    deadline=Deadline(
        start=StartEvent.INVOICE_DATE,
        months=3,
        rule="Goods exported under LUT leave India within three months of the invoice date",
    ),
    consequence=(
        "Pay the tax with interest (CGST Act s.50(1)) within 15 days after the three months, or "
        "the longer period the Commissioner allowed; if unpaid, the LUT is withdrawn and the "
        "amount recovered (CGST Rules r.96A(1)(a), (3))."
    ),
    provenance=to_verify(
        f"{CGST_RULE_96A} (read 2026-12-05)",
        what=(
            "Confirm the consequence of Rule 96A(1)(a) and (3) (tax plus s.50(1) interest within 15 "
            "days after the three months, or the longer period the Commissioner allowed; the LUT "
            "is withdrawn and the amount recovered) and that the shipping bill, with its export "
            "confirmation under r.96A(2), is the evidence. Services exports (r.96A(1)(b)) are "
            "not covered."
        ),
    ),
)

# On payment of IGST there is no evidence deadline: the shipping bill is a deemed refund
# application (r.96(1)). The 2-year refund limit (CGST Act s.54(1)) runs from the vessel's
# departure; read from the 28-09-2022 consolidated copy, later amendments not confirmed.
_IGST_PAID_EVIDENCE = EvidenceRule(
    documents=("CUSTOMS_DEC", "EXIT_CONFIRMATION"),
    consequence=(
        "The shipping bill is not treated as a refund claim for the IGST paid until the export "
        "manifest or report covering it is filed and a valid GSTR-3B is furnished (CGST Rules "
        "r.96(1))."
    ),
    provenance=to_verify(
        f"{CGST_RULE_96} (read 2026-12-05)",
        f"{IGST_ACT_S16} (read 2026-12-05)",
        f"{CGST_ACT_S54_2022} (read 2026-12-05)",
        what=(
            "Confirm r.96(1): the shipping bill is the refund application once the carrier files "
            "the departure manifest, export manifest or export report covering it and a valid "
            "GSTR-3B is furnished. Also confirm the refund limit of two years from the relevant "
            "date, the day the ship or aircraft leaves India (CGST Act s.54(1), read from the "
            "28-09-2022 consolidated copy; later amendments not confirmed)."
        ),
    ),
)

TAX_TREATMENTS: Final = (
    TaxTreatment(
        code="EXPORT_LUT",
        name="Export under LUT, without payment of IGST",
        applies_when=(
            "Export of goods or services, or a supply to an SEZ unit or developer for authorised "
            "operations, under bond or Letter of Undertaking without payment of integrated tax"
        ),
        legal_basis="CGST Rules r.46, third proviso (substituted by Notification 17/2017-Central "
        "Tax, 27.07.2017)",
        destinations=(Destination.ABROAD, Destination.SPECIAL_ZONE),
        effect=TaxEffect.ZERO_RATED,
        legend=LUT_LEGEND,
        legend_required=True,
        legend_verbatim=True,
        required_registrations=("LUT",),
        invoice_fields=EXPORT_INVOICE_FIELDS,
        e_invoice="IRN",
        evidence=_LUT_EXPORT_WINDOW,
        notes=("The endorsement also covers exports under bond; this treatment checks the LUT.",),
        provenance=verified(RULE_46),
    ),
    TaxTreatment(
        code="EXPORT_IGST_PAID",
        name="Export on payment of IGST",
        applies_when=(
            "Export of goods or services, or a supply to an SEZ unit or developer for authorised "
            "operations, on payment of integrated tax"
        ),
        legal_basis="CGST Rules r.46, third proviso (substituted by Notification 17/2017-Central "
        "Tax, 27.07.2017)",
        destinations=(Destination.ABROAD, Destination.SPECIAL_ZONE),
        effect=TaxEffect.TAXED,
        legend=IGST_LEGEND,
        legend_required=True,
        legend_verbatim=True,
        invoice_fields=EXPORT_INVOICE_FIELDS,
        e_invoice="IRN",
        evidence=_IGST_PAID_EVIDENCE,
        notes=("The IGST paid on exported goods is claimed back under the IGST refund programme.",),
        provenance=verified(RULE_46),
    ),
)

# The IRN reference pattern and the SEZ destination were added to this verified row on the owner
# decision of #526 (PR #486 pattern); sources re-read 2026-12-05: FORM GST INV-01 (Notification
# 60/2020-Central Tax) field 1.1 IRN is "String (Length: 64)", generated by the IRP ("e-invoice is
# valid only when it has the IRN"), and field 1.2 Supply_Type_Code lists SEZWP/SEZWOP; the
# e-invoice System Detailed Overview v1.2 says "The hash computed by IRP will become the IRN"; the
# official sample Irn is 64 lower-case hex characters.
# The earlier phases were restated on the same owner decision (#346, PR #486 pattern); re-read
# 2026-12-09 on gstcouncil.gov.in: Notification 13/2020-CT (r.48(4), in force 1 Oct 2020) as
# amended by 61/2020 ("five hundred crore rupees") and 70/2020 ("any preceding financial year from
# 2017-18 onwards"; "or for exports"); 88/2020 ("one hundred crore rupees" w.e.f. 1 Jan 2021);
# 05/2021 ("fifty crore rupees" w.e.f. 1 Apr 2021); 01/2022 ("twenty crore rupees" w.e.f.
# 1 Apr 2022); 17/2022 ("ten crore rupees" w.e.f. 1 Oct 2022); 10/2023 ("five crore rupees" w.e.f.
# 1 Aug 2023).
# TODO(verify): the IRP 30-day reporting limit (AATO of ₹10 crore or more, from 1 April 2025) on
# the GSTN advisory itself; gst.gov.in refused automated reads, so the row carries no such note.
E_INVOICE: Final = (
    EInvoiceScheme(
        code="IRN",
        name="GST e-invoice (IRN)",
        issued_through="Invoice Registration Portal (IRP)",
        destinations=(Destination.DOMESTIC, Destination.ABROAD, Destination.SPECIAL_ZONE),
        reference_label="IRN",
        reference_pattern=re.compile(r"[0-9a-fA-F]{64}"),
        phases=(
            EInvoicePhase(
                starts=date(2020, 10, 1),
                scope=(
                    "Registered persons whose aggregate turnover in any preceding financial year "
                    "from 2017-18 exceeds ₹500 crore: B2B supplies and exports"
                ),
                threshold=Decimal("5000000000"),
                currency="INR",
            ),
            EInvoicePhase(
                starts=date(2021, 1, 1),
                scope=(
                    "Registered persons whose aggregate turnover in any preceding financial year "
                    "from 2017-18 exceeds ₹100 crore: B2B supplies and exports"
                ),
                threshold=Decimal("1000000000"),
                currency="INR",
            ),
            EInvoicePhase(
                starts=date(2021, 4, 1),
                scope=(
                    "Registered persons whose aggregate turnover in any preceding financial year "
                    "from 2017-18 exceeds ₹50 crore: B2B supplies and exports"
                ),
                threshold=Decimal("500000000"),
                currency="INR",
            ),
            EInvoicePhase(
                starts=date(2022, 4, 1),
                scope=(
                    "Registered persons whose aggregate turnover in any preceding financial year "
                    "from 2017-18 exceeds ₹20 crore: B2B supplies and exports"
                ),
                threshold=Decimal("200000000"),
                currency="INR",
            ),
            EInvoicePhase(
                starts=date(2022, 10, 1),
                scope=(
                    "Registered persons whose aggregate turnover in any preceding financial year "
                    "from 2017-18 exceeds ₹10 crore: B2B supplies and exports"
                ),
                threshold=Decimal("100000000"),
                currency="INR",
            ),
            EInvoicePhase(
                starts=date(2023, 8, 1),
                scope=(
                    "Registered persons whose aggregate turnover in any preceding financial year "
                    "from 2017-18 exceeds ₹5 crore: B2B supplies and exports"
                ),
                threshold=Decimal("50000000"),
                currency="INR",
            ),
        ),
        notes=(
            "Export invoices are in scope: Notification 70/2020-Central Tax added exports to the "
            "B2B supplies of Notification 13/2020-Central Tax.",
            "Not required of the persons in CGST Rules r.54(2), (3), (4) and (4A): input service "
            "distributors, insurers, banks and NBFCs, goods transport agencies, passenger "
            "transport and multiplex admission.",
            "Supplies to SEZ units and developers are in the e-invoice schema (FORM GST INV-01 "
            "supply types SEZWP/SEZWOP); the IRN is the 64-character hash the IRP returns.",
        ),
        provenance=verified(
            "https://gstcouncil.gov.in/sites/default/files/2024-05/notfctn-13-central-tax-english-2020.pdf",
            "https://gstcouncil.gov.in/sites/default/files/2024-05/notfctn-70-central-tax-english-2020.pdf",
            "https://gstcouncil.gov.in/sites/default/files/2024-05/10ct_eng.pdf",
            "https://gstcouncil.gov.in/node/4365",
            "https://www.gstcouncil.gov.in/sites/default/files/2024-05/notfctn-60-central-tax-english-2020.pdf",
            "https://einvoice1.gst.gov.in/Documents/GST_eInvoiceSystemDetailedOverview.pdf",
            "https://einvoice1.gst.gov.in/Documents/SampleJson.json",
            "https://gstcouncil.gov.in/sites/default/files/2024-05/notfctn-61-central-tax-english-2020.pdf",
            "https://gstcouncil.gov.in/sites/default/files/2024-05/notfctn-88-central-tax-english-2020.pdf",
            "https://gstcouncil.gov.in/sites/default/files/2024-05/notfctn-05-central-tax-english-2021.pdf",
            "https://gstcouncil.gov.in/sites/default/files/2024-05/nn_01_2022_english.pdf",
            "https://gstcouncil.gov.in/sites/default/files/2024-05/17-2022-ct-eng_1_1.pdf",
        ),
    ),
)

RETENTION: Final = (
    RetentionRule(
        code="GST_RECORDS",
        name="GST accounts and records",
        years=6,
        start=StartEvent.ANNUAL_RETURN_DUE,
        legal_basis=(
            "CGST Act s.36: until 72 months from the due date of the annual return for the year; "
            "while an appeal, revision, proceeding or investigation is open, until one year after "
            "its final disposal if that is later"
        ),
        document_types=("CI", "FREIGHT_INV", "PAYMENT_ADVICE"),
        provenance=verified(
            "https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/acts/2017_CGST_act/active/chapter8/section36_v1.00.html",
            "https://indiacode.nic.in/show-data?actid=AC_CEN_2_2_00042_201712_1517807328102&orderno=37&sectionId=5151&sectionno=36",
        ),
    ),
    RetentionRule(
        code="CUSTOMS_RECORDS",
        name="Customs records of importers and exporters",
        years=5,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        legal_basis=(
            "Customs Audit Regulations 2018: auditees (importers, exporters, custodians, warehouse "
            "licensees) keep records, electronic ones included, for at least 5 years"
        ),
        document_types=("CUSTOMS_DEC",),
        provenance=to_verify(
            "https://www.jawaharcustoms.gov.in/pdf/customs-manual-website-menu/Customs-Manual.pdf",
            what=(
                "CBIC Customs Manual 2025 (audit chapter, para 3.1) restates Customs Audit "
                "Regulations 2018 reg. 3: records kept for a minimum of five years. Read the "
                "regulations themselves (Notification 45/2018-Customs (N.T.); India Code refused "
                "automated reads) and confirm when the five years start; the end of the calendar "
                "year is assumed."
            ),
        ),
    ),
    RetentionRule(
        code="BOOKS_OF_ACCOUNT",
        name="Books of account and relevant papers (companies)",
        years=8,
        start=StartEvent.END_OF_FISCAL_YEAR,
        legal_basis="Companies Act 2013 s.128(5): books of account kept for 8 financial years",
        document_types=tuple(sorted(TRADE_RECORD_TYPES)),
        provenance=to_verify(
            "https://www.mca.gov.in/content/mca/global/en/acts-rules/ebooks/acts.html",
            what=(
                "Carried over from the pack's 8-year retention note (ADR 0068); the section text "
                "was not read in the 2026 research."
            ),
        ),
    ),
)

_CHENNAI_FAQ: Final = "https://chennaicustoms.gov.in/wp-content/uploads/2025/10/Faq.pdf"
_INPUT_TAX_READ: Final = f"{CGST_ACT_2022} (s.2(62), s.16(1); read 2026-12-12)"
_RULE_36_READ: Final = f"{CGST_RULE_36} (r.36(1)(d); read 2026-12-12)"

# Import IGST as input tax credit: the pack states the default (creditable); the conditions that
# decide a given import are still for a tax adviser to confirm (verify register IN-IMPORT-IGST-ITC).
IMPORT_TAX_PARAMETERS: Final = (
    PackParameter(
        key="import_igst_input_tax_credit",
        label="IGST paid on imports: input tax credit by default for a registered importer",
        value="creditable",
        sources=(_INPUT_TAX_READ, _RULE_36_READ),
        applies_to=(
            "Bill of entry IGST (CGST Act s.2(62)(a), s.16(1); CGST Rules r.36(1)(d)); BCD and "
            "SWS are not input tax"
        ),
        verify=(
            "Tax adviser: confirm the default that IGST on imports is creditable to a registered "
            "importer against the bill of entry, and the conditions the importer must meet: "
            "registration, use in the course or furtherance of business (s.16(1)), the s.16(2) "
            "conditions (goods received, return under s.39 furnished; whether the s.16(4) time "
            "limit applies to a bill of entry), no "
            "block under s.17(5), apportionment under s.17(1)-(2) for exempt or non-business use. "
            "Also confirm s.2(62) and s.16(1) are unchanged after the 28-09-2022 consolidated "
            "text read, and whether compensation cess on imports (not modelled) is creditable."
        ),
    ),
)

CUSTOMS_VALUE_RULES: Final = (
    CustomsValueRule(
        basis=ValueBasis.CIF,
        description=(
            "Transaction value including transport and insurance up to the place of importation; "
            "loading, unloading and handling charges there are no longer added (Notification "
            "91/2017-Customs (N.T.), 26.09.2017)"
        ),
        legal_basis="Customs Act 1962 s.14; Customs Valuation (Determination of Value of Imported "
        "Goods) Rules 2007",
        notes=(
            "Transhipment costs inside India are excluded (sixth proviso to r.10(2)).",
            "IGST is recoverable by default: a registered person takes credit of input tax on "
            "goods used or intended to be used in the course or furtherance of business (CGST Act "
            "s.16(1)), with the bill of entry as the document (CGST Rules r.36(1)(d)). BCD and "
            "SWS are not input tax. Whether an import qualifies (registration, business use, "
            "credit blocked under s.17(5), s.16(2) conditions) is the importer's call.",
        ),
        # `recoverable` is the default for a registered importer, not a ruling on any one import:
        # input tax (CGST Act s.2(62)) is GST and includes "(a) the integrated goods and services
        # tax charged on import of goods"; BCD and SWS are not GST, so they are not input tax.
        # Whether a given import qualifies is the importer's call (IN-IMPORT-IGST-ITC).
        levies=(
            ImportLevy(
                code="BCD",
                name="Basic customs duty",
                base=(CUSTOMS_VALUE,),
                recoverable=False,
                provenance=verified(_CHENNAI_FAQ, _INPUT_TAX_READ),
            ),
            ImportLevy(
                code="SWS",
                name="Social Welfare Surcharge",
                base=("BCD",),
                rate=Decimal("10"),
                recoverable=False,
                provenance=verified(_CHENNAI_FAQ, _INPUT_TAX_READ),
            ),
            ImportLevy(
                code="IGST",
                name="Integrated GST on imports",
                base=(CUSTOMS_VALUE, "BCD", "SWS"),
                recoverable=True,
                provenance=verified(_CHENNAI_FAQ, _INPUT_TAX_READ, _RULE_36_READ),
            ),
        ),
        provenance=verified("https://www.jawaharcustoms.gov.in/pdf/PN-2017/PN_132.pdf"),
    ),
)

_SAME_DAY = "By the end of the day of arrival"
ADVANCE_FILINGS: Final = (
    AdvanceFiling(
        code="BILL_OF_ENTRY",
        name="Bill of entry, before arrival",
        direction=TradeDirection.IMPORT,
        filed_by=(FilingParty.IMPORTER,),
        system="ICEGATE",
        deadlines=(
            FilingDeadline(
                mode=TransportMode.SEA,
                event=DeadlineEvent.ARRIVAL,
                end_of_day_offset=-1,
                rule="Before the end of the day (including holidays) preceding the day of arrival",
            ),
            FilingDeadline(
                mode=TransportMode.SEA,
                variant="neighbouring_origin",
                condition="Goods consigned from Bangladesh, Maldives, Myanmar, Pakistan or Sri Lanka",
                origins=("BD", "MV", "MM", "PK", "LK"),
                event=DeadlineEvent.ARRIVAL,
                end_of_day_offset=0,
                rule=_SAME_DAY,
            ),
            FilingDeadline(
                mode=TransportMode.AIR,
                event=DeadlineEvent.ARRIVAL,
                end_of_day_offset=0,
                rule=_SAME_DAY,
            ),
            FilingDeadline(
                mode=TransportMode.ROAD,
                condition="Imports through a land customs station",
                event=DeadlineEvent.ARRIVAL,
                end_of_day_offset=0,
                rule=_SAME_DAY,
            ),
            FilingDeadline(
                mode=TransportMode.RAIL,
                condition="Imports through a land customs station",
                event=DeadlineEvent.ARRIVAL,
                end_of_day_offset=0,
                rule=_SAME_DAY,
            ),
            FilingDeadline(
                mode=TransportMode.ANY,
                variant="inland_container_depot",
                condition="Imports cleared at an inland container depot",
                event=DeadlineEvent.ARRIVAL,
                end_of_day_offset=-1,
                rule="Before the end of the day (including holidays) preceding the day of arrival",
            ),
        ),
        notes=(
            "Customs Act s.46(3) as amended by Finance Act 2021; exceptions by Notification "
            "34/2021-Customs (N.T.), 29.03.2021.",
            "May be filed up to 30 days before the expected arrival.",
        ),
        provenance=verified("https://www.jawaharcustoms.gov.in/pdf/PN-2021/PN-29-2021.pdf"),
    ),
)

# --- #978 Official holiday lists (Central Government administrative offices, Delhi/New Delhi),
# read 2026-12-11. The pack lists only where the `holidays` package differs from them.
# 2026: DoPT O.M. F.No.12/2/2023-JCA of 3 July 2025, Annexure-I (copy circulated by ESIC).
HOLIDAYS_2026: Final = "https://roup.esic.gov.in/attachments/circularfile/DOPR_Office_Memorandum_English_1764568540.pdf"
# 2026 change: DoPT O.M. F.No.12/4/2020-JCA of 9 April 2026 declares Tuesday 14 April 2026 a
# holiday "for all Central Government Offices including Industrial Establishments throughout
# India" (copy circulated by ICMR).
AMBEDKAR_2026: Final = (
    "https://www.icmr.gov.in/icmrobject/uploads/Circular/1775813407_drbmambedkarjayanti2026.pdf"
)
# 2026 change: PIB (Ministry of Personnel), 22 May 2026: Delhi/New Delhi offices "shall remain
# closed on 28th May, 2026 on account of Id-ul-Zuha (Bakrid) (in place of 27th May, 2026)".
BAKRID_2026: Final = "https://www.pib.gov.in/PressReleasePage.aspx?PRID=2264022"
# 2027: DoPT O.M. F.No.12/2/2023-JCA of 16 July 2026, Annexure-I (forwarded by the Department of
# Posts, No. Y-21/2/2026-PE-II-DOP of 8 September 2026).
HOLIDAYS_2027: Final = "https://utilities.cept.gov.in/dop/pdfbind.ashx?id=15435"

CALENDAR: Final = (
    PackCalendar(
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="IN",
        notes=(
            "Public holidays are those of Central Government administrative offices in "
            "Delhi/New Delhi (Customs is a central department): the compulsory holidays plus the "
            "three optional ones the Department of Personnel and Training (DoPT) fixes for "
            "Delhi/New Delhi. Port-city state holidays are workspace overrides.",
            "2026 follows DoPT O.M. F.No.12/2/2023-JCA (3 July 2025) with two later changes: "
            "14 April 2026 declared a holiday (DoPT O.M. of 9 April 2026) and Id-ul-Zuha moved "
            "from 27 to 28 May 2026 (PIB, 22 May 2026). The closure of Delhi offices on "
            "11 September 2026 (BRICS summit) is not a holiday and is not listed.",
            "2027 follows DoPT O.M. F.No.12/2/2023-JCA (16 July 2026): Holi is on 23 March (the "
            "holidays package has 22 March), Mahavir Jayanti on Monday 19 April (the package has "
            "Sunday 18 April), and 14 April is a working day. Id-ul-Fitr, Id-ul-Zuha, "
            "Muharram and Id-e-Milad may move with the sighting of the moon; Dr. B.R. Ambedkar's "
            "birthday (14 April) is not on the 2027 list (it was declared separately in 2026).",
        ),
        provenance=to_verify(
            "https://pypi.org/project/holidays/",
            "docs/product/research/global/cross-cutting.md §G",
            "https://www.jawaharcustoms.gov.in/pdf/customs-manual-website-menu/Customs-Manual.pdf",
            HOLIDAYS_2026,
            AMBEDKAR_2026,
            BAKRID_2026,
            HOLIDAYS_2027,
            what=(
                "The Saturday-Sunday weekend is assumed (the research lists only countries whose "
                "weekend differs); confirm against the official working week. The CBIC Customs "
                "Manual 2025 makes all Saturdays except the second a working day for faceless "
                "assessment groups. Confirm the Delhi/New Delhi central-government holiday list "
                "is the right national calendar for customs and banks, and each year's "
                "moon-sighting changes to the Islamic holidays."
            ),
        ),
        # Official dates the package lacks (DoPT lists above)
        extra_holidays=(
            PackHoliday(date(2026, 5, 28), "Id-ul-Zuha (Bakrid)"),
            PackHoliday(date(2027, 3, 23), "Holi"),
            PackHoliday(date(2027, 4, 19), "Mahavir Jayanti"),
        ),
        # Package weekday holidays the official lists don't have
        extra_working_days=(
            date(2026, 5, 27),  # Id-ul-Zuha moved to 28 May (PIB, 22 May 2026)
            date(2027, 3, 22),  # the 2027 list has Holi on 23 March
            date(2027, 4, 14),  # not on the 2027 list (Ambedkar's birthday)
        ),
    ),
)

# DPDP commencement (#348), read 2026-12-11. G.S.R. 843(E) of 13.11.2025 (Gazette of India
# No. 757) brings ss.3-17 (s.16 included) and s.44(2) (omitting IT Act s.43A) into force
# "eighteen months from the date of publication of this gazette"; G.S.R. 846(E) of 13.11.2025
# (No. 760), DPDP Rules 2025 r.1(4), brings r.15 in "eighteen months after the date of
# publication". Thirteen November 2025 plus eighteen months: 13 May 2027.
DPDP_ACT_COMMENCEMENT: Final = (
    "https://egazette.gov.in/WriteReadData/2025/267647.pdf (G.S.R. 843(E), 13.11.2025, para (c): "
    "ss.3-17 and s.44(2) in force eighteen months from publication; read 2026-12-11)"
)
DPDP_RULES_2025: Final = (
    "https://www.meity.gov.in/static/uploads/2025/11/53450e6e5dc0bfa85ebd78686cadad39.pdf "
    "(G.S.R. 846(E), 13.11.2025, DPDP Rules 2025 r.1(4) and r.15; read 2026-12-11)"
)
DPDP_ACT_2023: Final = (
    "https://www.meity.gov.in/static/uploads/2024/06/2bf1f0e9f04e6fb4f8fef35e82c42aa5.pdf "
    "(DPDP Act 2023 s.16 and s.44(2)(a); read 2026-12-11)"
)
DPDP_TRANSFERS_FROM: Final = date(2027, 5, 13)

RESIDENCY: Final = Residency(
    suggested_cells=("in-1",),
    rules=(
        ResidencyRule(
            code="DPDP_LOCALISATION",
            summary=(
                "Ordinary data fiduciaries face no data-localisation rule; significant data "
                "fiduciaries follow government directions on restricted categories of data, "
                "including local storage where needed."
            ),
            legal_basis="Digital Personal Data Protection Act 2023; DPDP Rules 2025 (notified "
            "14.11.2025, 18 months of phased compliance)",
            provenance=verified(
                "https://static.pib.gov.in/WriteReadData/specificdocs/documents/2025/nov/doc20251117695301.pdf"
            ),
        ),
        ResidencyRule(
            code="IT_SPDI_TRANSFERS",
            summary=(
                "Until the DPDP Act s.16 commences, sensitive personal data may be transferred "
                "to a body in or outside India that ensures the same level of protection, only "
                "if the transfer is necessary for a lawful contract with the provider of the "
                "information or the provider has consented."
            ),
            legal_basis="Information Technology Act 2000 s.43A; Information Technology "
            "(Reasonable security practices and procedures and sensitive personal data or "
            "information) Rules 2011 (G.S.R. 313(E), 11.04.2011) r.7",
            effective_to=DPDP_TRANSFERS_FROM - timedelta(days=1),
            provenance=to_verify(
                DPDP_ACT_2023,
                DPDP_ACT_COMMENCEMENT,
                what=(
                    "The end date is read: DPDP Act s.44(2)(a) omits IT Act s.43A and comes in "
                    "with s.16 eighteen months from 13.11.2025 (G.S.R. 843(E)), taken as "
                    "13.05.2027, so this rule ends 12.05.2027 (a lawyer confirms 13 or 14 May: "
                    "the Gazette is dated 13.11.2025 but was signed 14.11.2025 and PIB says "
                    "14 November). The r.7 wording is unconfirmed until G.S.R. 313(E) r.7 is "
                    "read: the SPDI Rules 2011 Gazette copy (indiacode.nic.in) did not answer on "
                    "2026-12-11 and no meity.gov.in copy was found."
                ),
            ),
        ),
        ResidencyRule(
            code="DPDP_TRANSFERS",
            summary=(
                "Personal data may be transferred abroad unless the Central Government restricts "
                "transfers to a notified country; no country had been notified. Data fiduciaries "
                "meet any requirements the government sets for making personal data available "
                "to a foreign State or an entity under its control."
            ),
            legal_basis="Digital Personal Data Protection Act 2023 s.16; DPDP Rules 2025 r.15",
            effective_from=DPDP_TRANSFERS_FROM,
            provenance=to_verify(
                DPDP_ACT_2023,
                DPDP_RULES_2025,
                DPDP_ACT_COMMENCEMENT,
                what=(
                    "s.16 and r.15 read on MeitY's copies; the start date is computed from "
                    "G.S.R. 843(E) para (c) and r.1(4) (eighteen months from publication on "
                    "13.11.2025) as 13.05.2027: a lawyer confirms 13 or 14 May. No notification "
                    "restricting a country under s.16(1), and no general or special order under "
                    "r.15, was found on 2026-12-11; check again before the start date."
                ),
            ),
        ),
    ),
)

NUMBERING: Final = (
    NumberingRule(
        document="CI",
        rule=(
            "A consecutive serial number not exceeding sixteen characters, in one or multiple "
            "series, containing alphabets or numerals or the special characters hyphen or dash "
            "and slash, and any combination thereof, unique for a financial year (CGST Rules "
            "r.46(b))"
        ),
        pattern=re.compile(r"[A-Za-z0-9/-]{1,16}"),
        max_length=16,
        example="INV/26-27/0001",
        provenance=to_verify(
            CGST_RULE_46,
            "CGST Rules r.46(b), read 2026-12-09 on taxinformation.cbic.gov.in",
            "docs/product/GLOBAL_PLAN.md §4",
            what=(
                "Rule 46(b) as read on CBIC: at most 16 characters, alphabets, numerals, hyphen or "
                "dash and slash, unique for a financial year. A tax adviser confirms before the "
                "rule is enforced at finalisation."
            ),
        ),
    ),
)
