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
IN_31: Final = "https://www.sars.gov.za/legal-intr-in-31-documentary-proof-required-for-the-zero-rating-of-goods-or-services/"
# Official proof (customs declaration and acquittal) and commercial proof (zero-rated tax invoice,
# contract or order, transport document for the mode, proof of payment).
EXPORT_PROOF: Final = ("CUSTOMS_DEC", "CI", "PO", "BL", "SWB", "AWB", "CMR", "PAYMENT_ADVICE")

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
            documents=EXPORT_PROOF,
            deadline=Deadline(
                start=StartEvent.EARLIER_OF_INVOICE_OR_PAYMENT,
                days=90,
                rule=(
                    "Goods exported within 90 days of the earlier of the invoice or payment, with "
                    "the documentary proof obtained within 90 days"
                ),
            ),
            consequence=(
                "Without the proof, output tax is accounted for; it can be reclaimed within "
                "5 years once the proof is obtained."
            ),
            provenance=verified(IN_30, IN_31),
        ),
        provenance=verified(IN_30, IN_31),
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
