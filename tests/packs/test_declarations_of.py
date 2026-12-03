"""`declarations_of`: what a user can file under a pack. Skeleton packs declare no customs
declaration types, so users file `_global`'s generic ones; the pack itself still declares nothing
(tiers and ADR 0301 trade-flow rules read that)."""

from __future__ import annotations

import pytest

from app.core.constants import TradeDirection, TradeFlow
from app.packs.base import DeclarationType
from app.packs.customs import declaration_type
from app.packs.registry import GLOBAL_CODE, PACKS, declarations_of, get_pack
from app.services.report_service import pack_terms

SKELETONS = ("HK", "TW", "SG", "MY", "PH", "LK", "AU")
GLOBAL = PACKS[GLOBAL_CODE]
GENERIC = {"EXPORT_DECLARATION", "IMPORT_DECLARATION"}


def _codes(types: tuple[DeclarationType, ...]) -> list[str]:
    return [t.code for t in types]


def test_global_returns_its_own_generic_types() -> None:
    assert declarations_of(GLOBAL) == GLOBAL.declarations
    assert set(_codes(declarations_of(GLOBAL))) == GENERIC


@pytest.mark.parametrize("code", SKELETONS)
def test_a_skeleton_pack_falls_back_to_global(code: str) -> None:
    pack = get_pack(code)
    assert pack.code == code
    assert pack.declarations == ()
    assert declarations_of(pack) == GLOBAL.declarations


@pytest.mark.parametrize("code", SKELETONS)
@pytest.mark.parametrize(
    ("direction", "expected"),
    [
        (TradeDirection.EXPORT, ["EXPORT_DECLARATION"]),
        (TradeDirection.IMPORT, ["IMPORT_DECLARATION"]),
    ],
)
def test_a_skeleton_pack_falls_back_per_direction(
    code: str, direction: TradeDirection, expected: list[str]
) -> None:
    assert _codes(declarations_of(get_pack(code), direction)) == expected


def test_a_pack_with_its_own_declarations_keeps_them() -> None:
    india = get_pack("IN")
    assert declarations_of(india) == india.declarations
    assert _codes(declarations_of(india, TradeDirection.EXPORT)) == ["SHIPPING_BILL"]
    assert _codes(declarations_of(india, TradeDirection.IMPORT)) == ["BILL_OF_ENTRY"]
    assert not GENERIC & set(_codes(declarations_of(india)))


def test_every_pack_with_declarations_keeps_exactly_its_own() -> None:
    for pack in PACKS.values():
        if pack.declarations:
            assert declarations_of(pack) == pack.declarations, pack.code
            for direction in TradeDirection:
                assert declarations_of(pack, direction) == pack.declarations_for(direction)


@pytest.mark.parametrize("code", SKELETONS)
def test_the_skeleton_pack_itself_still_declares_nothing(code: str) -> None:
    # Tier calculation and ADR 0301 read the pack's own declarations; the fallback must not leak.
    pack = get_pack(code)
    for direction in TradeDirection:
        assert pack.declarations_for(direction) == ()
        for flow in TradeFlow:
            assert pack.declaration_for(direction, flow) is None


@pytest.mark.parametrize("code", SKELETONS)
def test_declaration_type_resolves_generic_codes_under_a_skeleton(code: str) -> None:
    pack = get_pack(code)
    export = declaration_type(pack, " export_declaration ")
    assert export is not None
    assert export.name == "Export declaration"
    imported = declaration_type(pack, "IMPORT_DECLARATION")
    assert imported is not None
    assert imported.direction is TradeDirection.IMPORT
    assert declaration_type(pack, "SHIPPING_BILL") is None


def test_declaration_type_does_not_mix_global_into_a_deep_pack() -> None:
    india = get_pack("IN")
    assert declaration_type(india, "EXPORT_DECLARATION") is None
    sb = declaration_type(india, "shipping_bill")
    assert sb is not None
    assert sb.code == "SHIPPING_BILL"


@pytest.mark.parametrize("code", SKELETONS)
def test_report_terms_under_a_skeleton_are_the_generic_ones(code: str) -> None:
    assert pack_terms(get_pack(code)) == pack_terms(GLOBAL)


@pytest.mark.parametrize("code", SKELETONS)
def test_the_customs_job_names_a_generic_type_under_a_skeleton(code: str) -> None:
    from app.services.customs_job_service import _type_name

    assert _type_name(code, "EXPORT_DECLARATION") == "Export declaration"
    assert _type_name(code, "NOT_A_TYPE") == "NOT_A_TYPE"
