"""Screening a party when it is created, renamed, moved to another country or restored (ADR 0235
§3): an in-transaction subscriber to the party module's events (ADR 0076's hooks), so the
screening commits with the change. A failing screening is logged and undone without failing the
party write; the holds screen a party that isn't screened against the current lists anyway.
"""

from __future__ import annotations

from typing import Final

from app.core.screening_constants import ScreeningTrigger
from app.core.tenancy import TenantContext
from app.models.audit import DomainEvent
from app.repositories import event_hooks
from app.repositories.event_hooks import HookScope
from app.services.screening.service import PartyScreeningRepositories, PartyScreeningService

HOOK_NAME: Final = "screening.parties"
TRIGGERS: Final = {
    "party.created": ScreeningTrigger.PARTY_CREATED,
    "party.updated": ScreeningTrigger.PARTY_CHANGED,
    "party.restored": ScreeningTrigger.PARTY_RESTORED,
}
# A change to anything else (terms, contacts, notes) doesn't change what is screened.
SCREENED_FIELDS: Final = frozenset({"legal_name", "display_name", "country"})


async def _hook(scope: HookScope, ctx: TenantContext, event: DomainEvent) -> None:
    trigger = TRIGGERS.get(event.type)
    if trigger is None or event.subject_id is None:
        return
    if trigger is ScreeningTrigger.PARTY_CHANGED:
        fields = (event.payload or {}).get("fields") or []
        if not SCREENED_FIELDS.intersection(fields):
            return
    service = PartyScreeningService(ctx, scope.repo(PartyScreeningRepositories.on))
    await service.screen_party(event.subject_id, trigger=trigger)


def install() -> None:
    """Called at app and worker start-up (idempotent)."""
    event_hooks.register(HOOK_NAME, frozenset(TRIGGERS), _hook)
