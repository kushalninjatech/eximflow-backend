"""United States: pack framework v2 facts (ADR 0230). Sources: docs/product/research/global/
americas.md (United States rows) and GLOBAL_PLAN §5.3; each fact cites the primary source it was
read on, or says what is still to verify."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Final

from app.core.constants import TradeDirection
from app.packs.base import TRADE_RECORD_TYPES, PackParameter
from app.packs.facts import (
    AdvanceFiling,
    CustomsValueRule,
    DeadlineEvent,
    Destination,
    DocumentLanguageRule,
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


# --- #183 US registrations, de minimis, no-VAT and no-proceeds facts, destination requirements
# Sources read 2026-12-04 on ecfr.gov, govinfo.gov and cbp.gov. Registrations live in
# `app/packs/us/registrations.py`.

_FR: Final = "https://www.govinfo.gov/content/pkg"
FR_EO_14324: Final = f"{_FR}/FR-2025-08-05/pdf/2025-14897.pdf"  # 90 FR 37775
FR_EO_14388: Final = f"{_FR}/FR-2026-02-25/pdf/2026-03829.pdf"  # 91 FR 9433
FR_DE_MINIMIS_ALL_MODES: Final = f"{_FR}/FR-2026-06-24/html/2026-12670.htm"  # 91 FR 37789
FR_DE_MINIMIS_POSTAL: Final = f"{_FR}/FR-2026-06-24/html/2026-12669.htm"  # 91 FR 37801
PUB_L_119_21: Final = f"{_FR}/PLAW-119publ21/html/PLAW-119publ21.htm"
DE_MINIMIS_SUSPENDED_FROM: Final = date(2025, 8, 29)
DE_MINIMIS_REPEALED_FROM: Final = date(2027, 7, 1)

DE_MINIMIS_PARAMETERS: Final = (
    PackParameter(
        key="section_321_de_minimis_suspended",
        label="Section 321 de minimis ($800 duty-free entry) is suspended for all modes",
        value="suspended",
        sources=(FR_EO_14324, FR_EO_14388, FR_DE_MINIMIS_ALL_MODES, FR_DE_MINIMIS_POSTAL),
        effective_from=DE_MINIMIS_SUSPENDED_FROM,
        effective_to=DE_MINIMIS_REPEALED_FROM - timedelta(days=1),
        applies_to=(
            "imports by any mode (19 USC 1321(a)(2)(C); 19 CFR 10.151(b) and 145.31(b) since "
            "24 June 2026); bona fide gifts under 1321(a)(2)(A) are not affected"
        ),
        verify=(
            "Customs broker (US): confirm the suspension has applied without a gap since "
            "29 August 2025 (E.O. 14324, continued by E.O. 14388; codified from 24 June 2026 by "
            "CBP Dec. 26-12 in 19 CFR 10.151(b) for non-postal modes and by CBP Dec. 26-13 in "
            "145.31(b) for the international postal network) and that no notice has lifted it."
        ),
    ),
    PackParameter(
        key="section_321_de_minimis_repealed",
        label="Section 321 de minimis ends by statute",
        value="repealed",
        sources=(PUB_L_119_21, FR_DE_MINIMIS_ALL_MODES),
        effective_from=DE_MINIMIS_REPEALED_FROM,
        applies_to="imports by any mode (Pub. L. 119-21, section 70531(b))",
        verify=(
            "Customs broker (US): CBP's rule (91 FR 37789) says Pub. L. 119-21 terminated the de "
            "minimis exemption effective 1 July 2027; confirm the enrolled text of section "
            "70531(b) and whether it covers postal shipments too."
        ),
    ),
)

DOCUMENT_LANGUAGES: Final = (
    DocumentLanguageRule(
        document="CI",
        languages=("en",),
        rule=(
            "The commercial invoice and its attachments for an import are in English or carry an "
            "accurate English translation (19 CFR 141.86(d))."
        ),
        translations_allowed=True,
        provenance=to_verify(
            f"{ECFR}/title-19/part-141/section-141.86#p-141.86(d)",
            what=(
                "Customs broker (US): confirm 19 CFR 141.86(d) is the language rule for import "
                "invoices and that a translation attached to a foreign-language invoice suffices."
            ),
        ),
    ),
    DocumentLanguageRule(
        document="CUSTOMS_DEC",
        languages=("en",),
        rule=(
            "The commodity description on the Electronic Export Information is reported in "
            "English (15 CFR 30.6(a)(13))."
        ),
        translations_allowed=False,
        provenance=to_verify(
            f"{ECFR}/title-15/part-30/section-30.6#p-30.6(a)(13)",
            what=(
                "Customs broker (US): confirm EEI descriptions must be in English and that import "
                "entries (CBP Forms 3461 and 7501) are filed in English only."
            ),
        ),
    ),
)

NO_FEDERAL_VAT_NOTE: Final = (
    # TODO(verify): no federal VAT or GST on exports or imports; state and local sales taxes are
    # out of scope. OECD Consumption Tax Trends 2024 and CRS R44342 say so; no statute states it.
    "There is no federal VAT or GST: exports carry no federal tax to zero-rate and imports pay "
    "no import VAT. State and local sales and use taxes are not covered here."
)
NO_PROCEEDS_REGIME_NOTE: Final = (
    # TODO(verify): no export-proceeds regime (repatriation, surrender or bank reporting of trade
    # proceeds); from prior knowledge only, no primary statement found.
    "There is no export-proceeds regime: export earnings need not be brought back, converted or "
    "reported to a bank by a deadline. Sanctions (OFAC) and anti-money-laundering rules still "
    "apply to the payments."
)
DESTINATION_NOTES: Final = (
    # https://www.ecfr.gov/current/title-19/part-149/section-149.2 and
    # https://www.ecfr.gov/current/title-21/part-1/section-1.279 (read 2026-12-04; ADVANCE_FILINGS).
    # TODO(verify): the ISF and FDA prior notice summary (ISF for vessel cargo only; FDA timing
    # varies by mode, 2 to 8 hours before arrival, and mail before dispatch).
    "Goods entering the US: an Importer Security Filing is due 24 hours before loading on the "
    "vessel abroad, and food needs FDA prior notice before arrival (see the advance filings).",
    # https://www.govinfo.gov/content/pkg/USCODE-2024-title16/html/USCODE-2024-title16-chap53-sec3372.htm
    # (16 USC 3372(f), 2024 edition, read 2026-12-04).
    # TODO(verify): which HTS chapters CBP/APHIS currently enforce the Lacey Act declaration for.
    "Plants and plant products (Lacey Act, 16 USC 3372(f)): the importer files a declaration on "
    "import with each plant's genus and species, the value, the quantity and the country of "
    "harvest.",
    # https://www.cbp.gov/trade/forced-labor/UFLPA (last modified 14 Sep 2026, read 2026-12-04).
    # TODO(verify): the UFLPA rebuttable presumption at entry and its start on 21 June 2022.
    "Goods made wholly or in part in Xinjiang, or by an entity on the UFLPA Entity List, are "
    "presumed made with forced labour and refused entry unless the importer shows otherwise by "
    "clear and convincing evidence (Uyghur Forced Labor Prevention Act, since 21 June 2022).",
)
NOTES: Final = (NO_FEDERAL_VAT_NOTE, NO_PROCEEDS_REGIME_NOTE, *DESTINATION_NOTES)
# --- end #183
