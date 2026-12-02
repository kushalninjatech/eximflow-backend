"""Declarations generated documents print, from country packs (ADR 0124)."""

from __future__ import annotations

import dataclasses

import pytest

from app.core.constants import TradeDirection
from app.packs.base import DeclarationFacts, DocumentDeclaration
from app.packs.document_wording import declarations_for
from app.packs.registry import list_packs

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT
TRUE_AND_CORRECT = "global.ci.true_and_correct"


def facts(doc: str = "CI", direction: TradeDirection = EXPORT, **regs: str) -> DeclarationFacts:
    return DeclarationFacts(document_type=doc, trade_direction=direction, registrations=regs)


def codes(country: str | None, f: DeclarationFacts) -> list[str]:
    return [d.code for d in declarations_for(country, f)]


@pytest.mark.parametrize("country", [None, "_global", "US", "DE", "AE", "ZZ"])
def test_every_invoice_declares_true_and_correct(country: str | None) -> None:
    [declaration] = declarations_for(country, facts())
    assert declaration.code == TRUE_AND_CORRECT
    assert declaration.label == "declarations.ci_true_and_correct"
    assert declaration.text.startswith("We declare that this invoice shows the actual price")


def test_imports_print_the_global_declaration_too() -> None:
    assert codes(None, facts(direction=IMPORT)) == [TRUE_AND_CORRECT]


@pytest.mark.parametrize("doc", ["PI", "PL", "SI", "BC", "SHIPPING_ADVICE"])
def test_other_documents_declare_nothing_by_default(doc: str) -> None:
    assert codes("IN", facts(doc)) == []


def test_india_export_under_lut_quotes_the_arn() -> None:
    out = declarations_for("IN", facts(LUT="AD2704260012345"))
    assert [d.code for d in out] == [TRUE_AND_CORRECT, "in.ci.export_under_lut"]
    assert out[1].text == (
        "SUPPLY MEANT FOR EXPORT UNDER BOND OR LETTER OF UNDERTAKING WITHOUT PAYMENT OF"
        " INTEGRATED TAX (LUT ARN AD2704260012345)"
    )
    assert out[1].label is None  # statutory wording is never translated


def test_india_export_without_an_lut_is_on_payment_of_igst() -> None:
    out = declarations_for("IN", facts(IEC="0123456789"))
    assert [d.code for d in out] == [TRUE_AND_CORRECT, "in.ci.export_on_payment_of_igst"]
    assert out[1].text == "SUPPLY MEANT FOR EXPORT ON PAYMENT OF INTEGRATED TAX"


def test_india_imports_carry_no_gst_export_endorsement() -> None:
    assert codes("IN", facts(direction=IMPORT, LUT="AD2704260012345")) == [TRUE_AND_CORRECT]


def test_a_country_declaration_can_replace_a_global_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.packs import document_wording
    from app.packs.registry import get_pack

    replacing = DocumentDeclaration(
        code="us.ci.own",
        document_types=frozenset({"CI"}),
        text="OWN WORDING",
        replaces=(TRUE_AND_CORRECT,),
    )
    patched = dataclasses.replace(get_pack("US"), document_declarations=(replacing,))
    monkeypatch.setattr(document_wording, "get_pack", lambda _code: patched)
    assert [d.text for d in declarations_for("US", facts())] == ["OWN WORDING"]
    # Where it doesn't apply (a packing list), nothing is replaced and nothing printed.
    assert declarations_for("US", facts("PL")) == ()


def test_a_declaration_with_a_missing_registration_never_applies() -> None:
    d = DocumentDeclaration(code="x", document_types=frozenset({"CI"}), text="REG {RCMC}")
    assert d.placeholders() == ("RCMC",)
    assert not d.applies(facts())
    assert d.applies(facts(RCMC="R-1"))
    assert d.render(facts(RCMC="R-{LUT}")) == "REG R-{LUT}"


@pytest.mark.parametrize("pack", list_packs(), ids=lambda p: p.code)
def test_shipped_declarations_are_well_formed(pack: object) -> None:
    from app.packs.base import CountryPack

    assert isinstance(pack, CountryPack)
    seen: set[str] = set()
    for d in pack.document_declarations:
        assert d.code not in seen
        seen.add(d.code)
        assert d.document_types
        assert d.text.strip()
        assert d.directions
        if pack.code != "_global":
            assert d.sources, d.code  # statutory wording names its source
