"""Domain events become accounting sync items in the event's own transaction (ADR 0395 §7).

The hook watches exactly the events Tally reconciles on (`app.services.tally.hooks.EVENT_SOURCES`)
and, only while the workspace has accounting books connected, reconciles the event's record. The
reconcile reads records and writes sync items, nothing else (no network: the dispatcher sends
through the outbox), so a rolled-back change leaves nothing behind. A failing reconcile is logged
and undone by the hook savepoint (ADR 0076), never failing the business write; reconciling is
idempotent, so the record's next event puts it right.
"""

from __future__ import annotations

from typing import Final

from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.models.audit import DomainEvent
from app.repositories import event_hooks
from app.repositories.accounting import AccountingRepositories
from app.repositories.event_hooks import HookScope
from app.services.accounting.engine import AccountingSyncEngine
from app.services.tally.hooks import EVENT_SOURCES as TALLY_EVENT_SOURCES

log = get_logger("accounting.hooks")

HOOK_NAME = "accounting.sync"
# Event type -> the record reconciled (its subject): the same events as Tally.
EVENT_SOURCES: Final[dict[str, str]] = dict(TALLY_EVENT_SOURCES)


async def _hook(scope: HookScope, ctx: TenantContext, event: DomainEvent) -> None:
    if event.subject_id is None:
        return
    engine = AccountingSyncEngine(ctx, scope.repo(AccountingRepositories.on))
    await engine.reconcile(EVENT_SOURCES[event.type], event.subject_id)


def install() -> None:
    """Called at app and worker start-up (idempotent)."""
    event_hooks.register(HOOK_NAME, frozenset(EVENT_SOURCES), _hook)
