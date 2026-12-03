"""Pack registry: `get_pack(iso2)` returns the deep pack for a country, the EU pack specialised
for EU member states (and XI, Northern Ireland), or `_global` for everything else."""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

from app.core.constants import TradeDirection
from app.packs import _global, ae, bd, ca, cn, eg, eu, in_, jp, ke, kr, ma, mx, ng, th, us, vn, za
from app.packs import id as id_
from app.packs import tr as tr_  # --- #79 TR pack
from app.packs.base import CountryPack, DeclarationType, RecordRetention
from app.packs.br import PACK as BR_PACK  # --- #49 BR pack
from app.packs.ch import PACK as CH_PACK  # --- #68 CH pack
from app.packs.eu.vat import MEMBER_STATES
from app.packs.gb import PACK as GB_PACK  # --- #27 GB pack

# --- #92 SA pack
# isort: split
from app.packs import sa as sa_

# --- end #92

GLOBAL_CODE: Final = "_global"


# --- #25 APAC skeleton packs
def _apac_skeleton_packs() -> tuple[CountryPack, ...]:
    from app.packs import au, hk, lk, my, ph, sg, tw

    return (hk.PACK, tw.PACK, sg.PACK, my.PACK, ph.PACK, lk.PACK, au.PACK)


PACKS: Final[MappingProxyType[str, CountryPack]] = MappingProxyType(
    {
        p.code: p
        for p in (
            _global.PACK,
            in_.PACK,
            ae.PACK,
            eu.PACK,
            us.PACK,
            ca.PACK,
            mx.PACK,
            cn.PACK,
            vn.PACK,
            id_.PACK,
            th.PACK,
            bd.PACK,
            kr.PACK,
            jp.PACK,
            za.PACK,
            ke.PACK,
            ng.PACK,
            eg.PACK,
            ma.PACK,
            # --- #25 APAC skeleton packs
            *_apac_skeleton_packs(),
            GB_PACK,  # --- #27 GB pack
            BR_PACK,  # --- #49 BR pack
            CH_PACK,  # --- #68 CH pack
            # --- #79 TR pack
            tr_.PACK,
            # --- #92 SA pack
            sa_.PACK,
            # --- end #92
        )
    }
)

EU_MEMBER_STATES: Final[frozenset[str]] = frozenset(MEMBER_STATES)
# Aliases seen in trade data: Greece's VAT prefix, and the UK's "UK" for GB.
_ALIASES: Final[dict[str, str]] = {"EL": "GR", "UK": "GB"}


def get_pack(code: str | None) -> CountryPack:
    """Resolve a country (ISO alpha-2, case-insensitive), 'EU' or '_global' to its pack.

    Never raises: unknown or missing codes get the `_global` pack, which works anywhere.
    """
    if not code or not code.strip():
        return PACKS[GLOBAL_CODE]
    raw = code.strip()
    if raw == GLOBAL_CODE:
        return PACKS[GLOBAL_CODE]
    key = _ALIASES.get(raw.upper(), raw.upper())
    if key in EU_MEMBER_STATES or key == "XI":
        return eu.for_member_state(key)
    return PACKS.get(key, PACKS[GLOBAL_CODE])


def has_deep_pack(code: str) -> bool:
    """True when the country has its own pack (EU member states count via the EU pack)."""
    return get_pack(code).code != GLOBAL_CODE


def list_packs() -> tuple[CountryPack, ...]:
    return tuple(PACKS.values())


def record_retention(code: str | None) -> RecordRetention:
    """The statutory retention rule for a tenant's country: its pack's, else `_global`'s."""
    rule = get_pack(code).record_retention or PACKS[GLOBAL_CODE].record_retention
    assert rule is not None, "the _global pack defines record retention"
    return rule


def declarations_of(
    pack: CountryPack, direction: TradeDirection | None = None
) -> tuple[DeclarationType, ...]:
    """The declaration types a user can file under `pack`: its own, else `_global`'s generic ones
    (skeleton packs declare none). Optionally one direction only.

    Read `pack.declarations` / `declarations_for` instead when the question is what the pack
    itself declares (tiers, trade-flow rules, ADR 0301)."""
    own = pack.declarations or PACKS[GLOBAL_CODE].declarations
    if direction is None:
        return own
    return tuple(d for d in own if d.direction is direction)
