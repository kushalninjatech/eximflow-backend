"""Pack-defined realisation stages and incentive blocker rules (ADR 0045)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.core.constants import TradeDirection
from app.packs.base import (
    BlockerAction,
    IncentiveFacts,
    RealisationFacts,
    RealisationScheme,
    RealisationStage,
    StageRecorder,
)
from app.packs.registry import get_pack, list_packs

IN = get_pack("IN")


def facts(programme: str, declaration: dict[str, object], **kw: object) -> IncentiveFacts:
    base: dict[str, object] = {
        "programme": programme,
        "declaration_ref": "SB-1234567",
        "declaration_date": date(2026, 11, 2),
        "declaration": declaration,
        "invoice_ref": "INV/26-27/0418",
        "invoice_amount": Decimal("12450.00"),
        "invoice_currency": "USD",
        "realised": False,
        "today": date(2026, 12, 1),
    }
    base.update(kw)
    return IncentiveFacts(**base)  # type: ignore[arg-type]


def codes(programme: str, declaration: dict[str, object], **kw: object) -> list[str]:
    program = IN.incentive_program(programme)
    assert program is not None
    return [b.code for b in program.blockers(facts(programme, declaration, **kw))]


CLEAN = {"invoice_value": "12450.00", "invoice_currency": "USD"}


def test_rodtep_clean_claim_has_no_blockers() -> None:
    assert codes("RODTEP", {**CLEAN, "rodtep_claimed": True}) == []


def test_rodtep_declaration_missing_on_shipping_bill() -> None:
    program = IN.incentive_program("rodtep")
    assert program is not None
    (blocker,) = program.blockers(facts("RODTEP", CLEAN))
    assert blocker.code == "rodtep_declaration_missing"
    assert blocker.action is BlockerAction.AMEND_DECLARATION
    assert blocker.correction


def test_invoice_vs_shipping_bill_value_mismatch() -> None:
    program = IN.incentive_program("RODTEP")
    assert program is not None
    declared = {"invoice_value": "12000.00", "invoice_currency": "USD", "rodtep_claimed": True}
    (blocker,) = program.blockers(facts("RODTEP", declared))
    assert blocker.code == "value_mismatch"
    assert blocker.action is BlockerAction.AMEND_DECLARATION
    assert "USD 12,000.00" in blocker.message
    assert "USD 12,450.00" in blocker.message


def test_value_within_one_unit_is_not_a_mismatch() -> None:
    declared = {"invoice_value": "12449.50", "invoice_currency": "USD", "rodtep_claimed": True}
    assert codes("RODTEP", declared) == []


def test_value_in_another_currency_is_a_mismatch() -> None:
    declared = {"invoice_value": "12450.00", "invoice_currency": "EUR", "rodtep_claimed": True}
    assert codes("RODTEP", declared) == ["value_mismatch"]


def test_value_not_stated_is_not_compared() -> None:
    assert codes("DRAWBACK", {"drawback_claimed": True}) == []


def test_float_declared_values_are_ignored() -> None:
    assert codes("DRAWBACK", {"drawback_claimed": True, "invoice_value": 1.5}) == []


def test_no_shipping_bill_blocks_everything_else() -> None:
    assert codes("RODTEP", {}, declaration_ref=None) == ["declaration_missing"]
    assert codes("EPCG", {}, declaration_ref=None) == ["declaration_missing"]


def test_igst_refund_waits_for_the_export_manifest() -> None:
    program = IN.incentive_program("IGST_REFUND")
    assert program is not None
    (blocker,) = program.blockers(facts("IGST_REFUND", CLEAN))
    assert blocker.code == "egm_pending"
    assert blocker.action is BlockerAction.NONE
    assert codes("IGST_REFUND", {**CLEAN, "egm_filed": True}) == []


def test_in_realisation_stages() -> None:
    scheme = IN.realisation_for(TradeDirection.EXPORT)
    assert scheme is not None
    assert [s.code for s in scheme.stages] == [
        "payment_received",
        "bank_advice",
        "ebrc_filed",
        "ebrc_issued",
    ]
    assert scheme.stages[0].recorded_by is StageRecorder.PAYMENT
    assert [s.code for s in scheme.stages if s.drafts_filing] == ["bank_advice"]
    assert IN.realisation_for(TradeDirection.IMPORT) is None
    assert scheme.index("ebrc_filed") == 2
    assert scheme.stage("nope") is None


def test_ebrc_draft_is_data_only() -> None:
    scheme = IN.realisation
    assert scheme is not None
    assert scheme.filing_draft is not None
    draft = scheme.filing_draft(
        RealisationFacts(
            invoice_ref="INV/26-27/0418",
            invoice_date=date(2026, 11, 1),
            invoice_currency="USD",
            invoice_amount=Decimal("12450.00"),
            realised_amount=Decimal("12405.00"),
            realised_on=date(2026, 11, 30),
            payment_reference="FT26332ABC01",
            bank_advice_ref="FIRA-0001",
            declaration_ref="SB-1234567",
            declaration_date=None,
            buyer_name="Rhein Chemie Synthetic GmbH",
            buyer_country="DE",
        )
    )
    assert draft["realised_value"] == "12405.00"
    assert draft["fira_number"] == "FIRA-0001"
    assert draft["shipping_bill_date"] is None
    assert all(v is None or isinstance(v, str) for v in draft.values())


@pytest.mark.parametrize("code", ["AQ", "_global", "US", "DE"])
def test_other_packs_declare_no_realisation(code: str) -> None:
    pack = get_pack(code)
    assert pack.realisation is None
    assert pack.realisation_for(TradeDirection.EXPORT) is None


def test_global_pack_has_no_programmes() -> None:
    pack = get_pack("AQ")
    assert pack.incentive_programs == ()
    assert pack.incentive_program("RODTEP") is None


def test_programmes_without_rules_have_no_blockers() -> None:
    """Without rules, claim types or an end date nothing blocks a claim (ADR 0126 adds those)."""
    plain = [
        p
        for pack in list_packs()
        for p in pack.incentive_programs
        if not p.rules and not p.claim_types and p.effective_to is None
    ]
    assert len(plain) > 30
    for program in plain:
        assert program.blockers(facts(program.code, {})) == ()


def test_pack_copy_never_says_agent() -> None:
    for pack in list_packs():
        for program in pack.incentive_programs:
            for rule in program.rules:
                blocker = rule(facts(program.code, {"invoice_value": "1"}, declaration_ref="X"))
                if blocker is not None:
                    assert "agent" not in blocker.message.lower()
        if pack.realisation:
            assert all("agent" not in s.name.lower() for s in pack.realisation.stages)


def test_scheme_must_start_with_payment_stage() -> None:
    with pytest.raises(ValueError, match="payment stage"):
        RealisationScheme(name="x", stages=(RealisationStage("a", "A"),))
    pay = RealisationStage("p", "P", StageRecorder.PAYMENT)
    with pytest.raises(ValueError, match="unique"):
        RealisationScheme(name="x", stages=(pay, pay))
