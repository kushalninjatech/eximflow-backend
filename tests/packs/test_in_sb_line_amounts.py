"""India shipping-bill items carry the RoDTEP and drawback amounts (ticket #701, AC4)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.core.constants import TradeDirection
from app.packs.customs import (
    DeclarationInput,
    IssueSeverity,
    LineInput,
    declaration_type,
    validate_declaration,
)
from app.packs.registry import get_pack

IN = get_pack("IN")
SB = declaration_type(IN, "SHIPPING_BILL")

GOOD = {
    "scheme_code": "19",
    "rodtep": True,
    "rodtep_amount": "1234.50",
    "drawback": True,
    "drawback_serial_no": "0904A",
    "drawback_amount": "880",
}


def _bill(**line_data: object) -> DeclarationInput:
    return DeclarationInput(
        direction=TradeDirection.EXPORT,
        number="1234567",
        declaration_date=date(2026, 11, 20),
        customs_office="INNSA1",
        value_basis="FOB",
        currency="USD",
        value=Decimal("12400.00"),
        exchange_rate=Decimal("83.45"),
        base_value=Decimal("1034780.00"),
        base_currency="INR",
        data={"sb_type": "drawback", "igst_status": "lut", "lut_arn": "AD2704260012345"},
        lines=(
            LineInput(
                1, "Black pepper whole", "09041110", Decimal("950"), "KGM", Decimal("11875"),
                dict(line_data),
            ),
        ),
    )  # fmt: skip


def _errors(d: DeclarationInput) -> list[tuple[str, str]]:
    assert SB is not None
    issues, _, _ = validate_declaration(IN, SB, d)
    return [(i.field, i.code) for i in issues if i.severity is IssueSeverity.ERROR]


def test_amounts_accepted() -> None:
    assert SB is not None
    d = _bill(**GOOD)
    assert _errors(d) == []
    _, _, lines = validate_declaration(IN, SB, d)
    data = lines[0]
    assert (data["rodtep_amount"], data["drawback_amount"]) == ("1234.50", "880")


def test_amount_must_be_decimal() -> None:
    errors = _errors(_bill(**{**GOOD, "rodtep_amount": "twelve"}))
    assert ("lines.1.data.rodtep_amount", "field_invalid") in errors
    errors = _errors(_bill(**{**GOOD, "drawback_amount": "-5"}))
    assert ("lines.1.data.drawback_amount", "field_invalid") in errors
