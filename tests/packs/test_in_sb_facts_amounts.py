"""India shipping-bill facts carry the RoDTEP, drawback and IGST amounts the claims take (#703,
AC1), and the programmes say which fact opens a claim and which holds its amount."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from decimal import Decimal

from app.core.constants import TradeDirection
from app.core.customs_constants import CustomsEffect
from app.packs.customs import DeclarationInput, LineInput, declaration_type, facts_of
from app.packs.in_.programmes import DRAWBACK, IGST_REFUND, RODTEP
from app.packs.registry import get_pack

IN = get_pack("IN")
SB = declaration_type(IN, "SHIPPING_BILL")
LUT = {"sb_type": "drawback", "igst_status": "lut", "lut_arn": "AD2704260012345"}


def _line(no: int, data: dict[str, object]) -> LineInput:
    return LineInput(no, f"Item {no}", "09041110", Decimal("10"), "KGM", Decimal("100"), data)


def _bill(data: Mapping[str, object], *lines: LineInput) -> DeclarationInput:
    return DeclarationInput(
        direction=TradeDirection.EXPORT,
        number="4821937",
        declaration_date=date(2026, 12, 8),
        customs_office="INNSA1",
        value_basis="FOB",
        currency="USD",
        value=Decimal("200.00"),
        exchange_rate=Decimal("83.45"),
        base_value=Decimal("16690.00"),
        base_currency="INR",
        data=dict(data),
        lines=lines,
    )


def _facts(d: DeclarationInput) -> dict[str, object]:
    assert SB is not None
    return dict(facts_of(SB, d, frozenset({CustomsEffect.CLEARED})))


def test_amount_facts() -> None:
    lut = _bill(
        LUT,
        _line(
            1,
            {
                "scheme_code": "60",
                "rodtep": True,
                "rodtep_amount": "1000.00",
                "drawback": True,
                "drawback_serial_no": "0904A",
                "drawback_amount": "880.00",
            },
        ),
        _line(2, {"scheme_code": "60", "rodtep": True, "rodtep_amount": "234.50"}),
    )
    facts = _facts(lut)
    assert (facts["rodtep_amount"], facts["drawback_amount"]) == ("1234.50", "880.00")
    assert (facts["igst_amount"], facts["igst_paid"]) == (None, False)
    paid = _facts(
        _bill(
            {"sb_type": "dutiable", "igst_status": "igst_paid", "igst_amount": "18450"},
            _line(1, {"scheme_code": "00"}),
        )
    )
    assert (paid["igst_amount"], paid["igst_paid"]) == ("18450.00", True)
    # Present alongside the facts that were there before (never an exact set).
    assert {"rodtep_claimed", "drawback_claimed", "igst_status"} <= facts.keys()


def test_no_amounts_none() -> None:
    facts = _facts(_bill(LUT, _line(1, {"scheme_code": "60", "rodtep": True})))
    assert facts["rodtep_amount"] is None
    assert facts["drawback_amount"] is None
    assert facts["igst_amount"] is None
    assert facts["igst_paid"] is False
    # An IGST amount without IGST paid is not an amount paid.
    bond = _facts(
        _bill({**LUT, "igst_status": "bond", "igst_amount": "10.00"}, _line(1, {"rodtep": True}))
    )
    assert (bond["igst_amount"], bond["igst_paid"]) == (None, False)


def test_programmes_name_their_opening_and_amount_facts() -> None:
    hooks = {(p.code, p.opened_by_fact, p.claimed_amount_fact) for p in (RODTEP, DRAWBACK)}
    assert hooks == {
        ("RODTEP", "rodtep_claimed", "rodtep_amount"),
        ("DRAWBACK", "drawback_claimed", "drawback_amount"),
    }
    assert (IGST_REFUND.opened_by_fact, IGST_REFUND.claimed_amount_fact) == (
        "igst_paid",
        "igst_amount",
    )
    for p in (RODTEP, DRAWBACK, IGST_REFUND):
        assert p.opened_by_fact in p.declaration_fields
        assert p.claimed_amount_fact in p.declaration_fields
    # Other packs set no hooks (generic default).
    assert all(
        p.opened_by_fact is None and p.claimed_amount_fact is None
        for p in get_pack("_global").incentive_programs
    )
