"""Declaration schemas (ADR 0098): the generic schemas, the IN shipping bill and bill of entry."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.core.constants import TradeDirection
from app.core.customs_constants import CustomsEffect, FieldKind
from app.packs.customs import (
    GENERIC_EXPORT,
    GENERIC_IMPORT,
    DeclarationInput,
    FieldSpec,
    IssueSeverity,
    LineInput,
    declaration_type,
    facts_of,
    schema_for,
    validate_declaration,
)
from app.packs.registry import get_pack

IN = get_pack("IN")
SB = declaration_type(IN, "SHIPPING_BILL")
BOE = declaration_type(IN, "bill_of_entry")


def _sb(**overrides: Any) -> DeclarationInput:
    base = DeclarationInput(
        direction=TradeDirection.EXPORT,
        number="1234567",
        declaration_date=date(2026, 11, 20),
        customs_office="INNSA1",
        value_basis="FOB",
        currency="USD",
        value=Decimal("45000.50"),
        exchange_rate=Decimal("84.10"),
        base_value=Decimal("3784542.05"),
        base_currency="INR",
        data={"sb_type": "drawback", "igst_status": "lut", "lut_arn": "AD2704260012345"},
        lines=(
            LineInput(
                1,
                "Synthetic resin",
                "39073000",
                Decimal("20000"),
                "KGM",
                Decimal("45000.50"),
                {"scheme_code": "19", "rodtep": True, "drawback_serial_no": "390701"},
            ),
        ),
    )
    return replace(base, **overrides)


def _line(**data: Any) -> LineInput:
    return LineInput(1, "Synthetic resin", "39073000", data=data)


def _codes(d: DeclarationInput, dtype: Any = SB) -> list[str]:
    assert dtype is not None
    issues, _, _ = validate_declaration(IN, dtype, d)
    return [i.code for i in issues if i.severity is IssueSeverity.ERROR]


def _warnings(d: DeclarationInput) -> list[str]:
    assert SB is not None
    issues, _, _ = validate_declaration(IN, SB, d)
    return [i.code for i in issues if i.severity is IssueSeverity.WARNING]


def test_in_pack_types_carry_schemas() -> None:
    assert SB is not None
    assert BOE is not None
    assert SB.direction is TradeDirection.EXPORT
    assert BOE.direction is TradeDirection.IMPORT
    assert schema_for(SB).value_basis == "FOB"
    assert {e.code for e in schema_for(SB).events} == {"leo", "egm", "amendment"}
    assert {e.code for e in schema_for(BOE).events} == {"ooc", "amendment"}
    assert schema_for(SB).event("LEO") is not None


def test_a_valid_shipping_bill_has_no_issues_and_normalises_data() -> None:
    assert SB is not None
    issues, data, lines = validate_declaration(IN, SB, _sb())
    assert issues == ()
    assert data["lut_arn"] == "AD2704260012345"
    assert lines[0] == {"scheme_code": "19", "rodtep": True, "drawback_serial_no": "390701"}


def test_types_without_a_schema_use_the_generic_one_for_their_direction() -> None:
    # The global pack's types never get a schema (country packs do, ticket by ticket: AE #114).
    ae = get_pack("_global")
    export = ae.declarations_for(TradeDirection.EXPORT)[0]
    assert schema_for(export) is GENERIC_EXPORT
    assert schema_for(ae.declarations_for(TradeDirection.IMPORT)[0]) is GENERIC_IMPORT
    assert {e.code for e in GENERIC_EXPORT.events} == {"release", "exit", "amendment"}
    assert "exit" not in {e.code for e in GENERIC_IMPORT.events}
    d = DeclarationInput(direction=TradeDirection.EXPORT, base_currency="USD", data={"x": 1})
    issues, _, _ = validate_declaration(ae, export, d)
    assert [i.code for i in issues] == ["field_unknown"]


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"number": "12A4567"}, "number_format"),
        ({"declaration_date": None}, "number_and_date"),
        ({"number": None}, "number_and_date"),
        ({"customs_office": "NSA1"}, "office_format"),
        ({"customs_office": None}, "office_required"),
        ({"exchange_rate": None}, "rate_required"),
        ({"base_value": Decimal("3700000")}, "base_value_mismatch"),
        ({"data": {"igst_status": "lut", "lut_arn": "AD2704260012345"}}, "field_required"),
        ({"data": {"sb_type": "free", "igst_status": "lut"}}, "lut_arn_required"),
        ({"data": {"sb_type": "free", "igst_status": "maybe"}}, "field_invalid"),
        ({"data": {"sb_type": "drawback", "igst_status": "igst_paid"}}, "igst_amount_required"),
        (
            {
                "data": {
                    "sb_type": "drawback",
                    "igst_status": "bond",
                    "igst_amount": "100",
                }
            },
            "igst_amount_unexpected",
        ),
        (
            {"data": {"sb_type": "drawback", "igst_status": "lut", "lut_arn": "12"}},
            "field_invalid",
        ),
        (
            {"data": {"sb_type": "drawback", "igst_status": "not_applicable", "colour": "red"}},
            "field_unknown",
        ),
        ({"lines": (_line(scheme_code="19"),)}, "drawback_serial_required"),
        ({"lines": (_line(drawback=True),)}, "drawback_serial_required"),
        ({"lines": (_line(scheme_code="03"),)}, "licence_required"),
        ({"lines": (_line(licence_type="AA"),)}, "licence_incomplete"),
        ({"lines": (_line(licence_number="0310012345"),)}, "licence_incomplete"),
        ({"lines": (_line(rodtep="yes"),)}, "field_invalid"),
        ({"lines": (_line(scheme_code="1"),)}, "field_invalid"),
        ({"lines": (LineInput(1, "Resin", "3907"),)}, "tariff_code"),
        ({"lines": (_line(), _line())}, "line_duplicate"),
    ],
)
def test_invalid_shipping_bills_are_refused(overrides: dict[str, Any], code: str) -> None:
    assert code in _codes(_sb(**overrides))


def test_a_free_shipping_bill_cannot_claim_drawback() -> None:
    free = {"sb_type": "free", "igst_status": "not_applicable"}
    lines = (_line(scheme_code="00", drawback=True, drawback_serial_no="390701"),)
    codes = _codes(_sb(data=free, lines=lines))
    assert "free_with_drawback" in codes
    assert "free_sb_with_drawback" in codes


def test_rules_wait_for_typed_fields() -> None:
    # A type error in a field: the cross-field rules don't run on half-typed data.
    codes = _codes(_sb(data={"sb_type": "drawback", "igst_status": 3}))
    assert codes == ["field_invalid"]


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"number": "123456"}, "number_unusual"),
        ({"lines": (_line(scheme_code="77"),)}, "scheme_code_unknown"),
        ({"value": Decimal("50000")}, "lines_total_mismatch"),
    ],
)
def test_unusual_values_warn_without_blocking(overrides: dict[str, Any], code: str) -> None:
    d = _sb(**overrides)
    if "value" in overrides:
        d = replace(d, base_value=overrides["value"] * d.exchange_rate)  # type: ignore[operator]
    assert code in _warnings(d)
    assert code not in _codes(d)


def test_a_draft_without_number_or_values_is_fine() -> None:
    d = DeclarationInput(
        direction=TradeDirection.EXPORT,
        base_currency="INR",
        data={"sb_type": "free", "igst_status": "not_applicable"},
    )
    assert _codes(d) == []


def test_same_currency_needs_no_rate() -> None:
    d = _sb(currency="INR", exchange_rate=None, base_value=None, value=Decimal("45000.50"))
    assert "rate_required" not in _codes(d)


def test_base_value_within_tolerance_passes() -> None:
    d = _sb(base_value=Decimal("3784542.05") + Decimal("0.99"))
    assert _codes(d) == []


def test_igst_paid_with_amount_passes() -> None:
    d = _sb(data={"sb_type": "drawback", "igst_status": "igst_paid", "igst_amount": 12500})
    assert _codes(d) == []
    _, data, _ = validate_declaration(IN, SB, d)  # type: ignore[arg-type]
    assert data["igst_amount"] == "12500"


def test_shipping_bill_facts_feed_incentives() -> None:
    assert SB is not None
    facts = facts_of(SB, _sb(), frozenset({CustomsEffect.CLEARED}))
    assert facts["rodtep_claimed"] is True
    assert facts["drawback_claimed"] is True
    assert facts["leo_granted"] is True
    assert facts["egm_filed"] is False
    assert facts["igst_status"] == "lut"
    exited = facts_of(SB, _sb(), frozenset({CustomsEffect.CLEARED, CustomsEffect.EXITED}))
    assert exited["egm_filed"] is True


def test_generic_types_have_no_facts() -> None:
    export = get_pack("_global").declarations_for(TradeDirection.EXPORT)[0]
    d = DeclarationInput(direction=TradeDirection.EXPORT, base_currency="USD")
    assert facts_of(export, d, frozenset()) == {}


def test_bill_of_entry_validates_its_header() -> None:
    d = DeclarationInput(
        direction=TradeDirection.IMPORT,
        number="7654321",
        declaration_date=date(2026, 11, 2),
        customs_office="INMAA1",
        base_currency="INR",
        data={"boe_type": "home_consumption", "iec": "AAPFU0939F"},
    )
    assert _codes(d, BOE) == []
    assert "field_invalid" in _codes(replace(d, data={"boe_type": "x"}), BOE)


@pytest.mark.parametrize(
    ("kind", "value", "ok"),
    [
        (FieldKind.DATE, "2026-11-30", True),
        (FieldKind.DATE, "30/11/2026", False),
        (FieldKind.DECIMAL, "-1", False),
        (FieldKind.DECIMAL, "NaN", False),
        (FieldKind.DECIMAL, "abc", False),
        (FieldKind.DECIMAL, True, False),
        (FieldKind.TEXT, 5, False),
        (FieldKind.TEXT, "x" * 201, False),
        (FieldKind.TEXT, "  spaced   out ", True),
    ],
)
def test_field_kinds_coerce_or_refuse(kind: FieldKind, value: object, ok: bool) -> None:
    from app.packs.customs import _fields

    spec = FieldSpec("f", "Field", kind)
    data, issues = _fields((spec,), {"f": value}, "data")
    assert (not issues) is ok
    if ok and kind is FieldKind.TEXT:
        assert data["f"] == "spaced out"
