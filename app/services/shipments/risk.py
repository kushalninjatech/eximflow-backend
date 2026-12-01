"""Shipment risk: `blocking` / `watch` / `on_track` with reasons people can read. Pure.

Computed by `ShipmentCoordinator` after every proposal (and when a cut-off reminder fires), never
typed by users (BUILD_PROMPT §4). Rules, worst first:

| Signal | Blocking | Watch |
|---|---|---|
| open blocking document mismatches | any | |
| payment overdue | yes | |
| cut-off not done | passed, or < 24 h away | < 72 h away |
| no confirmed booking before ETD (planning/booking) | ETD passed or < 3 days | < 7 days |
| overdue open tasks | | any |
| arrival later than the first tracked ETA (live tracking) | | >= 24 h |
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from app.core import copy
from app.core.shipment_constants import (
    RISK_ORDER,
    TERMINAL_STAGES,
    CutoffKind,
    RiskLevel,
    ShipmentStage,
)

CUTOFF_BLOCKING = timedelta(hours=24)
CUTOFF_WATCH = timedelta(hours=72)
BOOKING_BLOCKING = timedelta(days=3)
BOOKING_WATCH = timedelta(days=7)
# Arrival slipped this many hours past the first ETA tracking saw (ADR 0056).
TRACKING_DELAY_WATCH_HOURS = 24

# Stages in which cut-offs still matter (the cargo hasn't sailed).
CUTOFF_STAGES = frozenset(
    {ShipmentStage.PLANNING, ShipmentStage.BOOKING, ShipmentStage.DOCS, ShipmentStage.CUSTOMS}
)
# Stages in which a missing booking is a problem.
BOOKING_STAGES = frozenset({ShipmentStage.PLANNING, ShipmentStage.BOOKING})


@dataclass(frozen=True)
class CutoffInfo:
    kind: CutoffKind
    at: datetime
    done: bool = False


@dataclass(frozen=True)
class RiskInputs:
    now: datetime
    # For a shipment on hold, the stage it left (cut-offs keep running while it waits).
    stage: ShipmentStage
    etd: datetime | None = None
    has_confirmed_booking: bool = False
    cutoffs: tuple[CutoffInfo, ...] = ()
    overdue_tasks: int = 0
    open_blocking_discrepancies: int = 0
    payment_overdue: bool = False
    tracking_delay_hours: int = 0


@dataclass(frozen=True)
class RiskReason:
    code: str
    severity: RiskLevel
    message: str
    data: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity.value,
            "message": self.message,
            **({"data": self.data} if self.data else {}),
        }


@dataclass(frozen=True)
class RiskAssessment:
    level: RiskLevel
    reasons: tuple[RiskReason, ...]

    def reasons_json(self) -> list[dict[str, Any]]:
        return [r.as_dict() for r in self.reasons]


def _hours_left(delta: timedelta) -> int:
    return max(1, math.ceil(delta.total_seconds() / 3600))


def _days_left(delta: timedelta) -> int:
    return max(1, math.ceil(delta.total_seconds() / 86400))


def _cutoff_reasons(inputs: RiskInputs) -> list[RiskReason]:
    reasons: list[RiskReason] = []
    if inputs.stage not in CUTOFF_STAGES:
        return reasons
    for cutoff in inputs.cutoffs:
        if cutoff.done:
            continue
        label = copy.CUTOFF_LABELS[cutoff.kind.value]
        left = cutoff.at - inputs.now
        data = {"kind": cutoff.kind.value, "at": cutoff.at.isoformat()}
        if left <= timedelta(0):
            reasons.append(
                RiskReason(
                    "cutoff_passed",
                    RiskLevel.BLOCKING,
                    copy.RISK_REASONS["cutoff_passed"].format(label=label),
                    data,
                )
            )
        elif left < CUTOFF_BLOCKING:
            reasons.append(
                RiskReason(
                    "cutoff_imminent",
                    RiskLevel.BLOCKING,
                    copy.RISK_REASONS["cutoff_imminent"].format(
                        label=label, hours=_hours_left(left)
                    ),
                    data,
                )
            )
        elif left < CUTOFF_WATCH:
            reasons.append(
                RiskReason(
                    "cutoff_soon",
                    RiskLevel.WATCH,
                    copy.RISK_REASONS["cutoff_soon"].format(label=label, hours=_hours_left(left)),
                    data,
                )
            )
    return reasons


def _booking_reasons(inputs: RiskInputs) -> list[RiskReason]:
    if inputs.stage not in BOOKING_STAGES or inputs.has_confirmed_booking or inputs.etd is None:
        return []
    left = inputs.etd - inputs.now
    if left <= timedelta(0):
        return [
            RiskReason(
                "no_booking_etd_passed",
                RiskLevel.BLOCKING,
                copy.RISK_REASONS["no_booking_etd_passed"],
            )
        ]
    if left < BOOKING_WATCH:
        severity = RiskLevel.BLOCKING if left < BOOKING_BLOCKING else RiskLevel.WATCH
        return [
            RiskReason(
                "no_booking_near_etd",
                severity,
                copy.RISK_REASONS["no_booking_near_etd"].format(days=_days_left(left)),
            )
        ]
    return []


def assess(inputs: RiskInputs) -> RiskAssessment:
    if inputs.stage in TERMINAL_STAGES:
        return RiskAssessment(RiskLevel.ON_TRACK, ())
    reasons: list[RiskReason] = []
    if inputs.open_blocking_discrepancies > 0:
        reasons.append(
            RiskReason(
                "blocking_discrepancies",
                RiskLevel.BLOCKING,
                copy.RISK_REASONS["blocking_discrepancies"].format(
                    count=inputs.open_blocking_discrepancies
                ),
                {"count": inputs.open_blocking_discrepancies},
            )
        )
    if inputs.payment_overdue:
        reasons.append(
            RiskReason("payment_overdue", RiskLevel.BLOCKING, copy.RISK_REASONS["payment_overdue"])
        )
    reasons.extend(_cutoff_reasons(inputs))
    reasons.extend(_booking_reasons(inputs))
    if inputs.tracking_delay_hours >= TRACKING_DELAY_WATCH_HOURS:
        reasons.append(
            RiskReason(
                "eta_delayed",
                RiskLevel.WATCH,
                copy.RISK_REASONS["eta_delayed"].format(hours=inputs.tracking_delay_hours),
                {"hours": inputs.tracking_delay_hours},
            )
        )
    if inputs.overdue_tasks > 0:
        reasons.append(
            RiskReason(
                "overdue_tasks",
                RiskLevel.WATCH,
                copy.RISK_REASONS["overdue_tasks"].format(count=inputs.overdue_tasks),
                {"count": inputs.overdue_tasks},
            )
        )
    ordered = tuple(sorted(reasons, key=lambda r: RISK_ORDER.index(r.severity)))
    level = ordered[0].severity if ordered else RiskLevel.ON_TRACK
    return RiskAssessment(level, ordered)
