"""United States: pack framework v2 facts (ADR 0230). Sources: docs/product/research/global/
americas.md (United States rows) and GLOBAL_PLAN §5.3; each fact cites the primary source it was
read on, or says what is still to verify."""

from __future__ import annotations

from typing import Final

from app.core.constants import TradeDirection
from app.packs.base import TRADE_RECORD_TYPES
from app.packs.facts import (
    AdvanceFiling,
    CustomsValueRule,
    DeadlineEvent,
    Destination,
    FilingDeadline,
    FilingParty,
    HolidaySource,
    PackCalendar,
    Residency,
    ResidencyRule,
    RetentionRule,
    StartEvent,
    TaxTreatment,
    TransportMode,
    TreatmentKind,
    ValueBasis,
    Weekday,
    to_verify,
    verified,
)

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT
ECFR: Final = "https://www.ecfr.gov/current"
TRADE_RECORDS: Final = tuple(sorted(TRADE_RECORD_TYPES))

# 15 CFR 758.6(a)(1), verbatim.
DCS_LEGEND: Final = (
    "These items are controlled by the U.S. Government and authorized for export only to the "
    "country of ultimate destination for use by the ultimate consignee or end-user(s) herein "
    "identified. They may not be resold, transferred, or otherwise disposed of, to any other "
    "country or to any person other than the authorized ultimate consignee or end-user(s), either "
    "in their original form or after being incorporated into other items, without first obtaining "
    "approval from the U.S. government or as otherwise authorized by U.S. law and regulations."
)

TAX_TREATMENTS: Final = (
    TaxTreatment(
        code="DESTINATION_CONTROL_STATEMENT",
        name="Destination Control Statement (EAR)",
        kind=TreatmentKind.EXPORT_CONTROL,
        applies_when=(
            "Items on the Commerce Control List are exported (anything other than EAR99), except "
            "under License Exception BAG or GFT"
        ),
        legal_basis="15 CFR 758.6(a)(1)",
        destinations=(Destination.ABROAD,),
        legend=DCS_LEGEND,
        legend_required=True,
        legend_verbatim=True,
        notes=(
            "Items classified under a .z, 3A090, 4A090, 9x515 or 600-series ECCN also need the "
            "ECCN on the invoice.",
        ),
        provenance=verified(f"{ECFR}/title-15/part-758/section-758.6"),
    ),
)

RETENTION: Final = (
    RetentionRule(
        code="CUSTOMS_ENTRY_RECORDS",
        name="Import entry records",
        years=5,
        start=StartEvent.IMPORT_ENTRY,
        direction=IMPORT,
        legal_basis="19 CFR 163.4(a): 5 years from the date of entry",
        document_types=TRADE_RECORDS,
        provenance=verified(f"{ECFR}/title-19/part-163/section-163.4"),
    ),
    RetentionRule(
        code="DRAWBACK_RECORDS",
        name="Records supporting a drawback claim",
        years=3,
        start=StartEvent.CLAIM_PAYMENT,
        legal_basis="19 CFR 163.4: until the third anniversary of payment of the claim",
        provenance=verified(f"{ECFR}/title-19/part-163/section-163.4"),
    ),
    RetentionRule(
        code="EXPORT_RECORDS",
        name="Export (EEI) records",
        years=5,
        start=StartEvent.EXPORT,
        direction=EXPORT,
        legal_basis="15 CFR 30.10: 5 years from the date of export",
        document_types=TRADE_RECORDS,
        provenance=verified(f"{ECFR}/title-15/part-30/section-30.10"),
    ),
    RetentionRule(
        code="EXPORT_CONTROL_RECORDS",
        name="Export Administration Regulations records",
        years=5,
        start=StartEvent.TRANSACTION_END,
        direction=EXPORT,
        legal_basis=(
            "15 CFR 762.6: 5 years from the latest of the export, any known re-export, or other "
            "termination of the transaction"
        ),
        document_types=TRADE_RECORDS,
        provenance=verified(f"{ECFR}/title-15/part-762/section-762.6"),
    ),
)

CUSTOMS_VALUE_RULES: Final = (
    CustomsValueRule(
        basis=ValueBasis.FOB,
        description=(
            "Transaction value: the price actually paid or payable, excluding charges for "
            "transportation and insurance incident to the international shipment"
        ),
        legal_basis="19 CFR 152.102",
        provenance=verified(f"{ECFR}/title-19/part-152/section-152.102"),
    ),
)

ADVANCE_FILINGS: Final = (
    AdvanceFiling(
        code="ISF",
        name="Importer Security Filing (10+2)",
        direction=IMPORT,
        filed_by=(FilingParty.IMPORTER,),
        system="ACE",
        applies_to="Cargo arriving by vessel",
        deadlines=(
            FilingDeadline(
                mode=TransportMode.SEA,
                event=DeadlineEvent.LOADING,
                hours_before=24,
                rule=(
                    "Seller, buyer, importer of record and consignee numbers, manufacturer or "
                    "supplier, ship-to party, country of origin and HTSUS number: no later than "
                    "24 hours before the cargo is laden aboard the vessel at the foreign port"
                ),
            ),
            FilingDeadline(
                mode=TransportMode.SEA,
                variant="stuffing_and_consolidator",
                condition="Container stuffing location and consolidator",
                event=DeadlineEvent.ARRIVAL,
                hours_before=24,
                rule="No later than 24 hours before arrival in a US port",
            ),
        ),
        provenance=verified(f"{ECFR}/title-19/part-149/section-149.2"),
    ),
    AdvanceFiling(
        code="EEI",
        name="Electronic Export Information (AES)",
        direction=EXPORT,
        filed_by=(FilingParty.EXPORTER, FilingParty.REPRESENTATIVE),
        system="AES (ACE)",
        deadlines=(
            FilingDeadline(
                mode=TransportMode.SEA,
                event=DeadlineEvent.LOADING,
                hours_before=24,
                rule="24 hours before the cargo is loaded on the vessel at the US port",
            ),
            FilingDeadline(
                mode=TransportMode.AIR,
                event=DeadlineEvent.DEPARTURE,
                hours_before=2,
                rule="2 hours before the scheduled departure (express couriers included)",
            ),
            FilingDeadline(
                mode=TransportMode.ROAD,
                event=DeadlineEvent.BORDER_ARRIVAL,
                hours_before=1,
                rule="1 hour before the truck arrives at the US border",
            ),
            FilingDeadline(
                mode=TransportMode.RAIL,
                event=DeadlineEvent.BORDER_ARRIVAL,
                hours_before=2,
                rule="2 hours before the train arrives at the border",
            ),
            FilingDeadline(
                mode=TransportMode.POST,
                event=DeadlineEvent.EXPORT,
                hours_before=2,
                rule="2 hours before exportation",
            ),
            FilingDeadline(
                mode=TransportMode.ANY,
                event=DeadlineEvent.EXPORT,
                hours_before=2,
                rule="2 hours before exportation (other modes)",
            ),
        ),
        notes=(
            "Post-departure filing, within 5 calendar days of export, is open only to approved "
            "USPPIs and never to licensed, USML, routed or sensitive shipments.",
        ),
        provenance=verified(f"{ECFR}/title-15/part-30/section-30.4"),
    ),
    AdvanceFiling(
        code="FDA_PRIOR_NOTICE",
        name="FDA prior notice of imported food",
        direction=IMPORT,
        system="ACE or FDA PNSI",
        applies_to="Food",
        deadlines=(
            FilingDeadline(
                mode=TransportMode.ROAD,
                event=DeadlineEvent.ARRIVAL,
                hours_before=2,
                rule="At least 2 hours before arrival by land (road)",
            ),
            FilingDeadline(
                mode=TransportMode.RAIL,
                event=DeadlineEvent.ARRIVAL,
                hours_before=4,
                rule="At least 4 hours before arrival by land (rail)",
            ),
            FilingDeadline(
                mode=TransportMode.AIR,
                event=DeadlineEvent.ARRIVAL,
                hours_before=4,
                rule="At least 4 hours before arrival by air",
            ),
            FilingDeadline(
                mode=TransportMode.SEA,
                event=DeadlineEvent.ARRIVAL,
                hours_before=8,
                rule="At least 8 hours before arrival by water",
            ),
        ),
        notes=(
            "Submitted at most 30 days ahead through ACE or 15 days through PNSI; for mail, "
            "before dispatch. Returns a Prior Notice Confirmation Number.",
        ),
        provenance=verified(f"{ECFR}/title-21/part-1/section-1.279"),
    ),
)

CALENDAR: Final = (
    PackCalendar(
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="US",
        provenance=to_verify(
            "https://pypi.org/project/holidays/",
            "docs/product/research/global/cross-cutting.md §G",
            what=(
                "The Saturday-Sunday weekend is assumed (the research lists only countries whose "
                "weekend differs); confirm, and which holidays federal deadlines skip."
            ),
        ),
    ),
)

RESIDENCY: Final = Residency(
    suggested_cells=("us-1",),
    rules=(
        ResidencyRule(
            code="DATA_TRANSFERS",
            summary=(
                "No federal omnibus privacy law and no localisation rule for commercial B2B data; "
                "the Justice Department's Data Security Program restricts bulk transfers of "
                "sensitive personal data to countries of concern."
            ),
            legal_basis="State privacy laws (e.g. California CCPA/CPRA); 28 CFR part 202",
            provenance=to_verify(
                "docs/product/research/global/americas.md (United States, row 9)",
                what="From prior knowledge only: confirm 28 CFR part 202's reach for trade data.",
            ),
        ),
    ),
)
