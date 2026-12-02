"""Recheck stored party tax ids against today's country packs (ADR 0119 §1, the backfill).

Ids entered before validation existed, imported as untyped, or written before a pack got stricter
are never rejected after the fact: the recheck stores each id's current status, so the ones that
fail are *flagged* (`invalid`) and can be listed with `GET /parties?tax_id_status=invalid`. Values
and types are left exactly as stored; only the status key changes, so the party's version (and its
ETag) stays the same. Every party whose statuses changed gets an audit entry; each batch that
flags something emits one `party.tax_ids_flagged` event for the activity feed.

Run by `scripts/recheck_tax_ids.py` after a deploy that changes a pack's tax-id rules.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from app.core import copy
from app.core.constants import ActorType, AuditAction
from app.core.setup_constants import TaxIdStatus
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, tenant_session
from app.packs.tax_id_check import assess_tax_ids
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.party import PartyRepository

BATCH = 200


@dataclass
class RecheckReport:
    checked: int = 0  # parties holding tax ids
    changed: int = 0  # parties whose stored statuses changed
    flagged: int = 0  # parties that now hold at least one invalid id (newly or still)
    last_id: uuid.UUID | None = None
    flagged_ids: list[uuid.UUID] = field(default_factory=list)

    def add(self, other: RecheckReport) -> None:
        self.checked += other.checked
        self.changed += other.changed
        self.flagged += other.flagged
        self.flagged_ids.extend(other.flagged_ids)
        self.last_id = other.last_id or self.last_id


class TaxIdReviewService:
    def __init__(
        self,
        ctx: TenantContext,
        parties: PartyRepository,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._parties = parties
        self._audit = audit
        self._events = events

    async def recheck_batch(
        self, *, after: uuid.UUID | None = None, limit: int = BATCH
    ) -> RecheckReport:
        """Recheck the next `limit` parties after `after` (by id); `last_id` is None when done."""
        report = RecheckReport()
        rows = await self._parties.with_tax_ids_after(after, limit)
        for party in rows:
            report.checked += 1
            current: list[dict[str, Any]] = list(party.tax_ids or [])
            assessed = assess_tax_ids(party.country, current)
            updated = [
                {**entry, "status": a.status.value}
                for entry, a in zip(current, assessed, strict=True)
            ]
            invalid = [a for a in assessed if a.status is TaxIdStatus.INVALID]
            if invalid:
                report.flagged += 1
            if updated == current:
                continue
            report.changed += 1
            before = [e.get("status") for e in current]
            party.tax_ids = updated
            newly = [
                a.type
                for a, old in zip(assessed, before, strict=True)
                if a.status is TaxIdStatus.INVALID and old != TaxIdStatus.INVALID.value
            ]
            if newly:
                report.flagged_ids.append(party.id)
            await self._audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type="party",
                subject_id=party.id,
                summary=(
                    copy.SETUP["tax_ids_flagged"].format(types=", ".join(newly))
                    if newly
                    else copy.SETUP["tax_ids_rechecked"]
                ),
                changes={
                    "tax_ids.status": {
                        "from": before,
                        "to": [a.status.value for a in assessed],
                    }
                },
            )
        await self._parties.flush()
        if report.flagged_ids:
            await self._events.append(
                self._ctx,
                type="party.tax_ids_flagged",
                subject_type="party",
                subject_id=None,
                payload={"party_ids": [str(i) for i in report.flagged_ids]},
            )
        report.last_id = rows[-1].id if len(rows) == limit else None
        return report


async def recheck_tenant(
    tenant_id: uuid.UUID, sessions: SessionMaker, *, batch: int = BATCH
) -> RecheckReport:
    """Recheck all of a tenant's parties, one RLS transaction per batch (short row locks)."""
    ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
    total = RecheckReport()
    after: uuid.UUID | None = None
    while True:
        async with tenant_session(ctx, sessions) as s:
            report = await TaxIdReviewService(
                ctx, PartyRepository(s), AuditRepository(s), EventRepository(s)
            ).recheck_batch(after=after, limit=batch)
        total.add(report)
        if report.last_id is None:
            return total
        after = report.last_id
