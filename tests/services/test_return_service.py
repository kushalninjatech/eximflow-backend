"""Return rules that need no database (#294, ADR 0413): quantities in either of a line's units as
exact fractions, the returned value, totals, the status table, who may agree, the re-import line,
the pack hook's `_global` default, the request schemas, and the registries the feature extends."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from fractions import Fraction

import pytest
from pydantic import ValidationError

from app.core import copy
from app.core.exceptions import ConflictError
from app.core.numbering import DEFAULT_SERIES, NumberingReset, render
from app.core.order_constants import RETURN_TRANSITIONS, ReturnStatus
from app.core.permissions import Permission
from app.core.subjects import SUBJECTS, TASK_SUBJECTS, SubjectType
from app.models.shipment import ShipmentLine
from app.packs.base import ReimportFacts, ReimportRelief
from app.packs.registry import get_pack
from app.repositories.trade_return import ReturnedQuantity
from app.schemas.shipment import ShipmentRead
from app.schemas.trade_return import ReturnCreate, ReturnLineIn, ReturnTransition, ReturnUpdate
from app.services.return_service import (
    ReimportShipmentCreate,
    available_in,
    line_value,
    measure_of,
    needed_permission,
    next_step,
    reimport_line,
    relief_block,
    returned_share,
    share_of,
    totals_of,
    transition_allowed,
)

S = ReturnStatus


def drums(**kw: object) -> ShipmentLine:
    """10 drums of 160 kg, EUR 4,800 (synthetic)."""
    values: dict[str, object] = {
        "id": uuid.uuid4(),
        "shipment_id": uuid.uuid4(),
        "line_no": 1,
        "product_id": uuid.uuid4(),
        "description": "Polyol blend, 160 kg drums",
        "hs_code": "390720",
        "quantity": Decimal("1600"),
        "quantity_unit": "KGM",
        "packages_count": 10,
        "package_type": "DR",
        "value_amount": Decimal("4800"),
        "value_currency": "EUR",
        "origin_country": "IN",
        **kw,
    }
    return ShipmentLine(**values)


def facts(**kw: object) -> ReimportFacts:
    values: dict[str, object] = {
        "importing_country": "IN",
        "exported_to": "DE",
        "export_declaration_number": "1234567",
        "export_declaration_date": date(2026, 10, 1),
        "reimported_on": date(2026, 12, 5),
        "resolution": "credit_note",
        "reasons": ("damage",),
        **kw,
    }
    return ReimportFacts(**values)  # type: ignore[arg-type]


# ---------------------------------------------------------------- quantities


def test_a_line_is_counted_in_its_quantity_unit_or_its_package_type() -> None:
    line = drums()
    assert measure_of(line, "KGM") == Decimal("1600")
    assert measure_of(line, "DR") == Decimal("10")
    assert measure_of(line, "BG") is None
    assert measure_of(drums(packages_count=None), "DR") is None


def test_shares_are_exact_fractions_in_either_unit() -> None:
    line = drums()
    assert share_of(line, Decimal("2"), "DR") == Fraction(1, 5)
    assert share_of(line, Decimal("320"), "KGM") == Fraction(1, 5)
    assert share_of(line, Decimal("1"), "BG") is None


def test_earlier_returns_add_up_across_units_and_lines() -> None:
    line = drums()
    other = uuid.uuid4()
    earlier = [
        ReturnedQuantity(line.id, Decimal("2"), "DR"),
        ReturnedQuantity(line.id, Decimal("160"), "KGM"),
        ReturnedQuantity(other, Decimal("5"), "DR"),  # another line: ignored
    ]
    used = returned_share(line, earlier)
    assert used == Fraction(3, 10)
    assert available_in(line, "DR", used) == Decimal("7.0000")
    assert available_in(line, "KGM", used) == Decimal("1120.0000")


def test_available_rounds_down_never_up() -> None:
    line = drums(packages_count=3, quantity=Decimal("1"), quantity_unit="KGM")
    used = Fraction(1, 3)
    assert available_in(line, "KGM", used) == Decimal("0.6666")


def test_the_returned_value_is_the_lines_share_rounded_once() -> None:
    line = drums()
    assert line_value(line, Decimal("2"), "DR") == Decimal("960.00")
    assert line_value(line, Decimal("1"), "KGM") == Decimal("3.00")
    odd = drums(value_amount=Decimal("100"), packages_count=3)
    assert line_value(odd, Decimal("1"), "DR") == Decimal("33.33")
    assert line_value(drums(value_amount=None, value_currency=None), Decimal("2"), "DR") is None
    assert line_value(line, Decimal("2"), "BG") is None


def test_totals_sum_valued_lines_and_are_null_without_values() -> None:
    totals = totals_of([(Decimal("960"), "EUR"), (None, None), (Decimal("40.5"), "EUR")])
    assert totals.value == Decimal("1000.5")
    assert totals.currency == "EUR"
    empty = totals_of([(None, None)])
    assert empty.value is None
    assert empty.currency is None


# ---------------------------------------------------------------- status and permissions


@pytest.mark.parametrize(
    ("status", "to", "allowed"),
    [
        ("open", "cancelled", True),
        ("open", "agreed", False),  # only through POST …/agree
        ("open", "in_transit", False),
        ("open", "closed", False),
        ("agreed", "in_transit", True),
        ("agreed", "closed", True),
        ("agreed", "cancelled", True),
        ("agreed", "received", False),
        ("in_transit", "received", True),
        ("in_transit", "closed", False),
        ("in_transit", "cancelled", False),
        ("received", "closed", True),
        ("received", "cancelled", False),
        ("closed", "cancelled", False),
        ("cancelled", "open", False),
    ],
)
def test_the_status_table(status: str, to: str, allowed: bool) -> None:
    assert transition_allowed(status, to) is allowed


def test_terminal_statuses_go_nowhere() -> None:
    assert not RETURN_TRANSITIONS[S.CLOSED]
    assert not RETURN_TRANSITIONS[S.CANCELLED]


def test_a_credit_note_needs_finance_write_and_others_trade_write() -> None:
    assert needed_permission("credit_note") is Permission.FINANCE_WRITE
    for resolution in ("replacement", "repair", "discount_kept", "write_off"):
        assert needed_permission(resolution) is Permission.TRADE_WRITE


def test_replacement_and_repair_say_what_to_do_next_once_agreed() -> None:
    assert next_step("replacement", "agreed") == copy.RETURNS["next_replacement"]
    assert next_step("repair", "received") == copy.RETURNS["next_repair"]
    assert next_step("replacement", "open") is None
    assert next_step("credit_note", "agreed") is None
    assert next_step("replacement", "cancelled") is None


# ---------------------------------------------------------------- the re-import


def test_a_reimport_line_in_packages_carries_the_quantity_share_and_value() -> None:
    line = drums()
    made = reimport_line(line, Decimal("2"), "DR")
    assert made.quantity == Decimal("320.0000")
    assert made.quantity_unit == "KGM"
    assert made.packages_count == 2
    assert made.package_type == "DR"
    assert made.value_amount == Decimal("960.00")
    assert made.value_currency == "EUR"
    assert made.product_id == line.product_id
    assert made.hs_code == "390720"


def test_a_reimport_line_keeps_packages_only_when_whole() -> None:
    made = reimport_line(drums(), Decimal("100"), "KGM")
    assert made.quantity == Decimal("100.0000")
    assert made.packages_count is None
    assert made.package_type is None
    unvalued = reimport_line(drums(value_amount=None, value_currency=None), Decimal("1"), "DR")
    assert unvalued.value_amount is None
    assert unvalued.value_currency is None


def test_the_global_pack_invents_no_relief() -> None:
    pack = get_pack("_global")
    assert pack.reimport_reliefs == ()
    assert pack.reimport_relief(facts()) is None
    assert relief_block(None) is None


def test_a_pack_relief_applies_within_its_time_limit() -> None:
    relief = ReimportRelief(
        code="RGR",
        name="Returned goods relief (synthetic)",
        declaration_type="IMPORT",
        within_months=36,
        conditions=("Proof of export",),
        sources=("https://example.test/returned-goods",),
    )
    assert relief.applies(facts())
    assert not relief.applies(facts(reimported_on=date(2030, 1, 1)))
    assert not relief.applies(facts(export_declaration_date=None))
    pack = get_pack("_global")
    from dataclasses import replace

    with_relief = replace(pack, reimport_reliefs=(relief,))
    assert with_relief.reimport_relief(facts()) is relief
    block = relief_block(relief)
    assert block is not None
    assert block["code"] == "RGR"
    assert block["conditions"] == ["Proof of export"]


def test_a_pack_relief_must_cite_sources() -> None:
    with pytest.raises(ValueError, match="sources"):
        ReimportRelief(code="X", name="X")
    with pytest.raises(ValueError, match="within_months"):
        ReimportRelief(code="X", name="X", within_months=0, sources=("https://example.test",))


def test_reimport_create_is_not_the_public_shipment_create() -> None:
    assert "reimport_of" in ReimportShipmentCreate.model_fields
    assert "entity_id" in ReimportShipmentCreate.model_fields
    assert "reimport_of" in ShipmentRead.model_fields
    from app.schemas.shipment import ShipmentCreate

    assert "reimport_of" not in ShipmentCreate.model_fields


# ---------------------------------------------------------------- schemas


def test_a_line_names_exactly_one_source() -> None:
    sid = uuid.uuid4()
    ok = ReturnLineIn(shipment_line_id=sid, quantity=Decimal("2"), unit="dr", reason="damage")
    assert ok.unit == "DR"
    with pytest.raises(ValidationError):
        ReturnLineIn(quantity=Decimal("2"), unit="DR", reason="damage")
    with pytest.raises(ValidationError):
        ReturnLineIn(
            shipment_line_id=sid,
            invoice_line_id=uuid.uuid4(),
            quantity=Decimal("2"),
            unit="DR",
            reason="damage",
        )


@pytest.mark.parametrize("quantity", ["0", "-1", "1.00001"])
def test_a_line_quantity_is_positive_with_four_decimals(quantity: str) -> None:
    with pytest.raises(ValidationError):
        ReturnLineIn(
            shipment_line_id=uuid.uuid4(), quantity=Decimal(quantity), unit="DR", reason="damage"
        )


def test_create_needs_lines_and_refuses_floats_and_unknown_fields() -> None:
    base = {
        "buyer_id": str(uuid.uuid4()),
        "shipment_id": str(uuid.uuid4()),
        "resolution": "credit_note",
    }
    with pytest.raises(ValidationError):
        ReturnCreate.model_validate({**base, "lines": []})
    line = {"shipment_line_id": str(uuid.uuid4()), "unit": "DR", "reason": "damage"}
    with pytest.raises(ValidationError):
        ReturnCreate.model_validate({**base, "lines": [{**line, "quantity": 2.5}]})
    with pytest.raises(ValidationError):
        ReturnCreate.model_validate({**base, "lines": [{**line, "quantity": "2"}], "extra": 1})
    made = ReturnCreate.model_validate({**base, "lines": [{**line, "quantity": "2"}]})
    assert made.physical_return is False
    assert ReturnUpdate.model_validate({}).model_fields_set == set()


def test_transitions_take_only_the_moves_a_person_makes() -> None:
    for to in ("in_transit", "received", "closed", "cancelled"):
        assert ReturnTransition.model_validate({"to": to}).to == to
    for to in ("open", "agreed"):
        with pytest.raises(ValidationError):
            ReturnTransition.model_validate({"to": to})


# ---------------------------------------------------------------- registries


def test_the_return_series_numbers_ret_yy_seq() -> None:
    template, reset = DEFAULT_SERIES["return"]
    assert reset is NumberingReset.CALENDAR_YEAR
    assert render(template, 1, date(2026, 12, 5), 4) == "RET-26-0001"


def test_return_is_a_trade_subject_with_labels() -> None:
    assert SubjectType.RETURN.value == "return"
    spec = SUBJECTS[SubjectType.RETURN]
    assert spec.read is Permission.TRADE_READ
    assert spec.write is Permission.TRADE_WRITE
    assert SubjectType.RETURN in TASK_SUBJECTS
    assert copy.SUBJECT_LABELS["return"]
    assert set(copy.RETURN_EVENTS) <= set(copy.EVENT_LINES)
    assert set(copy.RETURN_RESOLUTION_LABELS) >= {
        "credit_note",
        "replacement",
        "repair",
        "discount_kept",
        "write_off",
    }


def test_return_copy_never_says_agent() -> None:
    texts = [
        *copy.RETURNS.values(),
        *copy.RETURN_EVENTS.values(),
        *copy.RETURN_REASON_LABELS.values(),
        *copy.RETURN_RESOLUTION_LABELS.values(),
    ]
    assert not [t for t in texts if "agent" in t.lower()]


# ---------------------------------------------------------------- review round: edited lines


def test_an_earlier_return_in_a_unit_the_line_lost_is_refused_never_left_out() -> None:
    line = drums(package_type="BG")  # re-counted in bags after a return of 2 DR
    earlier = [ReturnedQuantity(line.id, Decimal("2"), "DR", "RET-26-0001")]
    with pytest.raises(ConflictError) as raised:
        returned_share(line, earlier)
    assert raised.value.details is not None
    assert raised.value.details["code"] == "line_unit_changed"
    assert raised.value.details["return_ref"] == "RET-26-0001"
    assert "RET-26-0001" in str(raised.value)


def test_a_reimport_line_in_a_unit_the_line_lost_is_a_conflict_not_an_assert() -> None:
    with pytest.raises(ConflictError) as raised:
        reimport_line(drums(packages_count=None), Decimal("2"), "DR", return_ref="RET-26-0002")
    assert raised.value.details is not None
    assert raised.value.details["code"] == "line_unit_changed"
    assert raised.value.details["units"] == "KGM"


def test_a_received_physical_return_says_to_record_stock_by_hand() -> None:
    stock = copy.RETURNS["stock_not_tracked"]
    assert next_step("write_off", "received", physical_return=True) == stock
    assert next_step("write_off", "in_transit", physical_return=True) is None
    assert next_step("credit_note", "received", physical_return=False) is None
    both = next_step("repair", "received", physical_return=True)
    assert both == f"{copy.RETURNS['next_repair']} {stock}"
