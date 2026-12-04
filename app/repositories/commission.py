"""Data access for commission agreements (ADR 0411). Tenant-scoped by RLS; the list is
keyset-paginated by start date. Party facts (names, roles, country) are read in one query per
call, never per row."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from sqlalchemy import func, select

from app.core.order_constants import CommissionAgreementStatus, SalesOrderStatus
from app.models.commission import CommissionAgreement
from app.models.orders import SalesOrder
from app.models.party import Party
from app.repositories.base import BaseRepository

# Orders that still count as using an agreement (archiving it would orphan them).
_CLOSED_ORDER = (SalesOrderStatus.CLOSED.value, SalesOrderStatus.CANCELLED.value)


@dataclass(frozen=True, slots=True)
class PartyFacts:
    id: uuid.UUID
    name: str
    roles: tuple[str, ...]
    country: str | None


class CommissionAgreementRepository(BaseRepository[CommissionAgreement]):
    model = CommissionAgreement

    async def get_one(
        self, agreement_id: uuid.UUID, *, lock: bool = False, share: bool = False
    ) -> CommissionAgreement | None:
        """A live agreement (archived ones are gone for the API). `lock` takes it FOR UPDATE (to
        change it), `share` FOR SHARE (to point an order at it while nobody archives it)."""
        stmt = select(CommissionAgreement).where(
            CommissionAgreement.id == agreement_id, CommissionAgreement.archived_at.is_(None)
        )
        if lock:
            stmt = stmt.with_for_update()
        elif share:
            stmt = stmt.with_for_update(read=True)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        *,
        agent_id: uuid.UUID | None,
        statuses: Sequence[str] | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[CommissionAgreement], str | None]:
        stmt = select(CommissionAgreement).where(CommissionAgreement.archived_at.is_(None))
        if agent_id is not None:
            stmt = stmt.where(CommissionAgreement.agent_id == agent_id)
        if statuses:
            stmt = stmt.where(CommissionAgreement.status.in_(statuses))
        return await self.page(
            stmt,
            sort=[
                CommissionAgreement.valid_from,
                CommissionAgreement.created_at,
                CommissionAgreement.id,
            ],
            cursor=cursor,
            limit=limit,
        )

    async def active_for_agent(
        self, agent_id: uuid.UUID, *, share: bool = False
    ) -> builtins.list[CommissionAgreement]:
        """Every live, active agreement with this representative (a handful at most); `share`
        locks them FOR SHARE, so an archive or edit running meanwhile waits for this transaction
        (or, having committed first, is seen: the row drops out when re-checked)."""
        stmt = (
            select(CommissionAgreement)
            .where(
                CommissionAgreement.agent_id == agent_id,
                CommissionAgreement.status == CommissionAgreementStatus.ACTIVE.value,
                CommissionAgreement.archived_at.is_(None),
            )
            .order_by(CommissionAgreement.valid_from, CommissionAgreement.id)
        )
        if share:
            stmt = stmt.with_for_update(read=True)
        return list((await self.db.execute(stmt)).scalars())

    async def open_orders_using(self, agreement_id: uuid.UUID, *, limit: int = 5) -> list[str]:
        """References of live sales orders, not closed or cancelled, that use the agreement."""
        stmt = (
            select(SalesOrder.ref)
            .where(
                SalesOrder.commission_agreement_id == agreement_id,
                SalesOrder.archived_at.is_(None),
                SalesOrder.status.not_in(_CLOSED_ORDER),
            )
            .order_by(SalesOrder.ref)
            .limit(limit)
        )
        return list((await self.db.execute(stmt)).scalars())

    # ---------------------------------------------------------------- parties

    async def parties(
        self, ids: Iterable[uuid.UUID], *, include_archived: bool = False
    ) -> dict[uuid.UUID, PartyFacts]:
        """Live parties by id (archived ones too with `include_archived`): display name (else
        legal name), roles and country."""
        unique = list(set(ids))
        if not unique:
            return {}
        stmt = select(
            Party.id,
            func.coalesce(Party.display_name, Party.legal_name),
            Party.roles,
            Party.country,
        ).where(Party.id.in_(unique))
        if not include_archived:
            stmt = stmt.where(Party.archived_at.is_(None))
        return {
            row[0]: PartyFacts(row[0], row[1], tuple(row[2]), row[3])
            for row in (await self.db.execute(stmt)).all()
        }

    async def names(self, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
        """Display names of parties, archived ones included (an agreement keeps its name)."""
        unique = list(set(ids))
        if not unique:
            return {}
        stmt = select(Party.id, func.coalesce(Party.display_name, Party.legal_name)).where(
            Party.id.in_(unique)
        )
        return {row[0]: row[1] for row in (await self.db.execute(stmt)).all()}
