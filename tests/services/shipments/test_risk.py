"""Risk: blocking / watch / on_track with readable reasons."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.core.shipment_constants import CutoffKind, RiskLevel, ShipmentStage
from app.services.shipments.risk import CutoffInfo, RiskInputs, assess

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
S = ShipmentStage


def inputs(**overrides: object) -> RiskInputs:
    base: dict[str, object] = {"now": NOW, "stage": S.DOCS, "has_confirmed_booking": True}
    base.update(overrides)
    return RiskInputs(**base)  # type: ignore[arg-type]


def test_nothing_wrong_is_on_track() -> None:
    result = assess(inputs())
    assert result.level is RiskLevel.ON_TRACK
    assert result.reasons == ()
    assert result.reasons_json() == []


@pytest.mark.parametrize("stage", [S.CLOSED, S.CANCELLED])
def test_terminal_shipments_carry_no_risk(stage: ShipmentStage) -> None:
    result = assess(inputs(stage=stage, payment_overdue=True, open_blocking_discrepancies=4))
    assert result.level is RiskLevel.ON_TRACK
    assert result.reasons == ()


def test_blocking_discrepancies() -> None:
    result = assess(inputs(open_blocking_discrepancies=2))
    assert result.level is RiskLevel.BLOCKING
    assert result.reasons[0].code == "blocking_discrepancies"
    assert result.reasons[0].message == "2 blocking document mismatch(es) open"
    assert result.reasons_json()[0] == {
        "code": "blocking_discrepancies",
        "severity": "blocking",
        "message": "2 blocking document mismatch(es) open",
        "data": {"count": 2},
    }


def test_payment_overdue_blocks() -> None:
    result = assess(inputs(stage=S.PAYMENT, payment_overdue=True))
    assert result.level is RiskLevel.BLOCKING
    assert [r.code for r in result.reasons] == ["payment_overdue"]
    assert "data" not in result.reasons_json()[0]


@pytest.mark.parametrize(
    ("left", "level", "code", "message"),
    [
        (
            timedelta(hours=-1),
            RiskLevel.BLOCKING,
            "cutoff_passed",
            "SI cut-off passed without being done",
        ),
        (timedelta(0), RiskLevel.BLOCKING, "cutoff_passed", "SI cut-off passed without being done"),
        (
            timedelta(hours=5, minutes=30),
            RiskLevel.BLOCKING,
            "cutoff_imminent",
            "SI cut-off in 6 h",
        ),
        (
            timedelta(hours=23, minutes=59),
            RiskLevel.BLOCKING,
            "cutoff_imminent",
            "SI cut-off in 24 h",
        ),
        (timedelta(hours=24), RiskLevel.WATCH, "cutoff_soon", "SI cut-off in 24 h"),
        (timedelta(hours=71), RiskLevel.WATCH, "cutoff_soon", "SI cut-off in 71 h"),
        (timedelta(hours=72), RiskLevel.ON_TRACK, None, None),
    ],
)
def test_cutoff_proximity(
    left: timedelta, level: RiskLevel, code: str | None, message: str | None
) -> None:
    result = assess(inputs(cutoffs=(CutoffInfo(CutoffKind.SI, NOW + left),)))
    assert result.level is level
    if code is None:
        assert result.reasons == ()
    else:
        assert result.reasons[0].code == code
        assert result.reasons[0].message == message
        assert result.reasons[0].data["kind"] == "si"


def test_done_cutoffs_do_not_count() -> None:
    cutoff = CutoffInfo(CutoffKind.VGM, NOW - timedelta(hours=3), done=True)
    assert assess(inputs(cutoffs=(cutoff,))).level is RiskLevel.ON_TRACK


@pytest.mark.parametrize("stage", [S.AT_SEA, S.ARRIVED, S.PAYMENT])
def test_cutoffs_stop_mattering_after_sailing(stage: ShipmentStage) -> None:
    cutoff = CutoffInfo(CutoffKind.CY, NOW - timedelta(hours=3))
    assert assess(inputs(stage=stage, cutoffs=(cutoff,))).level is RiskLevel.ON_TRACK


@pytest.mark.parametrize(
    ("etd_in", "level", "code"),
    [
        (timedelta(days=10), RiskLevel.ON_TRACK, None),
        (timedelta(days=7), RiskLevel.ON_TRACK, None),
        (timedelta(days=6, hours=23), RiskLevel.WATCH, "no_booking_near_etd"),
        (timedelta(days=3), RiskLevel.WATCH, "no_booking_near_etd"),
        (timedelta(days=2), RiskLevel.BLOCKING, "no_booking_near_etd"),
        (timedelta(hours=-1), RiskLevel.BLOCKING, "no_booking_etd_passed"),
    ],
)
def test_missing_booking_near_etd(etd_in: timedelta, level: RiskLevel, code: str | None) -> None:
    result = assess(inputs(stage=S.BOOKING, has_confirmed_booking=False, etd=NOW + etd_in))
    assert result.level is level
    assert [r.code for r in result.reasons] == ([code] if code else [])


def test_missing_booking_message_counts_days() -> None:
    result = assess(
        inputs(stage=S.PLANNING, has_confirmed_booking=False, etd=NOW + timedelta(days=4, hours=1))
    )
    assert result.reasons[0].message == "No confirmed booking and ETD is in 5 day(s)"


def test_missing_booking_ignored_without_etd_or_after_booking_stage() -> None:
    assert assess(inputs(stage=S.BOOKING, has_confirmed_booking=False)).level is RiskLevel.ON_TRACK
    late = inputs(stage=S.DOCS, has_confirmed_booking=False, etd=NOW + timedelta(days=1))
    assert assess(late).level is RiskLevel.ON_TRACK


def test_overdue_tasks_are_watch() -> None:
    result = assess(inputs(overdue_tasks=3))
    assert result.level is RiskLevel.WATCH
    assert result.reasons[0].message == "3 overdue task(s)"


def test_reasons_are_sorted_worst_first_and_level_is_the_worst() -> None:
    result = assess(
        inputs(
            overdue_tasks=1,
            cutoffs=(
                CutoffInfo(CutoffKind.DOCUMENTS, NOW + timedelta(hours=40)),
                CutoffInfo(CutoffKind.DG, NOW + timedelta(hours=2)),
            ),
            open_blocking_discrepancies=1,
        )
    )
    assert result.level is RiskLevel.BLOCKING
    assert [r.severity for r in result.reasons] == [
        RiskLevel.BLOCKING,
        RiskLevel.BLOCKING,
        RiskLevel.WATCH,
        RiskLevel.WATCH,
    ]
    assert {r.code for r in result.reasons} == {
        "blocking_discrepancies",
        "cutoff_imminent",
        "cutoff_soon",
        "overdue_tasks",
    }


def test_on_hold_uses_the_stage_it_left() -> None:
    # The coordinator passes the effective stage; ON_HOLD itself is not a cut-off stage.
    cutoff = CutoffInfo(CutoffKind.SI, NOW + timedelta(hours=2))
    assert assess(inputs(stage=S.ON_HOLD, cutoffs=(cutoff,))).level is RiskLevel.ON_TRACK
    assert assess(inputs(stage=S.BOOKING, cutoffs=(cutoff,))).level is RiskLevel.BLOCKING


@pytest.mark.parametrize(("hours", "watch"), [(0, False), (23, False), (24, True), (200, True)])
def test_tracking_delay_puts_the_shipment_on_watch(hours: int, watch: bool) -> None:
    result = assess(inputs(stage=S.AT_SEA, tracking_delay_hours=hours))
    assert (result.level is RiskLevel.WATCH) is watch
    if watch:
        assert result.reasons[0].code == "eta_delayed"
        assert result.reasons[0].message == f"Arrival is {hours} h later than first planned"
        assert result.reasons[0].data == {"hours": hours}
