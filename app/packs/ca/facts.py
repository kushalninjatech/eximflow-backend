"""Canada: pack framework v2 facts (ADR 0230), verified ones only (Standard pack). Source:
docs/product/research/global/americas.md (Canada rows)."""

from __future__ import annotations

from typing import Final

from app.core.constants import TradeDirection
from app.packs.base import TRADE_RECORD_TYPES
from app.packs.facts import (
    AdvanceFiling,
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
    TaxEffect,
    TaxTreatment,
    TransportMode,
    Weekday,
    to_verify,
    verified,
)

D17_1_21: Final = "https://www.cbsa-asfc.gc.ca/publications/dm-md/d17/d17-1-21-eng.html"
CRA_RECORDS: Final = "https://www.canada.ca/en/revenue-agency/services/tax/businesses/topics/keeping-records/where-keep-your-records-long-request-permission-destroy-them-early.html"
D20_1_1: Final = "https://www.cbsa-asfc.gc.ca/publications/dm-md/d20/d20-1-1-eng.html"
TRADE_RECORDS: Final = tuple(sorted(TRADE_RECORD_TYPES))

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
