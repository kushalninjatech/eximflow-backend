"""Pack registry: `get_pack(iso2)` returns the deep pack for a country, the EU pack specialised
for EU member states (and XI, Northern Ireland), or `_global` for everything else."""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

from app.packs import _global, ae, bd, ca, cn, eg, eu, in_, jp, ke, kr, ma, mx, ng, th, us, vn, za
from app.packs import id as id_

# --- #25 APAC skeleton packs
from app.packs.au import PACK as _AU
from app.packs.base import CountryPack, RecordRetention
from app.packs.eu.vat import MEMBER_STATES
from app.packs.hk import PACK as _HK
from app.packs.lk import PACK as _LK
from app.packs.my import PACK as _MY
from app.packs.ph import PACK as _PH
from app.packs.sg import PACK as _SG
from app.packs.tw import PACK as _TW

GLOBAL_CODE: Final = "_global"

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
            _HK,
            _TW,
            _SG,
            _MY,
            _PH,
            _LK,
            _AU,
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
