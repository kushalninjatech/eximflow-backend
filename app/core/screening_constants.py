"""Value sets for sanctions and denied-party screening (ADRs 0234, 0235). Pure data; every value set
here is mirrored by a CHECK constraint in migration 0143."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final


class ScreeningListCode(StrEnum):
    """The official lists EximFlow screens against (GLOBAL_PLAN §5.5)."""

    US_CSL = "us_csl"  # US Consolidated Screening List (ITA; OFAC SDN, BIS Entity List, ...)
    UK_SL = "uk_sl"  # UK Sanctions List (FCDO), the only UK source since 28 Jan 2026
    UN_SC = "un_sc"  # UN Security Council Consolidated List
    EU_FSF = "eu_fsf"  # EU Financial Sanctions Files (DG FISMA), XML 1.1
    CA_SEMA = "ca_sema"  # Consolidated Canadian Autonomous Sanctions List
    AU_DFAT = "au_dfat"  # Australian Sanctions Consolidated List (DFAT)
    CH_SECO = "ch_seco"  # Swiss sanctions list (SECO)
    # Synthetic entries for development and tests; the factory refuses it in production.
    FAKE = "fake"


class ListEntityType(StrEnum):
    INDIVIDUAL = "individual"
    ENTITY = "entity"
    VESSEL = "vessel"
    AIRCRAFT = "aircraft"
    UNKNOWN = "unknown"


class ListNameKind(StrEnum):
    PRIMARY = "primary"
    ALIAS = "alias"
    FORMER = "former"  # formerly known as
    ORIGINAL_SCRIPT = "original_script"


class AliasStrength(StrEnum):
    """Weak ("low quality") aliases are matched only when the name is the same after
    normalisation (ADR 0234): publishers say they are too broad to screen on their own."""

    STRONG = "strong"
    WEAK = "weak"


class ListVersionStatus(StrEnum):
    CURRENT = "current"
    SUPERSEDED = "superseded"


class ScreeningTrigger(StrEnum):
    PARTY_CREATED = "party_created"
    PARTY_CHANGED = "party_changed"
    PARTY_RESTORED = "party_restored"
    LIST_UPDATE = "list_update"
    MANUAL = "manual"
    ORDER_CONFIRMATION = "order_confirmation"
    DOCUMENT_FINALIZATION = "document_finalization"


class ScreeningStatus(StrEnum):
    CLEAR = "clear"
    POTENTIAL_MATCH = "potential_match"


class MatchType(StrEnum):
    """How close the party's name came to a listed name (ADR 0234 §4)."""

    EXACT = "exact"  # the same name after normalisation
    STRONG = "strong"
    POSSIBLE = "possible"


class MatchStatus(StrEnum):
    PENDING = "pending"  # nobody has decided yet: holds the party's records
    CLEARED = "cleared"  # not the listed party (a false positive): releases the hold
    CONFIRMED = "confirmed"  # the listed party: the hold stays
    # The listed party, but this trade is permitted (a licence, a general licence, goods out of
    # the measures' scope), with a reference: releases the hold. Owners only (ADR 0234 §6).
    AUTHORISED = "authorised"
    # Undecided when a newer screening of the party replaced it: the newer one holds instead.
    SUPERSEDED = "superseded"


class MatchDecision(StrEnum):
    """What a person records on a match (ADR 0234 §6, ADR 0235 §4)."""

    CLEARED = "cleared"
    CONFIRMED = "confirmed"
    AUTHORISED = "authorised"


# Matches that hold the party's orders, documents and invoices.
HOLDING_STATUSES: Final = frozenset({MatchStatus.PENDING, MatchStatus.CONFIRMED})
# Decisions that carry over to the next screening of the same names and entry.
DECIDED_STATUSES: Final = frozenset(
    {MatchStatus.CLEARED, MatchStatus.CONFIRMED, MatchStatus.AUTHORISED}
)


@dataclass(frozen=True)
class ListInfo:
    name: str
    publisher: str
    source_url: str
    licence: str
    # Whether reuse in a commercial product is confirmed on the publisher's own pages.
    licence_verified: bool


LISTS: Final[dict[ScreeningListCode, ListInfo]] = {
    ScreeningListCode.US_CSL: ListInfo(
        "US Consolidated Screening List",
        "US International Trade Administration",
        "https://data.trade.gov/downloadable_consolidated_screening_list/v1/consolidated.json",
        "US public domain (ITA data catalogue)",
        True,
    ),
    ScreeningListCode.UK_SL: ListInfo(
        "UK Sanctions List",
        "Foreign, Commonwealth & Development Office",
        "https://sanctionslist.fcdo.gov.uk/docs/UK-Sanctions-List.xml",
        "Open Government Licence v3.0",
        True,
    ),
    ScreeningListCode.UN_SC: ListInfo(
        "UN Security Council Consolidated List",
        "United Nations Security Council",
        "https://scsanctions.un.org/resources/xml/en/consolidated.xml",
        "UN terms of use (personal, non-commercial; permission needed)",
        False,
    ),
    ScreeningListCode.EU_FSF: ListInfo(
        "EU Financial Sanctions Files",
        "European Commission (DG FISMA)",
        "https://webgate.ec.europa.eu/fsd/fsf/public/files/xmlFullSanctionsList_1_1/content",
        "Commission reuse decision 2011/833/EU (CC BY 4.0)",
        True,
    ),
    ScreeningListCode.CA_SEMA: ListInfo(
        "Consolidated Canadian Autonomous Sanctions List",
        "Global Affairs Canada",
        "https://www.international.gc.ca/world-monde/assets/office_docs/"
        "international_relations-relations_internationales/sanctions/sema-lmes.xml",
        "Open Government Licence - Canada 2.0",
        True,
    ),
    ScreeningListCode.AU_DFAT: ListInfo(
        "Australian Sanctions Consolidated List",
        "Department of Foreign Affairs and Trade",
        "https://www.dfat.gov.au/sites/default/files/Australian_Sanctions_Consolidated_List.xlsx",
        "Creative Commons Attribution 4.0",
        True,
    ),
    ScreeningListCode.CH_SECO: ListInfo(
        "Swiss sanctions list",
        "State Secretariat for Economic Affairs (SECO)",
        "https://www.sesam.search.admin.ch/sesam-search-web/pages/downloadXmlGesamtliste.xhtml"
        "?lang=en&action=downloadXmlGesamtlisteAction",
        "admin.ch terms (reproduction needs written consent)",
        False,
    ),
    ScreeningListCode.FAKE: ListInfo(
        "Synthetic test list", "EximFlow", "fake://screening-list", "synthetic", True
    ),
}

# Timer that re-screens a workspace's live parties after a list changed (ADR 0235 §5).
RESCREEN_TIMER: Final = "screening.rescreen"
RESCREEN_SUBJECT: Final = "screening_list_version"
# Audit/event subject of a screening run and of a match decision.
SCREENING_SUBJECT: Final = "screening"
MATCH_SUBJECT: Final = "screening_match"
# A decision needs a reason a reviewer can read later.
DECISION_REASON_MIN: Final = 10
# An authorisation names the licence or legal basis that permits the trade.
AUTHORISATION_REFERENCE_MAX: Final = 200
