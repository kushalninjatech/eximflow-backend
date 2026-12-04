"""A real country that has no pack of its own, picked from the registry when the test runs.

Tests about the `_global` fallback used to hard-code such a country (BR, SG) and went stale when
that country got a pack. This asks the registry instead, so a new pack only moves the choice on.
"""

from __future__ import annotations

from app.packs.registry import GLOBAL_CODE, get_pack, has_deep_pack
from app.validators.data.iso3166 import COUNTRIES


def country_without_a_pack() -> str:
    """The first ISO 3166-1 country, alphabetically, that resolves to the `_global` pack."""
    code = next((c.alpha2 for c in COUNTRIES if not has_deep_pack(c.alpha2)), None)
    assert code is not None, "every ISO 3166-1 country has a pack: these tests need a new premise"
    assert get_pack(code).code == GLOBAL_CODE
    return code


def pack_without_treatments() -> tuple[str, str]:
    """A national pack that states no invoice tax treatments, and its currency, from the registry.

    Hard-coding one (AE) went stale when its VAT ticket (#126) added treatments.
    """
    from app.packs.registry import list_packs

    found = sorted(
        (p.code, p.default_currency)
        for p in list_packs()
        if len(p.code) == 2 and p.code != "EU" and not p.tax_treatments
    )
    assert found, "every national pack states treatments: these tests need a new premise"
    return found[0]
