"""South Africa: pack framework v2 facts (ADR 0230), verified ones only (Standard pack). Source:
docs/product/research/global/middle-east-africa.md (South Africa rows)."""

from __future__ import annotations

from typing import Final

from app.core.constants import TradeDirection
from app.packs.base import TRADE_RECORD_TYPES
from app.packs.facts import (
    Deadline,
    Destination,
    EvidenceRule,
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

IN_30: Final = "https://www.sars.gov.za/lapd-intr-in-2012-30-documentary-proof-movable-goods-consignment-address-export-country/"
# Official proof (customs declaration and acquittal) and commercial proof (zero-rated tax invoice,
# contract or order, transport document for the mode, proof of payment).
EXPORT_PROOF: Final = ("CUSTOMS_DEC", "CI", "PO", "BL", "SWB", "AWB", "CMR", "PAYMENT_ADVICE")
# --- #524 the verified proof-of-export rule, re-read on the primary texts (owner decision on #499)
EVIDENCE_READ: Final = "2026-12-05"
IN_30_PDF: Final = (
    "https://www.sars.gov.za/wp-content/uploads/Legal/Notes/"
    "LAPD-IntR-IN-2012-30-Documentary-Proof-Movable-Goods-Consignment-Address-Export-Country.pdf"
)
IN_30_PDF_READ: Final = (
    "SARS Interpretation Note 30 (Issue 3, 5 May 2014) Preamble, paras 5.1, 6.3 and 7(a)-(d), "
    f"read {EVIDENCE_READ}"
)
IN_31_PDF: Final = (
    "https://www.sars.gov.za/wp-content/uploads/Legal/Notes/"
    "Legal-IntR-IN-31-Documentary-proof-required-for-the-zero-rating-of-goods-or-services.pdf"
)
IN_31_PDF_READ: Final = (
    "SARS Interpretation Note 31 (Issue 5, 17 July 2026) glossary (sea and airfreight transport "
    f"documents), read {EVIDENCE_READ}"
)
# IN 30 para 6.3: per mode, ALL of the zero-rated tax invoice, the order or contract, the customs
# documentation and proof of payment ...
EXPORT_PROOF_ALL: Final = ("CUSTOMS_DEC", "CI", "PO", "PAYMENT_ADVICE")
# ... and the one transport document of the mode used: sea, the sea freight transport document (IN 31
# glossary: "includes - a bill of lading; a waybill etc."); air, the airfreight transport document
# ("includes an air waybill"); road, a road manifest or the cartage contractor's document (CMR).
EXPORT_PROOF_TRANSPORT: Final = ("BL", "SWB", "AWB", "CMR")
# --- end #524

# --- #159 ZA identity: sources, each read on the access date
ACCESSED: Final = "2026-12-04"
# Tax Administration Act 28 of 2011 as gazetted (GG 35491, 4 July 2012), ss.29-32.
TAA: Final = "https://www.gov.za/sites/default/files/gcis_document/201409/a282011.pdf"
TAA_READ: Final = f"Tax Administration Act 28 of 2011 ss.29-32 (gazetted text), accessed {ACCESSED}"
SARS_RECORDS: Final = "https://www.sars.gov.za/businesses-and-employers/record-keeping/"
SARS_RECORDS_READ: Final = f"SARS record keeping page (Tax Administration Act), accessed {ACCESSED}"
# SARS guide "Recordkeeping - Imported and Exported Goods" (CE10, s.101 of the Customs and Excise
# Act): records kept 5 years from importation or exportation, within the Republic.
CUSTOMS_RECORDS: Final = (
    "https://www.sars.gov.za/legal-pub-guide-ce10-recordkeeping-imported-and-exported-goods"
)
CUSTOMS_RECORDS_READ: Final = (
    f"SARS guide Recordkeeping - Imported and Exported Goods (s.101), accessed {ACCESSED}"
)
# Protection of Personal Information Act 4 of 2013 as gazetted (GG 37067, 26 November 2013).
POPIA: Final = (
    "https://www.gov.za/sites/default/files/gcis_document/201409/"
    "3706726-11act4of2013protectionofpersonalinforcorrect.pdf"
)
POPIA_READ: Final = f"POPIA ss.57 and 72 (gazetted text), accessed {ACCESSED}"
HOLIDAYS_GOV: Final = "https://www.gov.za/about-sa/public-holidays"
HOLIDAYS_GOV_READ: Final = (
    f"gov.za public holidays 2026-2027 and the Public Holidays Act Sunday rule, accessed {ACCESSED}"
)
HOLIDAYS_LIB: Final = "https://holidays.readthedocs.io/en/latest/"
HOLIDAYS_LIB_READ: Final = f"python-holidays supported countries (ZA), accessed {ACCESSED}"

# Tax records: every trade record type (s.29(1): records that let SARS check compliance).
TAX_RECORD_TYPES: Final = tuple(sorted(TRADE_RECORD_TYPES))
# The records the SARS guide lists for imported goods: bills of entry, transport documents,
# supplier invoices, packing lists, payment advices, the contract of purchase and sale.
CUSTOMS_IMPORT_RECORD_TYPES: Final = (
    "CUSTOMS_DEC", "BL", "SWB", "AWB", "CMR", "CI", "PL", "PAYMENT_ADVICE", "PO",
)  # fmt: skip
# For exported goods: export bills of entry, invoices, transport documents.
CUSTOMS_EXPORT_RECORD_TYPES: Final = ("CUSTOMS_DEC", "CI", "BL", "SWB", "AWB", "CMR")
# Every record type a ZA retention row keeps: workspace deletion keeps them all.
RETAINED_RECORD_TYPES: Final = frozenset(
    (*TAX_RECORD_TYPES, *CUSTOMS_IMPORT_RECORD_TYPES, *CUSTOMS_EXPORT_RECORD_TYPES, *EXPORT_PROOF)
)
# --- end #159

TAX_TREATMENTS: Final = (
    TaxTreatment(
        code="EXPORT_ZERO_RATED",
        name="Direct export, zero-rated",
        applies_when="Goods the vendor consigns or delivers to the recipient at an address in an "
        "export country",
        legal_basis="VAT Act s.11(1)(a); SARS Interpretation Notes 30 and 31",
        destinations=(Destination.ABROAD,),
        effect=TaxEffect.ZERO_RATED,
        evidence=EvidenceRule(
            documents=EXPORT_PROOF_ALL,
            any_of=tuple((code,) for code in EXPORT_PROOF_TRANSPORT),
            deadline=Deadline(
                start=StartEvent.EARLIER_OF_INVOICE_OR_PAYMENT,
                days=180,
                rule=(
                    "Goods exported within 90 days of the earlier of the invoice or payment "
                    "(IN 30 para 5.1), and the documentary proof obtained within a further 90 days "
                    "from that export deadline (para 7(a)); proof of payment may come later under a "
                    "written contract allowing longer payment terms (para 7(d))"
                ),
            ),
            consequence=(
                "Without the proof, output tax is accounted for; it can be reclaimed within "
                "5 years once the proof is obtained."
            ),
            provenance=verified(IN_30_PDF, IN_30_PDF_READ, IN_31_PDF, IN_31_PDF_READ),
        ),
        notes=(
            "Road exports are proved by the road manifest or the cartage contractor's document "
            "with the proof of delivery, rail exports by the rail consignment note (IN 30 para "
            "6.3); of these only the CMR has a document code here.",
            "The customs documentation is the export and the acquittal documentation under the "
            "Customs and Excise Act (IN 30 Preamble).",
        ),
        provenance=verified(IN_30_PDF, IN_30_PDF_READ, IN_31_PDF, IN_31_PDF_READ),
    ),
)

RETENTION: Final = (
    RetentionRule(
        code="EXPORT_PROOF",
        name="Documentary proof of export",
        years=5,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        legal_basis="VAT Act s.55 read with Tax Administration Act s.29",
        document_types=EXPORT_PROOF,
        provenance=to_verify(
            IN_30,
            what=(
                "The 5 years are verified; their start is not stated in the research, so the end "
                "of the calendar year is assumed."
            ),
        ),
    ),
    # --- #159 ZA identity: general tax and customs records
    RetentionRule(
        code="TAX_RECORDS",
        name="Records, books of account and documents kept under a tax Act",
        years=5,
        # The Act counts from the date the return for the tax period was submitted; `StartEvent`
        # has no "return submitted", so the row counts from the return's filing deadline, never
        # earlier for a return filed on time (a late return keeps its records longer).
        start=StartEvent.FILING_DEADLINE,
        legal_basis="Tax Administration Act 28 of 2011 s.29(3)(a), read with s.32",
        document_types=TAX_RECORD_TYPES,
        notes=(
            "The Act keeps them 5 years from the date the return for the tax period was "
            "submitted; EximFlow counts from that return's filing deadline.",
            "Where no return is due, 5 years from the end of the tax period (s.29(3)(b)).",
            "Records relevant to an audit, an investigation, an objection or an appeal are kept "
            "until it is concluded or the assessment or decision is final (s.32).",
        ),
        provenance=to_verify(
            TAA,
            TAA_READ,
            SARS_RECORDS,
            SARS_RECORDS_READ,
            what=(
                "Tax adviser, South Africa: confirm on the current consolidated text that "
                "s.29(3)(a) still keeps records 5 years from the submission of the return, that "
                "counting from the return's filing deadline (the start this row uses) is never "
                "earlier for a return filed on time, and that the trade record types (invoices, "
                "customs, transport, payment and origin documents) are records s.29(1) covers."
            ),
        ),
    ),
    RetentionRule(
        code="CUSTOMS_IMPORT_RECORDS",
        name="Books, accounts and documents of imported goods",
        years=5,
        start=StartEvent.IMPORT_ENTRY,
        legal_basis="Customs and Excise Act 91 of 1964 s.101 and its rules",
        document_types=CUSTOMS_IMPORT_RECORD_TYPES,
        direction=TradeDirection.IMPORT,
        notes=(
            "Goods stored in a customs and excise warehouse: 5 years after they are cleared "
            "under s.20(4) and delivered or exported.",
        ),
        provenance=to_verify(
            CUSTOMS_RECORDS,
            CUSTOMS_RECORDS_READ,
            what=(
                "Customs broker, South Africa: confirm on the rules to s.101 (SARS guide CE10 "
                "has no binding legal effect) that import records are kept at least 5 years "
                "from the date of importation, that the date of entry is that start, and the "
                "warehouse and rebate-store extensions."
            ),
        ),
    ),
    RetentionRule(
        code="CUSTOMS_EXPORT_RECORDS",
        name="Books, accounts and documents of exported goods",
        years=5,
        start=StartEvent.EXPORT,
        legal_basis="Customs and Excise Act 91 of 1964 s.101 and its rules",
        document_types=CUSTOMS_EXPORT_RECORD_TYPES,
        direction=TradeDirection.EXPORT,
        provenance=to_verify(
            CUSTOMS_RECORDS,
            CUSTOMS_RECORDS_READ,
            what=(
                "Customs broker, South Africa: confirm on the rules to s.101 (SARS guide CE10 "
                "has no binding legal effect) that export records are kept at least 5 years "
                "from the date of exportation, the start this row uses."
            ),
        ),
    ),
    # --- end #159
)

# --- #159 ZA identity: calendar
CALENDAR: Final = (
    PackCalendar(
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="ZA",
        notes=(
            "When a public holiday falls on a Sunday, the Monday after it is a public holiday "
            "(Public Holidays Act 36 of 1994).",
            "Election days are declared public holidays one at a time.",
        ),
        provenance=to_verify(
            HOLIDAYS_GOV,
            HOLIDAYS_GOV_READ,
            HOLIDAYS_LIB,
            HOLIDAYS_LIB_READ,
            what=(
                "Customs broker, South Africa: confirm that SARS customs, ports and banks work "
                "Monday to Friday (a Saturday-Sunday weekend), and that python-holidays' ZA list "
                "matches the public holidays gov.za publishes, including the Sunday-to-Monday "
                "rule of the Public Holidays Act and election days declared each time."
            ),
        ),
    ),
)
# --- end #159

RESIDENCY: Final = Residency(
    suggested_cells=("eu-1",),
    # --- #159 ZA identity: residency rules
    rules=(
        ResidencyRule(
            code="RECORDS_IN_REPUBLIC",
            summary=(
                "Customs records are kept in the Republic, on the premises where the business is "
                "conducted, unless the Controller authorises otherwise; tax records kept "
                "electronically outside South Africa need SARS's authorisation."
            ),
            legal_basis=(
                "Customs and Excise Act 91 of 1964 s.101; Tax Administration Act 28 of 2011 "
                "s.30 and the electronic record-keeping rules"
            ),
            records_in_country=True,
            authorisation=(
                "Ask the Controller (customs) and a senior SARS official (tax, s.30(2)) to "
                "authorise keeping the records, or electronic copies of them, outside South "
                "Africa."
            ),
            provenance=to_verify(
                CUSTOMS_RECORDS,
                CUSTOMS_RECORDS_READ,
                SARS_RECORDS,
                SARS_RECORDS_READ,
                TAA,
                TAA_READ,
                what=(
                    "Lawyer, South Africa: confirm whether records a South African tenant keeps "
                    "in EximFlow's eu-1 cell need the Controller's authorisation (customs, s.101) "
                    "or a senior SARS official's (tax, s.30(2) and the electronic record-keeping "
                    "rules), and whether keeping the originals in the Republic is enough."
                ),
            ),
        ),
        ResidencyRule(
            code="POPIA_TRANSFERS",
            summary=(
                "Personal information may go to a third party in a foreign country only if the "
                "recipient is bound by a law, binding corporate rules or a binding agreement "
                "giving an adequate level of protection, the data subject consents, the transfer "
                "is necessary for a contract with or in the interest of the data subject, or it "
                "is for the data subject's benefit and consent can't reasonably be obtained."
            ),
            legal_basis="Protection of Personal Information Act 4 of 2013 s.72; s.57(1)(d)",
            tenant_duty=(
                "As responsible party, make sure one of the s.72(1) grounds applies before "
                "personal information leaves South Africa, and get the Information Regulator's "
                "prior authorisation before sending special personal information or children's "
                "personal information to a country without adequate protection."
            ),
            provenance=to_verify(
                POPIA,
                POPIA_READ,
                what=(
                    "Lawyer, South Africa: confirm that hosting a South African tenant in the "
                    "eu-1 cell is a transfer under s.72 that the EU's data protection law and a "
                    "binding agreement cover, whether the Information Regulator has published "
                    "guidance or regulations on s.72 since the Act, and when s.57(1)(d) prior "
                    "authorisation applies."
                ),
            ),
        ),
    ),
    # --- end #159
)

# --- #166 ZA customs: customs value and import levies
from decimal import Decimal  # noqa: E402

from app.packs.facts import (  # noqa: E402
    CUSTOMS_VALUE,
    CustomsValueRule,
    ImportLevy,
    ValueBasis,
)

CUSTOMS_ACCESSED: Final = "2026-12-05"
# SARS SC-CR-A-03 Valuation of Imports, external policy, revision 5 (effective 11 December 2025):
# "South Africa uses the FOB price as the basis for valuation", the FOB point being the port or
# place of export in the country of exportation (Customs and Excise Act ss.65-67).
VALUATION_POLICY: Final = (
    "https://www.sars.gov.za/wp-content/uploads/Ops/Policies/"
    "SC-CR-A-03-Valuation-of-Imports-External-Policy.pdf"
)
VALUATION_POLICY_READ: Final = (
    "SARS SC-CR-A-03 Valuation of Imports external policy rev 5 (effective 11 December 2025), "
    f"identifying the FOB point for valuation, accessed {CUSTOMS_ACCESSED}"
)
# SARS guide CE-G06 (31 August 2022) §5.1: ATV = (customs value + 10 %) + non-rebated duties,
# VAT = ATV x 15 %; no uplift for goods originating in and imported from BELN (s.13(2)(b)).
IMPORT_VAT_GUIDE: Final = (
    "https://www.sars.gov.za/wp-content/uploads/Ops/Guides/"
    "Legal-CE-G06-Value-added-tax-levied-on-the-importation-of-goods-into-South-Africa.pdf"
)
IMPORT_VAT_GUIDE_READ: Final = (
    "SARS guide CE-G06 Value-Added Tax levied on the importation of goods into South Africa "
    f"(31 August 2022) §§3, 5.1, accessed {CUSTOMS_ACCESSED}"
)
IMPORT_VAT_FAQ: Final = "https://www.sars.gov.za/faq/faq-how-is-vat-calculated-on-imported-goods/"
IMPORT_VAT_FAQ_READ: Final = (
    f"SARS FAQ How is VAT calculated on imported goods (ATV and the BLNS rule), accessed "
    f"{CUSTOMS_ACCESSED}"
)
# The standard rate is "currently 15%"; the increase to 15.5 % announced for 1 May 2025 was
# reversed.
VAT_RATE: Final = "https://www.sars.gov.za/types-of-tax/value-added-tax/"
VAT_RATE_READ: Final = (
    f"SARS Value-Added Tax page (standard rate currently 15%; the 2025 increase reversed), "
    f"accessed {CUSTOMS_ACCESSED}"
)
# Customs and Excise Act Schedule 1 Part 1 as consolidated by SARS (dated 2026-11-13): the rates
# of customs duty per tariff line (general and trade agreement columns).
SCHEDULE_1: Final = (
    "https://www.sars.gov.za/legal-lprim-ce-sch1p1chpt1-to-99-schedule-no-1-part-1-chapters-1-to-99"
)
SCHEDULE_1_READ: Final = (
    f"Customs and Excise Act Schedule 1 Part 1 (SARS consolidation dated 2026-11-13), accessed "
    f"{CUSTOMS_ACCESSED}"
)
CUSTOMS_DUTY: Final = "CUSTOMS_DUTY"
# Botswana, Lesotho, Namibia and Eswatini (BELN): VAT Act s.13(2)(b).
BELN: Final = ("BW", "LS", "NA", "SZ")

CUSTOMS_VALUE_RULES: Final = (
    CustomsValueRule(
        basis=ValueBasis.FOB,
        description=(
            "Transaction value at the FOB point: the price paid or payable with the costs of "
            "bringing the goods on board at the port or place of export in the country of "
            "exportation; transport and insurance from there to South Africa are left out"
        ),
        legal_basis=(
            "Customs and Excise Act 91 of 1964 ss.65-67 (value for customs duty purposes); "
            "Value-Added Tax Act 89 of 1991 ss.7(1)(b) and 13(2) (VAT on importation)"
        ),
        levies=(
            ImportLevy(
                code=CUSTOMS_DUTY,
                name="Customs duty (Schedule 1 Part 1)",
                base=(CUSTOMS_VALUE,),
                provenance=to_verify(
                    SCHEDULE_1,
                    SCHEDULE_1_READ,
                    VALUATION_POLICY,
                    VALUATION_POLICY_READ,
                    what=(
                        "Customs broker, South Africa: confirm customs duty is charged at the "
                        "tariff line's rate in Schedule 1 Part 1 (the general column or a trade "
                        "agreement column) on the FOB customs value of ss.65-67, and which other "
                        "duties (Schedule 1 Parts 2 and 3: excise, ad valorem, anti-dumping) are "
                        "also part of the added tax value."
                    ),
                ),
            ),
            ImportLevy(
                code="IMPORT_VAT",
                name="VAT on imports",
                base=(CUSTOMS_VALUE, CUSTOMS_DUTY),
                rate=Decimal(15),
                base_uplift=Decimal(10),
                uplift_exempt_origins=BELN,
                uplift_exempt_when="origin_and_export",
                provenance=to_verify(
                    IMPORT_VAT_GUIDE,
                    IMPORT_VAT_GUIDE_READ,
                    IMPORT_VAT_FAQ,
                    IMPORT_VAT_FAQ_READ,
                    VAT_RATE,
                    VAT_RATE_READ,
                    what=(
                        "Tax adviser, South Africa: confirm on the current VAT Act that import "
                        "VAT is 15% of the added tax value, the customs value plus 10% of it plus "
                        "the non-rebated duties levied (s.13(2)(a)), and that the 10% is left out "
                        "only for goods originating in Botswana, Lesotho, Namibia or Eswatini and "
                        "imported from one of them (s.13(2)(b))."
                    ),
                ),
            ),
        ),
        notes=(
            "Import VAT is charged on the added tax value (ATV): the customs value, plus 10% of "
            "it, plus the duties levied on the goods (VAT Act s.13(2)(a)).",
            "Goods originating in Botswana, Lesotho, Namibia or Eswatini and imported from one of "
            "them get no 10% uplift; goods from elsewhere imported through those countries do.",
            "Only customs duty is computed into the ATV here: other duties levied on the goods "
            "(excise, ad valorem, anti-dumping) also belong in it; check them with your customs "
            "broker.",
        ),
        provenance=to_verify(
            VALUATION_POLICY,
            VALUATION_POLICY_READ,
            IMPORT_VAT_GUIDE,
            IMPORT_VAT_GUIDE_READ,
            what=(
                "Customs broker, South Africa: confirm the customs value of imports is the FOB "
                "transaction value at the port or place of export in the country of exportation "
                "(ss.65-67 and SC-CR-A-03), and that the ATV of VAT Act s.13(2) is computed on it."
            ),
        ),
    ),
)
# --- end #166

# --- #521 proof-of-export findings (verify notes)
# Two findings on the verified EXPORT_ZERO_RATED evidence rule, for the owner's decision on #499.
# The rule itself is left as it is. Sources, read 2026-12-05: SARS Interpretation Note 30 (Issue 3,
# 5 May 2014), https://www.sars.gov.za/wp-content/uploads/Legal/Notes/
# LAPD-IntR-IN-2012-30-Documentary-Proof-Movable-Goods-Consignment-Address-Export-Country.pdf ;
# SARS Interpretation Note 31 (Issue 5, 17 July 2026), https://www.sars.gov.za/wp-content/uploads/
# Legal/Notes/Legal-IntR-IN-31-Documentary-proof-required-for-the-zero-rating-of-goods-or-services.pdf
#
# (a) TODO(verify): the ZA export proof needs one transport document for the mode, not all four.
#     IN 30 para 6.3 asks, per mode, for the zero-rated tax invoice, the recipient's order or
#     contract, proof the vendor paid the transport costs, the customs documentation and proof of
#     payment, plus the transport document for that mode: sea, the sea freight transport document
#     (IN 31 glossary: "includes - a bill of lading; a waybill etc."); air, the airfreight transport
#     document ("includes an air waybill"); road, the proof of delivery plus either the document
#     showing the cartage contractor took possession or the road manifest; rail, the rail
#     consignment note, or the consignment note and wagon label, or the container terminal or
#     freight transit order. EXPORT_PROOF lists BL, SWB, AWB and CMR as "all of", so the task never
#     closes. Proposed grouping under #511's any_of:
#     documents=("CUSTOMS_DEC", "CI", "PO", "PAYMENT_ADVICE"),
#     any_of=(("BL",), ("SWB",), ("AWB",), ("CMR",)).
#     Proof of payment can come later (para 7(d)): not needed within the window under a written
#     contract for payment after more than 90 days and up to 6 months; up to 12 months with the
#     approval of a dealer authorised by the SARB; longer with the SARB's approval. The road and
#     rail routes name manifests and consignment notes, of which only CMR has a document code.
#     Proof that the vendor paid the transport costs is not in EXPORT_PROOF; whether a freight
#     invoice (FREIGHT_INV) with its payment is that proof is for the expert.
# (b) TODO(verify): the ZA export proof window is 90 days after the 90-day export deadline.
#     IN 30 para 5.1 is the export window: "within 90 days from the earlier of the time an invoice
#     is issued ... or the time any payment of consideration is received". Para 7(a) then gives
#     "a period of 90 days calculated from the date the movable goods are required to be
#     exported" to obtain the documents, so the proof is due days=180 from
#     EARLIER_OF_INVOICE_OR_PAYMENT, not the 90 the rule counts. Late documents: output tax is due
#     (para 7(b)) and can be adjusted back within five years (para 7(c)).
# --- end #521
