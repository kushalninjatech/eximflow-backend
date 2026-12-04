"""Split and merge rules, pure (#199, ADR 0351): part-line maths and the guards."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.core.shipment_constants import OpsState, ShipmentStatus
from app.services.shipments.split_merge import (
    MERGE_FIELDS,
    MERGE_SOURCE_OPS,
    MERGE_TARGET_OPS,
    SPLITTABLE_OPS,
    LineFigures,
    MergeKey,
    NotSplittable,
    SplitParts,
    SplitQuantityError,
    SplitQuantityProblem,
    check_requested_lines,
    child_kinds,
    consignee_label,
    incompatible_fields,
    lock_order,
    merge_source_ok,
    proportional_split,
    quantity_places,
    reservation_kinds,
    split_refusal,
    takes_everything,
)

D = Decimal
LINE = LineFigures(
    quantity=D("100"),
    packages_count=7,
    net_weight=D("100.0000"),
    gross_weight=D("104.5000"),
    volume=D("1.2500"),
    value_amount=D("1000.00"),
)


# ---------------------------------------------------------------- proportional maths


def test_part_moves_in_proportion_and_the_rest_stays() -> None:
    parts = proportional_split(LINE, D("40"))
    assert not parts.whole
    assert parts.moved == LineFigures(
        D("40"), 3, D("40.0000"), D("41.8000"), D("0.5000"), D("400.00")
    )
    assert parts.kept == LineFigures(
        D("60"), 4, D("60.0000"), D("62.7000"), D("0.7500"), D("600.00")
    )


def test_seven_packages_split_40_60_rounds_half_up_on_the_moved_part() -> None:
    # 7 x 0.4 = 2.8 -> 3 move, 4 stay; 7 x 0.5 = 3.5 -> 4 move (half up), 3 stay.
    assert proportional_split(LINE, D("40")).moved.packages_count == 3
    half = proportional_split(LINE, D("50"))
    assert (half.moved.packages_count, half.kept.packages_count if half.kept else None) == (4, 3)


def test_value_rounds_to_the_currency_minor_units() -> None:
    line = LineFigures(quantity=D("3"), value_amount=D("100.00"))
    parts = proportional_split(line, D("1"), money_places=2)
    assert parts.moved.value_amount == D("33.33")
    assert parts.kept is not None
    assert parts.kept.value_amount == D("66.67")
    yen = proportional_split(LineFigures(D("3"), value_amount=D("1000")), D("1"), money_places=0)
    assert yen.moved.value_amount == D("333")
    assert yen.kept is not None
    assert yen.kept.value_amount == D("667")


def test_a_line_without_weights_stays_without() -> None:
    bare = LineFigures(quantity=D("10"))
    parts = proportional_split(bare, D("4"))
    assert parts.moved == LineFigures(D("4"))
    assert parts.kept == LineFigures(D("6"))


def test_explicit_package_count_overrides_the_proportion() -> None:
    parts = proportional_split(LINE, D("40"), packages_count=2)
    assert parts.moved.packages_count == 2
    assert parts.kept is not None
    assert parts.kept.packages_count == 5


def test_whole_line_moves_as_it_is() -> None:
    parts = proportional_split(LINE, D("100"))
    assert parts.whole
    assert parts.kept is None
    assert parts.moved == LINE
    assert proportional_split(LINE, D("100"), packages_count=7).whole


@pytest.mark.parametrize(
    ("quantity", "kwargs", "problem"),
    [
        (D("0"), {}, SplitQuantityProblem.NOT_POSITIVE),
        (D("-1"), {}, SplitQuantityProblem.NOT_POSITIVE),
        (D("NaN"), {}, SplitQuantityProblem.NOT_POSITIVE),
        (D("100.0001"), {}, SplitQuantityProblem.ABOVE_LINE),
        (D("40.00001"), {}, SplitQuantityProblem.PRECISION),
        (D("40.5"), {"quantity_places": 0}, SplitQuantityProblem.PRECISION),
        (D("40"), {"packages_count": 8}, SplitQuantityProblem.PACKAGES),
        (D("40"), {"packages_count": -1}, SplitQuantityProblem.PACKAGES),
        (D("100"), {"packages_count": 6}, SplitQuantityProblem.PACKAGES),
    ],
)
def test_bad_quantities_are_refused_with_a_reason(
    quantity: Decimal, kwargs: dict[str, int], problem: SplitQuantityProblem
) -> None:
    with pytest.raises(SplitQuantityError) as err:
        proportional_split(LINE, quantity, **kwargs)  # type: ignore[arg-type]
    assert err.value.problem is problem


def test_package_count_on_a_line_without_packages_is_refused() -> None:
    with pytest.raises(SplitQuantityError) as err:
        proportional_split(LineFigures(D("10")), D("4"), packages_count=1)
    assert err.value.problem is SplitQuantityProblem.PACKAGES


@pytest.mark.parametrize(
    ("kind", "places"), [("count", 0), ("packaging", 0), ("weight", 4), ("volume", 4), (None, 4)]
)
def test_quantity_places_by_unit_kind(kind: str | None, places: int) -> None:
    assert quantity_places(kind) == places


measures = st.decimals(min_value=D("0.0001"), max_value=D("999999.9999"), places=4, allow_nan=False)


@settings(max_examples=300, deadline=None)
@given(
    quantity=measures,
    fraction=st.decimals(min_value=D("0.0001"), max_value=D("0.9999"), places=4),
    packages=st.one_of(st.none(), st.integers(min_value=0, max_value=100_000)),
    net=st.one_of(st.none(), measures),
    extra=st.decimals(min_value=D("0"), max_value=D("1000"), places=4),
    volume=st.one_of(st.none(), measures),
    value=st.one_of(
        st.none(), st.decimals(min_value=D("0.01"), max_value=D("9999999.99"), places=2)
    ),
)
def test_property_the_parts_always_sum_to_the_whole(
    quantity: Decimal,
    fraction: Decimal,
    packages: int | None,
    net: Decimal | None,
    extra: Decimal,
    volume: Decimal | None,
    value: Decimal | None,
) -> None:
    gross = None if net is None else net + extra
    line = LineFigures(quantity, packages, net, gross, volume, value)
    moved_qty = (quantity * fraction).quantize(D("0.0001"))
    if moved_qty <= 0 or moved_qty >= quantity:
        return
    parts = proportional_split(line, moved_qty)
    assert parts.kept is not None
    m, k = parts.moved, parts.kept
    assert m.quantity + k.quantity == quantity
    for name in ("packages_count", "net_weight", "gross_weight", "volume", "value_amount"):
        total, a, b = getattr(line, name), getattr(m, name), getattr(k, name)
        if total is None:
            assert a is None
            assert b is None
            continue
        assert a + b == total
        assert a >= 0
        assert b >= 0
    if packages is not None:
        assert isinstance(m.packages_count, int)
        assert isinstance(k.packages_count, int)
    if net is not None:
        assert m.gross_weight is not None
        assert m.net_weight is not None
        assert k.gross_weight is not None
        assert k.net_weight is not None
        assert m.gross_weight >= m.net_weight
        assert k.gross_weight >= k.net_weight


# ---------------------------------------------------------------- requested lines


def test_requested_lines_must_be_known_and_listed_once() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    check_requested_lines([a], [a, b])
    with pytest.raises(SplitQuantityError) as unknown:
        check_requested_lines([uuid.uuid4()], [a, b])
    assert unknown.value.problem is SplitQuantityProblem.UNKNOWN_LINE
    with pytest.raises(SplitQuantityError) as twice:
        check_requested_lines([a, a], [a, b])
    assert twice.value.problem is SplitQuantityProblem.DUPLICATE_LINE


def test_takes_everything_only_when_every_line_moves_whole() -> None:
    whole = SplitParts(moved=LINE, kept=None)
    part = proportional_split(LINE, D("40"))
    assert takes_everything([whole, whole], source_line_count=2)
    assert not takes_everything([whole], source_line_count=2)
    assert not takes_everything([whole, part], source_line_count=2)


# ---------------------------------------------------------------- guards


@pytest.mark.parametrize("ops", sorted(SPLITTABLE_OPS))
def test_split_allowed_before_gate_in(ops: OpsState) -> None:
    assert (
        split_refusal("open", ops.value, has_final_document=False, allowed_ops=SPLITTABLE_OPS)
        is None
    )


@pytest.mark.parametrize(
    ("status", "ops", "final", "reason"),
    [
        ("cancelled", "planning", False, NotSplittable.CLOSED),
        ("closed", "delivered", False, NotSplittable.CLOSED),
        ("open", "gated_in", False, NotSplittable.SAILED),
        ("open", "sailed", False, NotSplittable.SAILED),
        ("on_hold", "arrived", False, NotSplittable.SAILED),
        ("open", "planning", True, NotSplittable.FINAL_DOCUMENT),
    ],
)
def test_split_refusal_reasons(status: str, ops: str, final: bool, reason: NotSplittable) -> None:
    assert (
        split_refusal(status, ops, has_final_document=final, allowed_ops=SPLITTABLE_OPS) is reason
    )


def test_merge_ops_sets() -> None:
    assert {OpsState.PLANNING} == MERGE_SOURCE_OPS
    assert {OpsState.PLANNING, OpsState.BOOKED, OpsState.CARGO_READY} <= MERGE_TARGET_OPS
    assert OpsState.SAILED not in MERGE_TARGET_OPS


@pytest.mark.parametrize(
    ("status", "ops", "ok"),
    [
        (ShipmentStatus.OPEN, OpsState.PLANNING, True),
        (ShipmentStatus.ON_HOLD, OpsState.PLANNING, True),
        (ShipmentStatus.OPEN, OpsState.BOOKED, False),
        (ShipmentStatus.CANCELLED, OpsState.PLANNING, False),
    ],
)
def test_merge_source_must_be_live_and_planning(
    status: ShipmentStatus, ops: OpsState, ok: bool
) -> None:
    assert merge_source_ok(status.value, ops.value) is ok


def _key(**overrides: object) -> MergeKey:
    base: dict[str, object] = {
        "customer": uuid.UUID(int=1),
        "consignee": None,
        "trade_direction": "export",
        "currency": "USD",
        "incoterm": "CIF",
        "entity": uuid.UUID(int=9),
    }
    base.update(overrides)
    return MergeKey(**base)  # type: ignore[arg-type]


def test_merge_compatible_when_everything_agrees() -> None:
    assert incompatible_fields(_key(), [_key(), _key(currency=None)]) == []


def test_merge_incompatible_lists_each_differing_field_once_in_order() -> None:
    sources = [
        _key(incoterm="FOB", customer=uuid.UUID(int=2)),
        _key(currency="EUR", consignee=uuid.UUID(int=3)),
        _key(trade_direction="import", entity=uuid.UUID(int=4), customer=uuid.UUID(int=5)),
    ]
    fields = incompatible_fields(_key(), sources)
    assert fields == [f for f in MERGE_FIELDS if f in set(fields)]
    assert set(fields) == {
        "customer",
        "consignee",
        "trade_direction",
        "currency",
        "incoterm",
        "entity",
    }


def test_merge_currency_is_compared_across_all_sources_not_only_with_the_target() -> None:
    # A target without valued lines has no currency, but one shipment holds one currency.
    no_value = _key(currency=None)
    assert incompatible_fields(no_value, [_key(currency="USD"), _key(currency="EUR")]) == [
        "currency"
    ]
    assert incompatible_fields(no_value, [_key(currency="USD"), _key(currency=None)]) == []
    assert incompatible_fields(no_value, [_key(currency="USD"), _key(currency="USD")]) == []
    assert incompatible_fields(_key(currency="EUR"), [_key(currency=None)]) == []


def test_merge_entity_alone_is_reported() -> None:
    assert incompatible_fields(_key(), [_key(entity=uuid.UUID(int=10))]) == ["entity"]


def test_free_text_consignees_are_compared_by_their_text() -> None:
    party = uuid.UUID(int=3)
    assert consignee_label(party, "ignored") == party
    assert consignee_label(None, "  Synthetic  Consignee BV ") == "synthetic consignee bv"
    assert consignee_label(None, "   ") is None
    assert consignee_label(None, None) is None
    a = _key(consignee=consignee_label(None, "Synthetic Consignee BV"))
    b = _key(consignee=consignee_label(None, "synthetic   consignee bv"))
    c = _key(consignee=consignee_label(None, "Another Consignee Ltd"))
    assert incompatible_fields(a, [b]) == []
    assert incompatible_fields(a, [c]) == ["consignee"]
    assert incompatible_fields(a, [_key(consignee=None)]) == ["consignee"]


def test_licence_drawdowns_are_children_of_a_merge_source() -> None:
    assert child_kinds(
        bookings=0, containers=0, documents=0, open_tasks=0, licence_drawdowns=1
    ) == ["licence_drawdown"]


def test_reservation_kinds_report_what_points_at_a_line() -> None:
    assert reservation_kinds(lot_allocations=0, licence_drawdowns=0) == []
    assert reservation_kinds(lot_allocations=2, licence_drawdowns=0) == ["lot_allocation"]
    assert reservation_kinds(lot_allocations=1, licence_drawdowns=1) == [
        "lot_allocation",
        "licence_drawdown",
    ]


def test_child_kinds_reports_what_would_stay_behind() -> None:
    assert child_kinds(bookings=0, containers=0, documents=0, open_tasks=0) == []
    assert child_kinds(bookings=1, containers=0, documents=2, open_tasks=1) == [
        "booking",
        "document",
        "task",
    ]


def test_lock_order_is_ascending_and_unique() -> None:
    ids = [uuid.uuid4() for _ in range(6)]
    ordered = lock_order([*ids, ids[0]])
    assert ordered == sorted(ids)
    assert [i.int for i in ordered] == sorted(i.int for i in ids)
