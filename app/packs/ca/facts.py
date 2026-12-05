"""Canada: pack framework v2 facts (ADR 0230), verified ones only (Standard pack). Source:
docs/product/research/global/americas.md (Canada rows)."""

from __future__ import annotations

from decimal import Decimal
from typing import Final

from app.core.constants import TradeDirection
from app.packs.base import TRADE_RECORD_TYPES
from app.packs.facts import (
    CUSTOMS_VALUE,
    AdvanceFiling,
    CustomsValueRule,
    DeadlineEvent,
    Destination,
    DocumentLanguageRule,
    EvidenceRule,
    FilingDeadline,
    FilingParty,
    HolidaySource,
    ImportLevy,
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

D17_1_21: Final = "https://www.cbsa-asfc.gc.ca/publications/dm-md/d17/d17-1-21-eng.html"
CRA_RECORDS: Final = "https://www.canada.ca/en/revenue-agency/services/tax/businesses/topics/keeping-records/where-keep-your-records-long-request-permission-destroy-them-early.html"
D20_1_1: Final = "https://www.cbsa-asfc.gc.ca/publications/dm-md/d20/d20-1-1-eng.html"
TRADE_RECORDS: Final = tuple(sorted(TRADE_RECORD_TYPES))

# Proof of export for EXPORT_ZERO_RATED (#517). Excise Tax Act Sch. VI Part V ss.1 and 12 (current
# to 2026-11-12) and CRA GST/HST Memorandum 4.5.2 (August 2014) paras 4, 9, 16 and 21; read
# 2026-12-05 (canada.ca refuses curl; the memorandum was read through a fetch tool).
ETA_SCH_VI_PART_V: Final = (
    "https://laws-lois.justice.gc.ca/eng/acts/E-15/page-140.html (Excise Tax Act Sch. VI Part V "
    "ss.1(b), 1(e) and 12, current to 2026-11-12, read 2026-12-05)"
)
MEMO_4_5_2: Final = (
    "https://www.canada.ca/en/revenue-agency/services/forms-publications/publications/4-5-2/"
    "exports-tangible-personal-property.html (GST/HST Memorandum 4.5.2, August 2014, paras 4, 9, "
    "16 and 21, read 2026-12-05)"
)
# TODO(verify): the CA proof of export for s.12 is the evidence of s.1. Memorandum 4.5.2 para 21
# (heading "Evidence of export", under the supplier-ships section, s.12) says the supplier's
# evidence "parallels the evidence required under section 1" (paras 15 to 17), but no s.12 text
# was found that asks for evidence; para 16 lists the invoice or contract and a transport document,
# para 21 a courier or postal receipt.
# TODO(verify): the CA consequence of missing proof of export is that the zero rate fails. Para 4
# says "all the conditions of the provision must be met"; no text states what happens without the
# evidence, so the rule's consequence stays empty.
_EXPORT_EVIDENCE: Final = EvidenceRule(
    documents=("CI",),
    any_of=(("BL",), ("SWB",), ("AWB",), ("CMR",)),
    deadline=None,
    consequence=None,
    provenance=to_verify(
        ETA_SCH_VI_PART_V,
        MEMO_4_5_2,
        what=(
            "Tax adviser, Canada: confirm that for a supplier-shipped export (s.12) CRA accepts "
            "the evidence of Memorandum 4.5.2 paras 15-17, which explain s.1 (para 21 says s.12 "
            "evidence parallels them): the sales invoice or contract identifying the property and "
            "the recipient, plus one transport document (bill of lading, sea waybill, air waybill "
            "or road consignment note; para 21: a courier or postal receipt). Confirm that no "
            "fixed deadline applies (para 9: 'will depend on the facts of each situation') and "
            "state the consequence of missing evidence, which no text read states (inferred: the "
            "zero rate fails, para 4). The CERS export report (CUSTOMS_DEC) is required only for "
            "some exports (#134) and is not in this rule."
        ),
    ),
)

TAX_TREATMENTS: Final = (
    TaxTreatment(
        code="EXPORT_ZERO_RATED",
        name="Export, zero-rated",
        applies_when=(
            "Tangible personal property the supplier ships to a destination outside Canada "
            "specified in the contract for carriage"
        ),
        legal_basis="Excise Tax Act Schedule VI Part V s.12",
        destinations=(Destination.ABROAD,),
        effect=TaxEffect.ZERO_RATED,
        evidence=_EXPORT_EVIDENCE,
        notes=(
            "A supply to a non-consumer who exports the goods is zero-rated under s.1 when its "
            "conditions are met, including evidence of the exportation satisfactory to the "
            "Minister.",
        ),
        provenance=verified("https://laws-lois.justice.gc.ca/eng/acts/E-15/page-122.html"),
    ),
)

RETENTION: Final = (
    RetentionRule(
        code="IMPORT_RECORDS",
        name="Import records",
        years=6,
        start=StartEvent.IMPORT_ENTRY,
        direction=TradeDirection.IMPORT,
        legal_basis="CBSA Memorandum D17-1-21: six years following the importation",
        document_types=TRADE_RECORDS,
        provenance=verified(D17_1_21),
    ),
    RetentionRule(
        code="TAX_RECORDS",
        name="Tax and GST/HST books and records",
        years=6,
        start=StartEvent.END_OF_TAX_YEAR,
        legal_basis="Canada Revenue Agency: six years from the end of the last tax year they "
        "relate to",
        document_types=TRADE_RECORDS,
        provenance=verified(CRA_RECORDS),
    ),
)

ADVANCE_FILINGS: Final = (
    AdvanceFiling(
        code="ACI_EMANIFEST",
        name="Advance commercial information (eManifest)",
        direction=TradeDirection.IMPORT,
        filed_by=(FilingParty.CARRIER, FilingParty.HOUSE_FILER),
        deadlines=(
            FilingDeadline(
                mode=TransportMode.AIR,
                event=DeadlineEvent.ARRIVAL,
                hours_before=4,
                rule="4 hours before arrival",
            ),
            FilingDeadline(
                mode=TransportMode.AIR,
                variant="short_haul",
                condition="Flights of less than 4 hours",
                event=DeadlineEvent.DEPARTURE,
                hours_before=0,
                rule="At departure",
            ),
            FilingDeadline(
                mode=TransportMode.ROAD,
                event=DeadlineEvent.ARRIVAL,
                hours_before=1,
                rule="1 hour before arrival",
            ),
            FilingDeadline(
                mode=TransportMode.RAIL,
                event=DeadlineEvent.ARRIVAL,
                hours_before=2,
                rule="2 hours before arrival",
            ),
        ),
        notes=(
            "Marine: 24 to 96 hours before arrival or loading, depending on the cargo and its "
            "origin (CBSA D3-5-1).",
            "House bills follow the same time limits by mode.",
        ),
        provenance=verified("https://www.cbsa-asfc.gc.ca/prog/aci-manif-ipec/req-exig-eng.html"),
    ),
    AdvanceFiling(
        code="CERS",
        name="Export declaration (CERS)",
        direction=TradeDirection.EXPORT,
        filed_by=(FilingParty.EXPORTER, FilingParty.REPRESENTATIVE),
        system="CERS",
        deadlines=(
            FilingDeadline(
                mode=TransportMode.SEA,
                event=DeadlineEvent.LOADING,
                hours_before=48,
                rule="At least 48 hours before loading",
            ),
            FilingDeadline(
                mode=TransportMode.AIR,
                event=DeadlineEvent.LOADING,
                hours_before=2,
                rule="At least 2 hours before loading",
            ),
            FilingDeadline(
                mode=TransportMode.RAIL,
                event=DeadlineEvent.LOADING,
                hours_before=2,
                rule="At least 2 hours before the railcar is assembled",
            ),
            FilingDeadline(
                mode=TransportMode.POST,
                event=DeadlineEvent.HANDOVER,
                hours_before=2,
                rule="At least 2 hours before delivery to the post office",
            ),
            FilingDeadline(
                mode=TransportMode.ROAD,
                event=DeadlineEvent.EXPORT,
                hours_before=0,
                rule="Immediately before export",
            ),
            FilingDeadline(
                mode=TransportMode.ANY,
                event=DeadlineEvent.EXPORT,
                hours_before=0,
                rule="Immediately before export (other modes)",
            ),
        ),
        notes=(
            "Non-restricted commercial goods under CAD 2,000, and non-restricted goods for "
            "consumption in the US at any value, need no declaration (NDR exemption codes).",
            "The exporter may have a service provider file but stays liable.",
        ),
        provenance=verified(D20_1_1),
    ),
)

RESIDENCY: Final = Residency(
    suggested_cells=("ca-1", "us-1"),
    rules=(
        ResidencyRule(
            code="CBSA_RECORDS_IN_CANADA",
            summary=(
                "Import records are kept in Canada unless the CBSA authorises otherwise; records "
                "only accessed electronically from the US or Mexico are not records in Canada."
            ),
            legal_basis="CBSA Memorandum D17-1-21",
            records_in_country=True,
            authorisation="Ask the CBSA for authorisation (form BSF900, through CARM).",
            provenance=verified(D17_1_21),
        ),
        ResidencyRule(
            code="CRA_RECORDS_IN_CANADA",
            summary=(
                "Tax and GST/HST records are kept at the place of business in Canada; the CRA may "
                "permit electronic records to be kept outside Canada."
            ),
            legal_basis="Canada Revenue Agency guidance on keeping records",
            records_in_country=True,
            authorisation="Ask the CRA for permission to keep electronic records outside Canada.",
            provenance=verified(CRA_RECORDS),
        ),
    ),
)

# --- #129 Canada identity: calendar and document languages
# Canada Labour Code general holidays for federally regulated employers; read 2026-12-04.
FEDERAL_HOLIDAYS: Final = (
    "https://www.canada.ca/en/services/jobs/workplace/federal-labour-standards/"
    "vacations-holidays.html (read 2026-12-04)"
)

CALENDAR: Final = (
    PackCalendar(
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="CA",
        notes=(
            "With no province, only the holidays observed across Canada apply (New Year's Day, "
            "Good Friday, Canada Day, Labour Day, Christmas Day).",
            "Federally regulated employers give ten general holidays under the Canada Labour "
            "Code; each province and territory sets its own list, so a workspace's province "
            "adds its holidays once it is known.",
        ),
        provenance=to_verify(
            FEDERAL_HOLIDAYS,
            what=(
                "Customs broker (Canada): confirm Saturday and Sunday are the weekend for CBSA "
                "and bank deadlines, and that the holidays observed across Canada are the right "
                "default when the province is not known."
            ),
        ),
    ),
)

# No federal rule found that binds the language of B2B trade documents: the Official Languages
# Act binds federal institutions and the Consumer Packaging and Labelling Act binds consumer
# product labels, not invoices or packing lists. So the pack states nothing.
# TODO(verify): Quebec's Charter of the French Language s.57 has invoices drawn up in French;
# the primary text (legisquebec.gouv.qc.ca) could not be read, and a rule for one province
# needs a subdivision the language rules don't carry yet.
DOCUMENT_LANGUAGES: Final[tuple[DocumentLanguageRule, ...]] = ()
# --- end #129

# --- #134 Canadian customs: customs value and import levies
# Value for duty (Customs Act ss.47-48), GST on imports (Excise Tax Act ss.212, 215) and the CAD's
# value for tax (D17-1-10 field 91); read 2026-12-04. To verify: none signed off by a broker yet.
CUSTOMS_ACT_VALUATION: Final = (
    "https://laws-lois.justice.gc.ca/eng/acts/C-52.6/page-8.html (Customs Act ss.47-48, "
    "read 2026-12-04)"
)
ETA_212: Final = (
    "https://laws-lois.justice.gc.ca/eng/acts/E-15/section-212.html (Excise Tax Act s.212, "
    "read 2026-12-04)"
)
ETA_215: Final = (
    "https://laws-lois.justice.gc.ca/eng/acts/E-15/section-215.html (Excise Tax Act s.215, "
    "read 2026-12-04)"
)
D17_1_10: Final = (
    "https://www.cbsa-asfc.gc.ca/publications/dm-md/d17/d17-1-10-eng.html (Memorandum D17-1-10, "
    "fields 49, 91 and 93, read 2026-12-04)"
)
_BROKER = "Customs broker (Canada): "

CUSTOMS_VALUE_RULES: Final = (
    CustomsValueRule(
        basis=ValueBasis.FOB,
        description=(
            "Transaction value: the price paid or payable for goods sold for export to Canada, "
            "less the transport, loading, unloading, handling and insurance costs from the place "
            "in the country of export from which the goods are shipped directly to Canada"
        ),
        legal_basis="Customs Act ss.47-48 (s.48(5)(b) for the transport and insurance costs)",
        levies=(
            ImportLevy(
                code="DUTY",
                name="Customs duty (Customs Tariff)",
                base=(CUSTOMS_VALUE,),
                provenance=to_verify(
                    D17_1_10,
                    what=_BROKER + "customs duty is the value for duty times the tariff item's "
                    "rate, or the quantity times a specific rate.",
                ),
            ),
            ImportLevy(
                code="SIMA",
                name="Anti-dumping and countervailing duty (SIMA), when assessed",
                base=(CUSTOMS_VALUE,),
                provenance=to_verify(
                    ETA_215,
                    D17_1_10,
                    what=_BROKER + "duties under the Special Import Measures Act are part of "
                    "the GST base when they are assessed.",
                ),
            ),
            ImportLevy(
                code="EXCISE",
                name="Excise duty (Excise Act, 2001), when the goods are subject to it",
                base=(CUSTOMS_VALUE,),
                provenance=to_verify(
                    ETA_215,
                    D17_1_10,
                    what=_BROKER + "excise duty on imported goods is part of the GST base; its "
                    "rate is the goods' own (often per quantity).",
                ),
            ),
            ImportLevy(
                code="EXCISE_TAX",
                name="Excise tax (Excise Tax Act), when the goods are subject to it",
                base=(CUSTOMS_VALUE,),
                provenance=to_verify(
                    ETA_215,
                    D17_1_10,
                    what=_BROKER + "excise tax under the Excise Tax Act is part of the GST base; "
                    "its rate is the goods' own.",
                ),
            ),
            ImportLevy(
                code="GST",
                name="GST on imported goods",
                base=(CUSTOMS_VALUE, "DUTY", "SIMA", "EXCISE", "EXCISE_TAX"),
                rate=Decimal("5"),
                provenance=to_verify(
                    ETA_212,
                    ETA_215,
                    D17_1_10,
                    what=_BROKER + "GST is 5% of the value for tax: the value for duty plus "
                    "customs, anti-dumping and excise duties and excise tax.",
                ),
            ),
        ),
        notes=(
            "The value for duty is in Canadian dollars (the value times the exchange rate).",
            "The provincial part of the HST and provincial sales taxes are not modelled.",
        ),
        provenance=to_verify(
            CUSTOMS_ACT_VALUATION,
            D17_1_10,
            what=_BROKER + "the value for duty is the transaction value without transport and "
            "insurance from the place of direct shipment to Canada (FOB basis).",
        ),
    ),
)
# --- end #134
