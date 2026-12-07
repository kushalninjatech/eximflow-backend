"""Pure rules of the daily caps and the anomaly hold (#590, ADR 0210 §5.2, ADR 0459 Part 2b)."""

from __future__ import annotations

from app.core.approval_constants import ActionType, RecipientClass
from app.core.autonomy_gates import gate_for
from app.services.autonomy_caps import (
    ANOMALY_FACTOR,
    ANOMALY_MIN_ACTIVE_DAYS,
    ANOMALY_WINDOW_DAYS,
    anomalous,
    policy_cap,
    policy_cap_reached,
    workspace_cap_reached,
)


def test_constants_match_adr_0210() -> None:
    assert (ANOMALY_FACTOR, ANOMALY_MIN_ACTIVE_DAYS, ANOMALY_WINDOW_DAYS) == (3, 7, 30)


def test_policy_cap_boundary_at_exactly_the_cap() -> None:
    assert not policy_cap_reached(19, 20)
    assert policy_cap_reached(20, 20)
    assert policy_cap_reached(21, 20)
    assert not policy_cap_reached(0, 1)
    assert policy_cap_reached(1, 1)


def test_policy_cap_defaults_to_the_gate_cap() -> None:
    reminders = gate_for(ActionType.SEND_REMINDER, RecipientClass.REGULAR_FORWARDER)
    buyer = gate_for(ActionType.SEND_BUYER_UPDATE, RecipientClass.CUSTOMER)
    drive = gate_for(ActionType.SAVE_TO_DRIVE, RecipientClass.OWN_STORAGE)
    assert policy_cap(None, reminders) == 20
    assert policy_cap(None, buyer) == 10
    assert policy_cap(None, drive) == 50
    assert policy_cap(5, reminders) == 5
    # No gate: never automated, so the safe answer is "always held".
    assert policy_cap(None, None) == 0
    assert policy_cap_reached(0, policy_cap(None, None))


def test_workspace_cap_boundary_at_exactly_the_cap() -> None:
    assert not workspace_cap_reached(99, 100)
    assert workspace_cap_reached(100, 100)
    assert workspace_cap_reached(3, 3)
    assert not workspace_cap_reached(2, 3)


def test_anomalous_above_three_times_the_median() -> None:
    previous = [1, 2, 2, 3, 2, 1, 4]  # median 2
    assert not anomalous(6, previous)  # exactly 3x: not above
    assert anomalous(7, previous)


def test_anomalous_needs_seven_active_days() -> None:
    six = [2, 2, 2, 2, 2, 2]
    assert not anomalous(100, six)
    assert anomalous(100, [*six, 2])


def test_anomalous_ignores_inactive_days() -> None:
    previous = [0] * 23 + [1, 2, 2, 3, 2, 1, 4]
    assert anomalous(7, previous)
    assert not anomalous(6, previous)
    assert not anomalous(1000, [0] * 30)
    assert not anomalous(1000, [])


def test_anomalous_even_length_median() -> None:
    previous = [1, 1, 1, 2, 3, 3, 3, 3]  # median (2 + 3) / 2 = 2.5 → threshold 7.5
    assert not anomalous(7, previous)
    assert anomalous(8, previous)
