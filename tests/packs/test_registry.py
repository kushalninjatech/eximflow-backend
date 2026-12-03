"""Pack resolution: deep packs, EU member states, aliases and the global fallback."""

from __future__ import annotations

import importlib
import keyword

import pytest

from app.packs.eu.vat import MEMBER_STATES
from app.packs.registry import PACKS, get_pack, has_deep_pack, list_packs
from tests.packs.pack_baseline import NO_PACK_CODES, TODAY

# Every registered country pack: today's, plus any a later ticket registers.
DEEP = sorted(set(PACKS) - {"_global", "EU"})


def test_registered_packs() -> None:
    """Today's packs stay registered; new ones only add to them (a pack never drops out)."""
    assert set(PACKS) >= TODAY
    assert len(list_packs()) == len(PACKS) >= len(TODAY)


@pytest.mark.parametrize("code", sorted(PACKS))
def test_every_registered_pack_has_its_own_module(code: str) -> None:
    """`app/packs/<iso2>/` (`in_` where the code is a Python keyword) holds the registered pack."""
    name = code.lower() + ("_" if keyword.iskeyword(code.lower()) else "")
    module = importlib.import_module(f"app.packs.{name}")
    assert module.PACK is PACKS[code]


@pytest.mark.parametrize("code", DEEP)
def test_deep_packs_resolve(code: str) -> None:
    for variant in (code, code.lower(), f" {code} "):
        pack = get_pack(variant)
        assert pack.code == code
        assert pack.country == code
    assert has_deep_pack(code)


@pytest.mark.parametrize("member", sorted(MEMBER_STATES))
def test_eu_members_resolve_to_eu_pack(member: str) -> None:
    pack = get_pack(member.lower())
    assert pack.code == "EU"
    assert pack.member_state == member
    assert MEMBER_STATES[member] in pack.name
    assert has_deep_pack(member)
    assert pack is get_pack(member)  # cached


@pytest.mark.parametrize(
    ("member", "currency"),
    [("DE", "EUR"), ("FR", "EUR"), ("BG", "EUR"), ("HR", "EUR"), ("PL", "PLN"), ("CZ", "CZK"),
     ("SE", "SEK"), ("DK", "DKK"), ("HU", "HUF"), ("RO", "RON"), ("XI", "GBP")],
)  # fmt: skip
def test_member_state_currency(member: str, currency: str) -> None:
    assert get_pack(member).default_currency == currency


def test_greece_alias_and_northern_ireland() -> None:
    assert get_pack("EL").member_state == "GR"
    xi = get_pack("xi")
    assert xi.member_state == "XI"
    assert "Northern Ireland" in xi.name


def test_uk_alias_follows_gb() -> None:
    assert get_pack("uk") is get_pack("GB")
    assert has_deep_pack("UK") == has_deep_pack("GB")


@pytest.mark.parametrize("code", [None, "", "  ", "_global", *NO_PACK_CODES, "ZZ", "XX", "123"])
def test_fallback_to_global(code: str | None) -> None:
    pack = get_pack(code)
    assert pack.code == "_global"
    if code:
        assert not has_deep_pack(code) or code == "_global"


def test_plain_eu() -> None:
    eu = get_pack("eu")
    assert eu.code == "EU"
    assert eu.member_state is None


def test_for_member_state_rejects_non_members() -> None:
    from app.packs.eu import for_member_state

    with pytest.raises(KeyError):
        for_member_state("US")
