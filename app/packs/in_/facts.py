"""India: pack framework v2 facts (ADR 0230). Sources: docs/product/research/global/south-asia.md
(India rows) and GLOBAL_PLAN §5.3-5.4; each fact cites the primary source it was read on, or says
what is still to verify."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Final

from app.core.constants import TradeDirection
from app.packs.base import TRADE_RECORD_TYPES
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

_LUT_EXPORT_WINDOW = EvidenceRule(
    documents=("CUSTOMS_DEC",),
    deadline=Deadline(
        start=StartEvent.INVOICE_DATE,
        months=3,
        rule="Goods exported under LUT leave India within three months of the invoice date",
    ),
    provenance=to_verify(
        "CGST Rules r.96A(1)(a)",
        "docs/product/GLOBAL_PLAN.md §5.4",
        what=(
            "GLOBAL_PLAN §5.4 marks the Rule 96A wording unverified: confirm the period, what it "
            "is counted from and the evidence document."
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
        notes=("The IGST paid on exported goods is claimed back under the IGST refund programme.",),
        provenance=verified(RULE_46),
    ),
)

E_INVOICE: Final = (
    EInvoiceScheme(
        code="IRN",
        name="GST e-invoice (IRN)",
        issued_through="Invoice Registration Portal (IRP)",
        destinations=(Destination.DOMESTIC, Destination.ABROAD),
        reference_label="IRN",
        phases=(
            EInvoicePhase(
                starts=date(2023, 8, 1),
                scope=(
                    "Registered persons whose aggregate turnover exceeded ₹5 crore in any "
                    "preceding financial year from 2017-18: B2B supplies and exports"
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
        ),
        provenance=verified(
            "https://gstcouncil.gov.in/sites/default/files/2024-05/notfctn-13-central-tax-english-2020.pdf",
            "https://gstcouncil.gov.in/sites/default/files/2024-05/notfctn-70-central-tax-english-2020.pdf",
            "https://gstcouncil.gov.in/sites/default/files/2024-05/10ct_eng.pdf",
            "https://gstcouncil.gov.in/node/4365",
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
            "https://taxclue.in/blog/regulation-1-7-customs-audit-regulations-2018-auditee-records-selection-and-conduct-of-audit/",
            what=(
                "Secondary source only; read the regulations. The start of the period is not "
                "stated, so the end of the calendar year is assumed."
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
        notes=("Transhipment costs inside India are excluded (sixth proviso to r.10(2)).",),
        levies=(
            ImportLevy(
                code="BCD",
                name="Basic customs duty",
                base=(CUSTOMS_VALUE,),
                provenance=verified(
                    "https://chennaicustoms.gov.in/wp-content/uploads/2025/10/Faq.pdf"
                ),
            ),
            ImportLevy(
                code="SWS",
                name="Social Welfare Surcharge",
                base=("BCD",),
                rate=Decimal("10"),
                provenance=verified(
                    "https://chennaicustoms.gov.in/wp-content/uploads/2025/10/Faq.pdf"
                ),
            ),
            ImportLevy(
                code="IGST",
                name="Integrated GST on imports",
                base=(CUSTOMS_VALUE, "BCD", "SWS"),
                provenance=verified(
                    "https://chennaicustoms.gov.in/wp-content/uploads/2025/10/Faq.pdf"
                ),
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

CALENDAR: Final = (
    PackCalendar(
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="IN",
        provenance=to_verify(
            "https://pypi.org/project/holidays/",
            "docs/product/research/global/cross-cutting.md §G",
            what=(
                "The Saturday-Sunday weekend is assumed (the research lists only countries whose "
                "weekend differs); confirm against the official working week."
            ),
        ),
    ),
)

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
            code="DPDP_TRANSFERS",
            summary=(
                "Personal data may be transferred abroad unless the Central Government restricts "
                "transfers to a notified country; no country had been notified."
            ),
            legal_basis="Digital Personal Data Protection Act 2023 s.16; DPDP Rules 2025 r.15",
            provenance=to_verify(
                "https://sflc.in/sflc-ins-initial-comments-on-the-digital-personal-data-protection-rules-2025/",
                "https://www.barandbench.com/view-point/meity-notifies-final-digital-personal-data-protection-rules-2025",
                what="Secondary sources only: read s.16 and r.15 and check for notified countries.",
            ),
        ),
    ),
)

NUMBERING: Final = (
    NumberingRule(
        document="CI",
        rule="A consecutive serial number of at most 16 characters",
        max_length=16,
        provenance=to_verify(
            "CGST Rules r.46(b)",
            "docs/product/GLOBAL_PLAN.md §4",
            what="GLOBAL_PLAN §4 marks the 16-character limit unverified; read r.46(b) in full.",
        ),
    ),
)

# --- #498 e-invoice reference (proposal for the expert; the verified E_INVOICE row is not edited)
# TODO(verify): IRN is 64 hexadecimal characters: propose reference_pattern [0-9a-fA-F]{64} for IRN.
# FORM GST INV-01 field 1.1 IRN is "String (Length: 64)", generated by the IRP ("e-invoice is
# valid only when it has the IRN"); the IRN is the hash the IRP computes, and the official sample
# Irn is 64 lower-case hex characters. Still to verify: that INV-01 v1.1 is the current schema.
# Sources (read 2026-12-05): https://www.gstcouncil.gov.in/sites/default/files/2024-05/notfctn-60-central-tax-english-2020.pdf ;
# https://einvoice1.gst.gov.in/Documents/GST_eInvoiceSystemDetailedOverview.pdf ;
# https://einvoice1.gst.gov.in/Documents/SampleJson.json
# TODO(verify): SEZ supplies (SEZWP/SEZWOP) are in the IRN schema: INV-01 field 1.2 Supply_Type_Code
# lists SEZWP/SEZWOP ("To SEZ with/without Payment"), and EXPORT_LUT and EXPORT_IGST_PAID include
# Destination.SPECIAL_ZONE, but the IRN scheme's destinations are only DOMESTIC and ABROAD.
# Proposed: add SPECIAL_ZONE to the IRN destinations (or fold it into #346).
# Sources (read 2026-12-05): https://www.gstcouncil.gov.in/sites/default/files/2024-05/notfctn-60-central-tax-english-2020.pdf
# --- end #498
