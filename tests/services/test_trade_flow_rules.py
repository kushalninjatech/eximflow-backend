"""Trade flow rules (#38, ADR 0301): the country rule per flow, the home-country declaration gate
on the rule engine's answer, and `CountryPack.declaration_for` defaults over every registered
pack. Pure: no database."""

from __future__ import annotations

import dataclasses

import pytest

from app.core.constants import TradeDirection, TradeFlow
from app.core.exceptions import UnprocessableError
from app.packs.base import CountryPack, DeclarationFacts, DeclarationType, DocumentDeclaration
from app.packs.registry import get_pack, list_packs
from app.rules.requirements import ShipmentFacts, required_documents
from app.rules.starter import starter_snapshots
from app.services.trade_flow import (
    HOME_DECLARATION_DOCUMENTS,
    ensure_trade_flow_countries,
    home_declaration_required,
    trade_flow_countries_ok,
    without_home_declaration,
)

HOME = "HK"

# ---------------------------------------------------------------- AC3: the country rule


@pytest.mark.parametrize(
    ("flow", "origin", "destination", "ok"),
    [
        # direct: anything goes (today's behaviour, never checked)
        (TradeFlow.DIRECT, "HK", "US", True),
        (TradeFlow.DIRECT, None, "US", True),
        (TradeFlow.DIRECT, "CN", "HK", True),
        # re-export: the goods come from outside home; the destination is free
        (TradeFlow.RE_EXPORT, "CN", "US", True),
        (TradeFlow.RE_EXPORT, "CN", "HK", True),
        (TradeFlow.RE_EXPORT, "HK", "US", False),
        (TradeFlow.RE_EXPORT, "hk", "US", False),
        (TradeFlow.RE_EXPORT, None, "US", False),
        # transshipment: foreign origin and foreign destination
        (TradeFlow.TRANSSHIPMENT, "CN", "US", True),
        (TradeFlow.TRANSSHIPMENT, "HK", "US", False),
        (TradeFlow.TRANSSHIPMENT, "CN", "HK", False),
        (TradeFlow.TRANSSHIPMENT, None, "US", False),
        # merchant: neither leg touches home
        (TradeFlow.MERCHANT, "CN", "US", True),
        (TradeFlow.MERCHANT, "HK", "US", False),
        (TradeFlow.MERCHANT, "CN", "HK", False),
        (TradeFlow.MERCHANT, None, "US", False),
    ],
)
def test_ac3_country_rules(flow: TradeFlow, origin: str | None, destination: str, ok: bool) -> None:
    assert trade_flow_countries_ok(flow, origin=origin, destination=destination, home=HOME) is ok
    if ok:
        ensure_trade_flow_countries(flow, origin=origin, destination=destination, home=HOME)
        return
    with pytest.raises(UnprocessableError) as caught:
        ensure_trade_flow_countries(flow, origin=origin, destination=destination, home=HOME)
    assert caught.value.details is not None
    assert caught.value.details["code"] == "trade_flow_countries"
    assert caught.value.message == (
        "For this trade flow the origin and destination must be outside your home country."
    )


def test_ac3_unknown_home_country_only_needs_an_origin() -> None:
    assert trade_flow_countries_ok(TradeFlow.MERCHANT, origin="CN", destination="US", home=None)
    assert not trade_flow_countries_ok(TradeFlow.MERCHANT, origin=None, destination="US", home=None)


# ---------------------------------------------------------------- AC5: the declaration gate


def _required(flow: TradeFlow, direction: TradeDirection, origin: str, dest: str) -> set[str]:
    facts = ShipmentFacts(
        trade_direction=direction, origin_country=origin, destination_country=dest
    )
    wanted = {d.document_type_code: d for d in required_documents(facts, starter_snapshots())}
    return set(without_home_declaration(wanted, get_pack(HOME), direction, flow))


def test_ac5_merchant_needs_no_home_declaration() -> None:
    # A Hong Kong trader sells Chinese goods to the US: no HK export declaration.
    merchant = _required(TradeFlow.MERCHANT, TradeDirection.EXPORT, "CN", "US")
    direct = _required(TradeFlow.DIRECT, TradeDirection.EXPORT, "CN", "US")
    assert "EXPORT_DECL" in direct
    assert "EXPORT_DECL" not in merchant
    # Nothing else changes.
    assert direct - merchant == {"EXPORT_DECL"}


@pytest.mark.parametrize("direction", list(TradeDirection))
def test_ac5_transshipment_needs_no_home_declaration_either_way(
    direction: TradeDirection,
) -> None:
    code = HOME_DECLARATION_DOCUMENTS[direction]
    assert code in _required(TradeFlow.DIRECT, direction, "CN", "US")
    assert code not in _required(TradeFlow.TRANSSHIPMENT, direction, "CN", "US")
    assert code not in _required(TradeFlow.MERCHANT, direction, "CN", "US")


@pytest.mark.parametrize("direction", list(TradeDirection))
def test_ac5_direct_and_re_export_keep_the_home_declaration(direction: TradeDirection) -> None:
    for pack in list_packs():
        assert home_declaration_required(pack, direction, TradeFlow.DIRECT)
        assert home_declaration_required(pack, direction, TradeFlow.RE_EXPORT)
    origin, dest = ("IN", "DE") if direction is TradeDirection.EXPORT else ("DE", "IN")
    facts = ShipmentFacts(
        trade_direction=direction, origin_country=origin, destination_country=dest
    )
    wanted = {d.document_type_code: d for d in required_documents(facts, starter_snapshots())}
    for flow in (TradeFlow.DIRECT, TradeFlow.RE_EXPORT):
        assert without_home_declaration(wanted, get_pack("IN"), direction, flow) == wanted
    assert HOME_DECLARATION_DOCUMENTS[direction] in wanted


def test_ac5_direct_keeps_the_declaration_even_when_a_pack_names_none() -> None:
    """A pack with no declaration types yet states nothing: `direct` and `re_export` stay as
    today (like every pack that names one); merchant trade and transshipment take the default."""
    bare = dataclasses.replace(get_pack("_global"), declarations=())
    wanted = {"EXPORT_DECL": 1, "CI": 2}
    for flow in (TradeFlow.DIRECT, TradeFlow.RE_EXPORT):
        assert without_home_declaration(wanted, bare, TradeDirection.EXPORT, flow) == wanted
    for flow in (TradeFlow.MERCHANT, TradeFlow.TRANSSHIPMENT):
        assert without_home_declaration(wanted, bare, TradeDirection.EXPORT, flow) == {"CI": 2}


def test_ac5_a_pack_that_takes_no_re_export_declaration_drops_it() -> None:
    """A pack that names declarations and answers None for re-export is honoured."""

    @dataclasses.dataclass(frozen=True, slots=True)
    class NoReExportDeclaration(CountryPack):
        def declaration_for(
            self, direction: TradeDirection, flow: TradeFlow
        ) -> DeclarationType | None:
            if flow is TradeFlow.RE_EXPORT:
                return None
            return CountryPack.declaration_for(self, direction, flow)

    base = get_pack("_global")
    pack = NoReExportDeclaration(
        **{f.name: getattr(base, f.name) for f in dataclasses.fields(base)}
    )
    wanted = {"EXPORT_DECL": 1, "CI": 2}
    assert without_home_declaration(wanted, pack, TradeDirection.EXPORT, TradeFlow.RE_EXPORT) == {
        "CI": 2
    }
    assert without_home_declaration(wanted, pack, TradeDirection.EXPORT, TradeFlow.DIRECT) == (
        wanted
    )


def test_ac5_a_pack_that_declares_merchant_trade_keeps_the_requirement() -> None:
    """A pack's own answer wins over the default (country tickets override `declaration_for`)."""

    @dataclasses.dataclass(frozen=True, slots=True)
    class DeclaresEverything(CountryPack):
        def declaration_for(
            self, direction: TradeDirection, flow: TradeFlow
        ) -> DeclarationType | None:
            return next(iter(self.declarations_for(direction)), None)

    base = get_pack("_global")
    pack = DeclaresEverything(**{f.name: getattr(base, f.name) for f in dataclasses.fields(base)})
    wanted = {"EXPORT_DECL": 1, "CI": 2}
    assert without_home_declaration(wanted, pack, TradeDirection.EXPORT, TradeFlow.MERCHANT) == (
        wanted
    )


# ---------------------------------------------------------------- AC6: declaration_for defaults


# Packs below Deep may name no declaration yet (#374, ADR 0300): the defaults hold for every pack
# that names one, and a pack that names none answers None (the last test of this block).
DECLARING = [(p, d) for d in TradeDirection for p in list_packs() if p.declarations_for(d)]


def test_ac6_global_declares_both_directions() -> None:
    """The fallback every country without a pack gets names both, so DECLARING is never empty."""
    pack = get_pack("_global")
    assert all(pack.declarations_for(d) for d in TradeDirection)
    assert all((pack, d) in DECLARING for d in TradeDirection)


@pytest.mark.parametrize(
    ("pack", "direction"), DECLARING, ids=[f"{d.value}-{p.code}" for p, d in DECLARING]
)
def test_ac6_declaration_for_defaults(pack: CountryPack, direction: TradeDirection) -> None:
    first = pack.declarations_for(direction)[0]
    assert pack.declaration_for(direction, TradeFlow.DIRECT) is first
    assert pack.declaration_for(direction, TradeFlow.RE_EXPORT) is first
    assert pack.declaration_for(direction, TradeFlow.MERCHANT) is None
    assert pack.declaration_for(direction, TradeFlow.TRANSSHIPMENT) is None
    assert first.direction is direction


@pytest.mark.parametrize("country", ["DE", "FR", "XI"])
def test_ac6_declaration_for_on_eu_member_states(country: str) -> None:
    pack = get_pack(country)
    export = pack.declarations_for(TradeDirection.EXPORT)[0]
    assert pack.declaration_for(TradeDirection.EXPORT, TradeFlow.DIRECT) is export
    assert pack.declaration_for(TradeDirection.EXPORT, TradeFlow.MERCHANT) is None


@pytest.mark.parametrize("direction", list(TradeDirection))
def test_ac6_declaration_for_without_declarations_is_none(direction: TradeDirection) -> None:
    """A synthetic pack with none, plus every registered pack that names none for the direction."""
    bare = [dataclasses.replace(get_pack("_global"), declarations=())]
    bare += [p for p in list_packs() if not p.declarations_for(direction)]
    for pack in bare:
        for flow in TradeFlow:
            assert pack.declaration_for(direction, flow) is None, (pack.code, flow)


# ---------------------------------------------------------------- document declarations


def test_declaration_facts_carry_an_optional_trade_flow() -> None:
    facts = DeclarationFacts(document_type="CI", trade_direction=TradeDirection.EXPORT)
    assert facts.trade_flow is None
    re_export = DocumentDeclaration(
        code="test.ci.re_export",
        document_types=frozenset({"CI"}),
        text="Re-export of goods of foreign origin.",
        when=lambda f: f.trade_flow is TradeFlow.RE_EXPORT,
    )
    assert not re_export.applies(facts)
    assert re_export.applies(dataclasses.replace(facts, trade_flow=TradeFlow.RE_EXPORT))
    assert not re_export.applies(dataclasses.replace(facts, trade_flow=TradeFlow.MERCHANT))
