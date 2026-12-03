"""`assert_deep(code)`: the check every country's final ticket runs to prove its pack is Deep
(ADR 0300). It computes the tier the API shows, the same way (`tier_of` in the country-pack
service: the pack's data plus whether a starter rule pack covers goods entering the country), and
on failure lists every row below Deep with what it still needs."""

from __future__ import annotations

from app.packs.coverage import Tier
from app.packs.registry import get_pack
from app.services.country_pack_service import tier_of


def assert_deep(code: str) -> None:
    pack = get_pack(code)
    found = tier_of(pack)
    if found.tier is Tier.DEEP:
        return
    gaps = "\n".join(
        f"  - {r.row.value} ({r.depth.value}): {r.missing}" for r in found.rows if r.missing
    )
    raise AssertionError(
        f"{code} pack ({pack.code}) is {found.tier.value}, not deep; rows below deep:\n{gaps}"
    )
