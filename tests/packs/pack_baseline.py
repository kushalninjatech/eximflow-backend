"""The packs registered on 2026-12-03, before the country tickets, and how deep each tier row went.

- `TODAY`: they must stay registered (a pack never silently drops out of the registry).
- `CURRENT_FULL`: today's national and EU packs; they keep the full content checks
  (`test_pack_contents.py`) whatever their tier. A pack registered later gets the full checks once
  its tier is Deep; before that (a skeleton, or a pack built in several tickets) it passes the
  identity checks only.
- `ROW_FLOOR`: each of today's packs' depth per tier row (ADR 0300, `app/packs/coverage.py`), as
  computed by `tier_of`. A row may only go up. A ticket that raises a row updates its entry here;
  rows not listed are Basic.
"""

from __future__ import annotations

from typing import Final

from app.packs.base import CountryPack
from app.packs.coverage import Depth, Tier, TierRow
from app.services.country_pack_service import tier_of

TODAY: Final = frozenset(
    {"_global", "EU", "IN", "AE", "US", "CA", "MX", "CN", "VN", "ID", "TH", "BD", "KR", "JP", "ZA",
     "KE", "NG", "EG", "MA"}
)  # fmt: skip
CURRENT_FULL: Final = TODAY - {"_global"}

D, S = Depth.DEEP, Depth.STANDARD
ROW_FLOOR: Final[dict[str, dict[TierRow, Depth]]] = {
    "_global": {TierRow.FISCAL_YEAR_NUMBERING: S, TierRow.RETENTION: S},
    "IN": dict.fromkeys(TierRow, D),
    "AE": {
        TierRow.TAX_IDS: S, TierRow.DESTINATION: D, TierRow.EXPORT_DECLARATION: D,
        TierRow.INCENTIVES: S, TierRow.FISCAL_YEAR_NUMBERING: S, TierRow.RESIDENCY: D,
        TierRow.REGISTRATIONS: S, TierRow.RETENTION: D,  # #113
        TierRow.IMPORT_DECLARATION: D,  # #114
        TierRow.INVOICE_TAX: D,  # #126
    },
    "EU": {
        TierRow.TAX_IDS: D, TierRow.INVOICE_TAX: S, TierRow.DESTINATION: D,
        TierRow.EXPORT_DECLARATION: D, TierRow.IMPORT_DECLARATION: D, TierRow.INCENTIVES: S,
        TierRow.FISCAL_YEAR_NUMBERING: S, TierRow.RETENTION: D, TierRow.RESIDENCY: D,
        TierRow.REGISTRATIONS: D,  # #218
    },
    "US": {
        TierRow.TAX_IDS: S, TierRow.INVOICE_TAX: S, TierRow.DESTINATION: D,
        TierRow.EXPORT_DECLARATION: D, TierRow.IMPORT_DECLARATION: S, TierRow.INCENTIVES: D,
        TierRow.FISCAL_YEAR_NUMBERING: S, TierRow.RETENTION: D, TierRow.RESIDENCY: D,
        TierRow.REGISTRATIONS: D,  # #183
    },
    "CA": {
        TierRow.TAX_IDS: D, TierRow.INVOICE_TAX: S, TierRow.DESTINATION: D,
        TierRow.EXPORT_DECLARATION: D, TierRow.INCENTIVES: D, TierRow.FISCAL_YEAR_NUMBERING: S,
        TierRow.RETENTION: D, TierRow.RESIDENCY: D,
        TierRow.REGISTRATIONS: D,  # #129
        TierRow.IMPORT_DECLARATION: D,  # #134
    },
    "MX": {
        TierRow.TAX_IDS: D, TierRow.EXPORT_DECLARATION: D, TierRow.INCENTIVES: S,
        TierRow.FISCAL_YEAR_NUMBERING: S, TierRow.RESIDENCY: D,
        TierRow.REGISTRATIONS: D, TierRow.RETENTION: D,  # #143
        TierRow.IMPORT_DECLARATION: D,  # #148
    },
    "CN": {
        TierRow.TAX_IDS: D, TierRow.INVOICE_TAX: S, TierRow.EXPORT_DECLARATION: S,
        TierRow.INCENTIVES: D, TierRow.FISCAL_YEAR_NUMBERING: S, TierRow.RETENTION: D,
        TierRow.RESIDENCY: D,
    },
    "VN": {
        TierRow.TAX_IDS: D, TierRow.INVOICE_TAX: S, TierRow.EXPORT_DECLARATION: S,
        TierRow.INCENTIVES: S, TierRow.FISCAL_YEAR_NUMBERING: S, TierRow.RETENTION: D,
        TierRow.RESIDENCY: D,
    },
    "ID": {
        TierRow.TAX_IDS: D, TierRow.EXPORT_DECLARATION: S, TierRow.INCENTIVES: S,
        TierRow.FISCAL_YEAR_NUMBERING: S, TierRow.RESIDENCY: D,
    },
    "TH": {
        TierRow.TAX_IDS: D, TierRow.INVOICE_TAX: S, TierRow.EXPORT_DECLARATION: S,
        TierRow.INCENTIVES: S, TierRow.FISCAL_YEAR_NUMBERING: S, TierRow.RESIDENCY: D,
    },
    "BD": {
        TierRow.TAX_IDS: S, TierRow.INVOICE_TAX: S, TierRow.EXPORT_DECLARATION: S,
        TierRow.INCENTIVES: S, TierRow.FISCAL_YEAR_NUMBERING: S, TierRow.RETENTION: D,
        TierRow.RESIDENCY: D,
    },
    "KR": {
        TierRow.TAX_IDS: D, TierRow.INVOICE_TAX: S, TierRow.DESTINATION: D,
        TierRow.EXPORT_DECLARATION: S, TierRow.IMPORT_DECLARATION: S, TierRow.INCENTIVES: S,
        TierRow.FISCAL_YEAR_NUMBERING: S, TierRow.RETENTION: D, TierRow.RESIDENCY: D,
    },
    "JP": {
        TierRow.TAX_IDS: D, TierRow.INVOICE_TAX: S, TierRow.DESTINATION: D,
        TierRow.EXPORT_DECLARATION: S, TierRow.IMPORT_DECLARATION: S, TierRow.INCENTIVES: S,
        TierRow.FISCAL_YEAR_NUMBERING: S, TierRow.RETENTION: D, TierRow.RESIDENCY: D,
    },
    "ZA": {
        TierRow.TAX_IDS: D, TierRow.INVOICE_TAX: D, TierRow.EXPORT_DECLARATION: D,
        TierRow.INCENTIVES: D, TierRow.FISCAL_YEAR_NUMBERING: S, TierRow.RETENTION: D,
        TierRow.RESIDENCY: D,
        TierRow.REGISTRATIONS: D,  # #159
        TierRow.IMPORT_DECLARATION: D, TierRow.PROCEEDS: D,  # #166
    },
    "KE": {
        TierRow.TAX_IDS: S, TierRow.EXPORT_DECLARATION: S, TierRow.INCENTIVES: S,
        TierRow.FISCAL_YEAR_NUMBERING: S, TierRow.RESIDENCY: D,
    },
    "NG": {
        TierRow.TAX_IDS: S, TierRow.EXPORT_DECLARATION: S, TierRow.IMPORT_DECLARATION: S,
        TierRow.INCENTIVES: S, TierRow.FISCAL_YEAR_NUMBERING: S, TierRow.RESIDENCY: D,
    },
    "EG": {
        TierRow.TAX_IDS: S, TierRow.INVOICE_TAX: S, TierRow.EXPORT_DECLARATION: S,
        TierRow.INCENTIVES: S, TierRow.FISCAL_YEAR_NUMBERING: S, TierRow.RESIDENCY: D,
    },
    "MA": {
        TierRow.TAX_IDS: D, TierRow.EXPORT_DECLARATION: S, TierRow.INCENTIVES: S,
        TierRow.FISCAL_YEAR_NUMBERING: S, TierRow.RESIDENCY: D,
    },
}  # fmt: skip

RANK: Final = {Depth.NONE: 0, Depth.BASIC: 1, Depth.STANDARD: 2, Depth.DEEP: 3}

# ISO 3166 codes of uninhabited territories that no pack will ever cover: the fallback tests use
# them (never a real trading country, which a later ticket may give a pack).
NO_PACK_CODES: Final = ("AQ", "BV", "HM", "UM")


def full_content(pack: CountryPack) -> bool:
    """True when the pack must pass the full content checks: one of today's packs, or Deep."""
    return pack.code in CURRENT_FULL or tier_of(pack).tier is Tier.DEEP


def states_no_incentive(pack: CountryPack) -> bool:
    """The pack's own `NoRule` that the country has no export incentive (ADR 0300): the tier's
    incentives row accepts it in place of a programme."""
    return any(n.topic == TierRow.INCENTIVES.value for n in pack.no_rules)
