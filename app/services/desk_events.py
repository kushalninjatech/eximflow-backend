"""Domain events open and wake desk cases (ADR 0210 §4.3, ADR 0211).

An in-transaction event subscriber (`app.repositories.event_hooks`):

- an event a desk opens on (`Desk.opens_on`, e.g. `shipment.created`) opens that desk's case on
  the record, when the desk's switch is on, and asks for a first turn;
- an event a desk wakes on (`Desk.wakes_on`) on any record linked to one of its active cases
  asks for a turn after the coalescing window: events inside the window become one turn.

Both happen in the writer's transaction, so a rolled-back change opens and wakes nothing. A
desk's own writes don't wake its own case. The hook subscribes only to the event types some
registered desk names; with no desk registered it isn't installed at all.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

from pydantic import JsonValue

from app.ai.desks.base import Desk
from app.ai.desks.registry import DeskRegistry, desks
from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.desk_constants import (
    COALESCE_WINDOW,
    DEFAULT_CASE_BUDGET_USD,
    DESK_CASE_SUBJECT,
    HANDOFF_EVENT,
    DeskCaseStatus,
    DeskLinkRole,
    TurnTrigger,
)
from app.core.ids import new_id
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.models.audit import DomainEvent
from app.models.desk import DeskCase
from app.repositories import event_hooks
from app.repositories.desk import DeskRepositories
from app.repositories.event_hooks import HookScope
from app.services.ai_feature_service import feature_enabled
from app.services.ai_gateway import AIActor, written_by_case

log = get_logger("desks.events")

HOOK_NAME = "desk_cases"


async def open_case(
    repos: DeskRepositories,
    ctx: TenantContext,
    desk: Desk,
    subject_id: uuid.UUID,
    *,
    now: datetime,
    coalesce: timedelta = COALESCE_WINDOW,
    cause: dict[str, JsonValue] | None = None,
) -> tuple[DeskCase, bool]:
    """The desk's case on this record (created once), linked to its record, with a first turn
    asked for. Returns the case and whether it was created now."""
    case, created = await repos.cases.open_once(
        DeskCase(
            id=new_id(),
            tenant_id=ctx.tenant_id,
            desk=desk.key.value,
            subject_type=desk.subject_type.value,
            subject_id=subject_id,
            # The record's entity (ADR 0130); None lets the database fill the default.
            entity_id=await repos.cases.entity_of(desk.subject_type.value, subject_id),
            status=DeskCaseStatus.ACTIVE.value,
            open_items=[],
            version=1,
            budget_usd_month=DEFAULT_CASE_BUDGET_USD,
        )
    )
    if not created:
        return case, False
    await repos.links.link(
        tenant_id=ctx.tenant_id,
        case_id=case.id,
        subject_type=desk.subject_type.value,
        subject_id=subject_id,
        role=DeskLinkRole.SUBJECT,
    )
    case.next_wake_at = await repos.wakes.request(
        tenant_id=ctx.tenant_id,
        case_id=case.id,
        at=now + coalesce,
        payload={"trigger": TurnTrigger.OPENED.value, **(cause or {})},
    )
    await repos.cases.flush()
    line = copy.DESK_ACTIVITY["opened"].format(desk=desk.name)
    actor = AIActor(desk=desk.key, case_id=case.id).context(ctx.tenant_id)
    await repos.audit.record(
        actor,
        action=AuditAction.CREATE.value,
        subject_type=DESK_CASE_SUBJECT,
        subject_id=case.id,
        summary=line,
    )
    await repos.events.append(
        actor,
        type="desk_case.opened",
        subject_type=DESK_CASE_SUBJECT,
        subject_id=case.id,
        payload={
            "desk": desk.key.value,
            "subject_type": case.subject_type,
            "subject_id": str(subject_id),
            "line": line,
        },
    )
    return case, True


async def on_event(
    repos: DeskRepositories,
    ctx: TenantContext,
    event: DomainEvent,
    registry: DeskRegistry,
    *,
    now: datetime | None = None,
    coalesce: timedelta = COALESCE_WINDOW,
) -> None:
    if event.subject_id is None:
        return
    at = now or clock.now()
    switches: dict[str, bool] = {}

    async def on(desk: Desk) -> bool:
        if desk.feature.value not in switches:
            switches[desk.feature.value] = await feature_enabled(repos.features, desk.feature)
        return switches[desk.feature.value]

    cause: dict[str, JsonValue] = {"event_id": str(event.id), "event_type": event.type}
    if event.type == HANDOFF_EVENT:
        await _handoff(repos, ctx, event, registry, on, at=at, coalesce=coalesce, cause=cause)
        return
    for desk in registry.opening(event.subject_type, event.type):
        if await on(desk):
            await open_case(
                repos, ctx, desk, event.subject_id, now=at, coalesce=coalesce, cause=cause
            )
    waking = registry.waking(event.type)
    if not waking:
        return
    cases = await repos.cases.linked_to(
        event.subject_type, event.subject_id, desks=[d.key.value for d in waking]
    )
    # --- #81 logistics desk: a document's event also wakes the cases of the shipment it is on
    # (a booking confirmation read after the last turn isn't linked to any case yet).
    cases += await _document_shipment_cases(repos, event, [d.key.value for d in waking], cases)
    # --- end #81
    for case in cases:
        owner = registry.get(case.desk)
        if owner is None or written_by_case(ctx, case.id) or not await on(owner):
            continue
        case.next_wake_at = await repos.wakes.request(
            tenant_id=ctx.tenant_id,
            case_id=case.id,
            at=at + coalesce,
            payload={"trigger": TurnTrigger.EVENT.value, **cause},
        )
    await repos.cases.flush()


# --- #81 logistics desk
async def _document_shipment_cases(
    repos: DeskRepositories, event: DomainEvent, desks: list[str], found: list[DeskCase]
) -> list[DeskCase]:
    """Active cases linked to the shipment a document belongs to (one lookup, documents only)."""
    if event.subject_type != "document" or event.subject_id is None:
        return []
    from app.repositories.document import DocumentRepository

    doc = await repos.repo(DocumentRepository).get_doc(event.subject_id)
    if doc is None or doc.shipment_id is None:
        return []
    seen = {c.id for c in found}
    return [
        c
        for c in await repos.cases.linked_to("shipment", doc.shipment_id, desks=desks)
        if c.id not in seen
    ]


# --- end #81


async def _handoff(
    repos: DeskRepositories,
    ctx: TenantContext,
    event: DomainEvent,
    registry: DeskRegistry,
    on: Callable[[Desk], Awaitable[bool]],
    *,
    at: datetime,
    coalesce: timedelta,
    cause: dict[str, JsonValue],
) -> None:
    """Only the named desk acts: it opens its case when the record is its kind, and wakes its
    cases linked to the record, with the trigger `handoff`."""
    assert event.subject_id is not None
    target = registry.get(str(event.payload.get("to_desk", "")))
    if target is None or not await on(target):
        return
    ref: dict[str, JsonValue] = {
        **cause,
        "trigger": TurnTrigger.HANDOFF.value,
        "from_desk": str(event.payload.get("from_desk", "")),
    }
    if target.subject_type.value == event.subject_type:
        await open_case(repos, ctx, target, event.subject_id, now=at, coalesce=coalesce, cause=ref)
    for case in await repos.cases.linked_to(
        event.subject_type, event.subject_id, desks=[target.key.value]
    ):
        case.next_wake_at = await repos.wakes.request(
            tenant_id=ctx.tenant_id, case_id=case.id, at=at + coalesce, payload=ref
        )
    await repos.cases.flush()


def install(registry: DeskRegistry = desks) -> None:
    """Called at app and worker start-up (idempotent), and again by tests that register a
    desk. Subscribes to exactly the event types the registered desks name."""
    types = registry.event_types()
    if not types:
        event_hooks.unregister(HOOK_NAME)
        return

    async def hook(scope: HookScope, ctx: TenantContext, event: DomainEvent) -> None:
        await on_event(scope.repo(DeskRepositories.on), ctx, event, registry)

    event_hooks.register(HOOK_NAME, types, hook)
