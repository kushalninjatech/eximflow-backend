"""Which cut-off reminders a shipment should have pending (ADR 0022). Pure.

Reminders fire `CUTOFF_REMINDER_HOURS` (48, 24, 6) before each cut-off of the current booking.
The dedupe key includes the cut-off time, so:
- re-planning with the same cut-off finds the same timers (never twice),
- a moved cut-off gets fresh timers; the coordinator cancels the stale pending ones.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.core.shipment_constants import CUTOFF_REMINDER_HOURS, CutoffKind, OpsState
from app.services.shipments.risk import CUTOFF_OPS, CutoffInfo


@dataclass(frozen=True)
class PlannedReminder:
    kind: CutoffKind
    cutoff_at: datetime
    hours_before: int
    due_at: datetime
    dedupe_key: str


def dedupe_key(shipment_id: uuid.UUID, kind: CutoffKind, cutoff_at: datetime, hours: int) -> str:
    return f"shipment:{shipment_id}:cutoff:{kind.value}:{int(cutoff_at.timestamp())}:{hours}h"


def plan_reminders(
    shipment_id: uuid.UUID,
    *,
    ops: OpsState,
    cutoffs: tuple[CutoffInfo, ...],
    now: datetime,
) -> list[PlannedReminder]:
    """Reminders that should exist now: only before the cargo sails (`ops`; a shipment on hold
    keeps its operations state). Reminders whose time has already passed are not planned: a late
    reminder is noise, and the risk reasons already flag a cut-off that is close."""
    if ops not in CUTOFF_OPS:
        return []
    planned: list[PlannedReminder] = []
    for cutoff in cutoffs:
        if cutoff.done:
            continue
        for hours in CUTOFF_REMINDER_HOURS:
            due = cutoff.at - timedelta(hours=hours)
            if due < now:
                continue
            planned.append(
                PlannedReminder(
                    kind=cutoff.kind,
                    cutoff_at=cutoff.at,
                    hours_before=hours,
                    due_at=due,
                    dedupe_key=dedupe_key(shipment_id, cutoff.kind, cutoff.at, hours),
                )
            )
    return sorted(planned, key=lambda p: (p.due_at, p.kind.value))
