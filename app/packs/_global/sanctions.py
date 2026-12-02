"""Jurisdictions EximFlow does not open workspaces for, as dated data with sources (ADR 0120).

Screening at sign-up is about *our customer's* jurisdiction (the workspace), not the parties they
trade with (that is the P1 denied-party screening log). Two kinds of entry:

- **refuse**: comprehensively sanctioned jurisdictions (OFAC FAQ 10, revised 26 Oct 2026: Cuba,
  Iran, North Korea, the Crimea region of Ukraine and the so-called DNR/LNR regions), plus
  jurisdictions where providing enterprise-management software as a service is itself prohibited
  (Russia: EU and US measures below). A new workspace there is refused; an existing one is
  flagged for review, never deleted.
- **review**: a person must look (a region whose boundary an address can't settle, a measure we
  haven't verified against the primary text). The workspace keeps working meanwhile.

Matching is by ISO country code, and for sub-national entries by ISO 3166-2 code or region/city
name in the registered address. Syria is deliberately absent: Executive Order 14312 revoked the
Syria sanctions program from 1 July 2025 and OFAC FAQ 10 (26 Oct 2026) no longer lists it.

The list is code, reviewed by a person with each change (`LIST_VERSION` = the day it was last
checked); workspaces are re-screened daily, so a change reaches existing workspaces without a
migration. Pure data: no I/O.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from typing import Final

from app.core.setup_constants import ScreeningAction

LIST_VERSION: Final = date(2026, 12, 2)

OFAC_FAQ_10 = "https://ofac.treasury.gov/faqs/10 (revised 2026-10-26)"
OFAC_PROGRAMS = "https://ofac.treasury.gov/sanctions-programs-and-country-information"


@dataclass(frozen=True, slots=True)
class SanctionedJurisdiction:
    code: str  # ISO 3166-1 alpha-2, or ISO 3166-2 for a region ("UA-43")
    country: str  # ISO 3166-1 alpha-2
    name: str  # shown to the person ("Cuba", "the Crimea region of Ukraine")
    action: ScreeningAction
    basis: str  # the measure, in words (for the review and the audit)
    sources: tuple[str, ...]
    # Lower-case names an address may use for a region entry (matched as whole words).
    aliases: tuple[str, ...] = ()
    # What still needs a primary source before relying on this entry.
    verify: str | None = None

    @property
    def is_region(self) -> bool:
        return "-" in self.code


JURISDICTIONS: Final[tuple[SanctionedJurisdiction, ...]] = (
    SanctionedJurisdiction(
        "CU",
        "CU",
        "Cuba",
        ScreeningAction.REFUSE,
        "US comprehensive embargo (Cuban Assets Control Regulations, 31 CFR part 515).",
        (OFAC_FAQ_10, OFAC_PROGRAMS),
    ),
    SanctionedJurisdiction(
        "IR",
        "IR",
        "Iran",
        ScreeningAction.REFUSE,
        "US comprehensive sanctions (Iranian Transactions and Sanctions Regulations, "
        "31 CFR part 560).",
        (OFAC_FAQ_10, OFAC_PROGRAMS),
    ),
    SanctionedJurisdiction(
        "KP",
        "KP",
        "North Korea",
        ScreeningAction.REFUSE,
        "US comprehensive sanctions (North Korea Sanctions Regulations, 31 CFR part 510) and UN "
        "Security Council measures under resolution 1718 (2006).",
        (OFAC_FAQ_10, OFAC_PROGRAMS),
    ),
    SanctionedJurisdiction(
        "UA-43",
        "UA",
        "the Crimea region of Ukraine",
        ScreeningAction.REFUSE,
        "US comprehensive sanctions on the Crimea region (Executive Order 13685) and EU "
        "Regulation 692/2014.",
        (OFAC_FAQ_10,),
        aliases=("crimea", "krym", "crimean"),
    ),
    SanctionedJurisdiction(
        "UA-40",
        "UA",
        "Sevastopol",
        ScreeningAction.REFUSE,
        "Part of the Crimea region under Executive Order 13685 and EU Regulation 692/2014.",
        (OFAC_FAQ_10,),
        aliases=("sevastopol", "sebastopol"),
    ),
    SanctionedJurisdiction(
        "UA-14",
        "UA",
        "the Donetsk region of Ukraine",
        ScreeningAction.REVIEW,
        "The so-called Donetsk People's Republic region is comprehensively sanctioned (Executive "
        "Order 14065); its boundary isn't the oblast's, so an address there needs a person.",
        (OFAC_FAQ_10,),
        aliases=("donetsk", "donetska", "donetsk oblast"),
    ),
    SanctionedJurisdiction(
        "UA-09",
        "UA",
        "the Luhansk region of Ukraine",
        ScreeningAction.REVIEW,
        "The so-called Luhansk People's Republic region is comprehensively sanctioned (Executive "
        "Order 14065); its boundary isn't the oblast's, so an address there needs a person.",
        (OFAC_FAQ_10,),
        aliases=("luhansk", "lugansk", "luhanska"),
    ),
    SanctionedJurisdiction(
        "UA-65",
        "UA",
        "the Kherson region of Ukraine",
        ScreeningAction.REVIEW,
        "EU restrictive measures on the non-government-controlled areas of the Kherson oblast "
        "(Regulation 2022/263, as extended).",
        ("https://eur-lex.europa.eu/eli/reg/2022/263/oj",),
        aliases=("kherson", "khersonska"),
        verify="the current scope of Regulation 2022/263 after its latest amendment",
    ),
    SanctionedJurisdiction(
        "UA-23",
        "UA",
        "the Zaporizhzhia region of Ukraine",
        ScreeningAction.REVIEW,
        "EU restrictive measures on the non-government-controlled areas of the Zaporizhzhia "
        "oblast (Regulation 2022/263, as extended).",
        ("https://eur-lex.europa.eu/eli/reg/2022/263/oj",),
        aliases=("zaporizhzhia", "zaporizhia", "zaporozhye", "zaporizka"),
        verify="the current scope of Regulation 2022/263 after its latest amendment",
    ),
    SanctionedJurisdiction(
        "RU",
        "RU",
        "Russia",
        ScreeningAction.REFUSE,
        "Not comprehensively sanctioned, but providing enterprise-management software to entities "
        "established there is prohibited for EU persons (Regulation 833/2014 art. 5n(2b), "
        "inserted by Regulation 2023/2878) and IT support and cloud services for such software to "
        "persons located there for US persons (OFAC determination of 12 June 2024 under "
        "Executive Order 14071, in force 12 September 2024).",
        (
            "https://eur-lex.europa.eu/eli/reg/2014/833/oj",
            "https://ofac.treasury.gov/system/files/2024-06/determination_06122024_eo14071.pdf",
            OFAC_FAQ_10,
        ),
    ),
    SanctionedJurisdiction(
        "BY",
        "BY",
        "Belarus",
        ScreeningAction.REVIEW,
        "EU restrictive measures on Belarus (Regulation 765/2006) mirror many of the Russia "
        "services measures; whether they reach software as a service needs a person.",
        ("https://eur-lex.europa.eu/eli/reg/2006/765/oj",),
        verify="whether Regulation 765/2006 prohibits enterprise-management software services",
    ),
)

_BY_COUNTRY: Final[dict[str, tuple[SanctionedJurisdiction, ...]]] = {}
for _j in JURISDICTIONS:
    _BY_COUNTRY[_j.country] = (*_BY_COUNTRY.get(_j.country, ()), _j)

_WORDS = re.compile(r"[^a-z0-9]+")


def _plain(text: str) -> str:
    """Lower-case ASCII words separated by single spaces ("Krým," -> "krym")."""
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return " " + _WORDS.sub(" ", folded.lower()).strip() + " "


def _region_matches(entry: SanctionedJurisdiction, places: tuple[str, ...]) -> bool:
    for place in places:
        if place.strip().upper() == entry.code:
            return True
        words = _plain(place)
        if any(f" {alias} " in words for alias in entry.aliases):
            return True
    return False


def screen_jurisdiction(
    country: str | None, *, region: str | None = None, city: str | None = None
) -> SanctionedJurisdiction | None:
    """The listed jurisdiction this location falls in (a refusal wins over a review), or None.

    `country` is ISO alpha-2 (case-insensitive); `region` may be an ISO 3166-2 code or a name.
    """
    if not country:
        return None
    entries = _BY_COUNTRY.get(country.strip().upper(), ())
    places = tuple(p for p in (region, city) if p and p.strip())
    hits = [e for e in entries if not e.is_region or _region_matches(e, places)]
    if not hits:
        return None
    hits.sort(key=lambda e: (e.action is not ScreeningAction.REFUSE, e.is_region))
    return hits[0]


def refused_countries() -> frozenset[str]:
    """Whole countries a new workspace can't be opened in."""
    return frozenset(
        e.country for e in JURISDICTIONS if not e.is_region and e.action is ScreeningAction.REFUSE
    )
