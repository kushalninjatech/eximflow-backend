"""Cut-off reminder planning (T-48/24/6 h)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.core.shipment_constants import CutoffKind, OpsState
from app.services.shipments.reminders import dedupe_key, plan_reminders
from app.services.shipments.risk import CutoffInfo

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
SID = uuid.UUID("01936f1e-0000-7000-8000-000000000001")
SI = CutoffInfo(CutoffKind.SI, NOW + timedelta(days=5))


def test_three_reminders_per_cutoff_at_exact_offsets() -> None:
    plan = plan_reminders(SID, ops=OpsState.PLANNING, cutoffs=(SI,), now=NOW)
    assert [(p.hours_before, p.due_at) for p in plan] == [
        (48, SI.at - timedelta(hours=48)),
        (24, SI.at - timedelta(hours=24)),
        (6, SI.at - timedelta(hours=6)),
    ]
    assert all(p.kind is CutoffKind.SI and p.cutoff_at == SI.at for p in plan)


def test_dedupe_keys_are_stable_and_include_the_cutoff_time() -> None:
    a = plan_reminders(SID, ops=OpsState.BOOKED, cutoffs=(SI,), now=NOW)
    b = plan_reminders(SID, ops=OpsState.BOOKED, cutoffs=(SI,), now=NOW + timedelta(hours=1))
    assert [p.dedupe_key for p in a] == [p.dedupe_key for p in b]
    assert len({p.dedupe_key for p in a}) == 3
    moved = CutoffInfo(CutoffKind.SI, SI.at + timedelta(hours=12))
    c = plan_reminders(SID, ops=OpsState.BOOKED, cutoffs=(moved,), now=NOW)
    assert {p.dedupe_key for p in a}.isdisjoint({p.dedupe_key for p in c})
    assert a[0].dedupe_key == dedupe_key(SID, CutoffKind.SI, SI.at, 48)
    assert a[0].dedupe_key == f"shipment:{SID}:cutoff:si:{int(SI.at.timestamp())}:48h"


def test_reminders_already_due_in_the_past_are_skipped() -> None:
    near = CutoffInfo(CutoffKind.VGM, NOW + timedelta(hours=20))
    plan = plan_reminders(SID, ops=OpsState.PLANNING, cutoffs=(near,), now=NOW)
    assert [p.hours_before for p in plan] == [6]


def test_a_reminder_due_exactly_now_is_kept() -> None:
    edge = CutoffInfo(CutoffKind.CY, NOW + timedelta(hours=24))
    plan = plan_reminders(SID, ops=OpsState.PLANNING, cutoffs=(edge,), now=NOW)
    assert [p.hours_before for p in plan] == [24, 6]


def test_done_cutoffs_get_no_reminders() -> None:
    done = CutoffInfo(CutoffKind.SI, SI.at, done=True)
    assert plan_reminders(SID, ops=OpsState.PLANNING, cutoffs=(done,), now=NOW) == []


@pytest.mark.parametrize("ops", [OpsState.SAILED, OpsState.ARRIVED, OpsState.DELIVERED])
def test_no_reminders_once_the_cargo_sailed(ops: OpsState) -> None:
    assert plan_reminders(SID, ops=ops, cutoffs=(SI,), now=NOW) == []


@pytest.mark.parametrize(
    "ops", [OpsState.PLANNING, OpsState.BOOKED, OpsState.CARGO_READY, OpsState.GATED_IN]
)
def test_reminders_until_the_cargo_sails(ops: OpsState) -> None:
    assert len(plan_reminders(SID, ops=ops, cutoffs=(SI,), now=NOW)) == 3


def test_several_cutoffs_are_ordered_by_due_time() -> None:
    vgm = CutoffInfo(CutoffKind.VGM, NOW + timedelta(days=4))
    plan = plan_reminders(SID, ops=OpsState.GATED_IN, cutoffs=(SI, vgm), now=NOW)
    assert len(plan) == 6
    assert [p.due_at for p in plan] == sorted(p.due_at for p in plan)
