"""Country groupings that rules can target ("destination in GCC"). ISO 3166-1 alpha-2.

A jurisdiction is a country code (`KR`), a region code below (`EU`, `GCC`) or `_global`.
"""

from __future__ import annotations

from typing import Final

from app.core.rules_constants import GLOBAL_JURISDICTION
from app.packs.registry import EU_MEMBER_STATES

REGIONS: Final[dict[str, frozenset[str]]] = {
    # EU customs union member states, from the EU country pack (ADR 0012).
    "EU": EU_MEMBER_STATES,
    # Gulf Cooperation Council: unified customs law.
    "GCC": frozenset({"AE", "SA", "KW", "QA", "BH", "OM"}),
    "ASEAN": frozenset({"BN", "KH", "ID", "LA", "MY", "MM", "PH", "SG", "TH", "VN"}),
    "USMCA": frozenset({"US", "CA", "MX"}),
}


def is_region(code: str) -> bool:
    return code in REGIONS


def in_jurisdiction(country: str, jurisdiction: str) -> bool:
    """True when `country` falls under `jurisdiction` (a country, a region or `_global`)."""
    if jurisdiction == GLOBAL_JURISDICTION:
        return True
    if jurisdiction in REGIONS:
        return country in REGIONS[jurisdiction]
    return country == jurisdiction


def is_valid_jurisdiction(code: str) -> bool:
    return (
        code == GLOBAL_JURISDICTION
        or code in REGIONS
        or (len(code) == 2 and code.isalpha() and code.isupper())
    )
