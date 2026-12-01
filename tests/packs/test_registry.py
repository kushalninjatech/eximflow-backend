"""Pack resolution: deep packs, EU member states, aliases and the global fallback."""

from __future__ import annotations

import pytest

from app.packs.eu.vat import MEMBER_STATES
from app.packs.registry import PACKS, get_pack, has_deep_pack, list_packs

DEEP = ["IN", "AE", "US", "CA", "MX", "CN", "VN", "ID", "TH", "BD", "KR", "JP", "ZA", "KE",
        "NG", "EG", "MA"]  # fmt: skip


def test_registered_packs() -> None:
    assert set(PACKS) == {"_global", "EU", *DEEP}
    assert len(list_packs()) == 19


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


@pytest.mark.parametrize(
    "code", [None, "", "  ", "_global", "GB", "UK", "SG", "BR", "SA", "ZZ", "XX", "123"]
)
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
