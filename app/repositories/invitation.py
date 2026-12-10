"""Invitation data access (tenant-scoped by RLS), with the outbox item that sends each one."""

from __future__ import annotations

import builtins
import uuid
from datetime import datetime

from sqlalchemy import ColumnElement, case, func, literal, select

from app.core.access_constants import OPEN_INVITATION_STATUSES, InvitationStatus
from app.core.constants import OutboxStatus
from app.models.invitation import Invitation
from app.models.outbox import OutboxItem
from app.repositories.base import BaseRepository

_OPEN = [s.value for s in OPEN_INVITATION_STATUSES]


class InvitationRepository(BaseRepository[Invitation]):
    model = Invitation

    async def get_locked(self, invitation_id: uuid.UUID) -> Invitation | None:
        stmt = select(Invitation).where(Invitation.id == invitation_id).with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def open_for_email(self, email: str, *, lock: bool = False) -> Invitation | None:
        stmt = select(Invitation).where(
            Invitation.email == email.strip().lower(), Invitation.status.in_(_OPEN)
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def count_open(self, now: datetime) -> int:
        """Invitations still able to become a member (open and not past their expiry)."""
        stmt = (
            select(func.count())
            .select_from(Invitation)
            .where(Invitation.status.in_(_OPEN), Invitation.expires_at > now)
        )
        return int(await self.db.scalar(stmt) or 0)

    async def search(
        self,
        *,
        statuses: builtins.list[InvitationStatus] | None,
        now: datetime,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[Invitation], str | None]:
        """Filter on the status people see (`shown_status`), not the stored one."""
        stmt = select(Invitation)
        if statuses:
            stmt = stmt.outerjoin(OutboxItem, OutboxItem.id == Invitation.outbox_item_id).where(
                shown_status(now).in_([s.value for s in statuses])
            )
        return await self.page(
            stmt,
            sort=[Invitation.created_at, Invitation.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def outbox_items(self, ids: builtins.list[uuid.UUID]) -> dict[uuid.UUID, OutboxItem]:
        if not ids:
            return {}
        stmt = select(OutboxItem).where(OutboxItem.id.in_(ids))
        return {item.id: item for item in (await self.db.execute(stmt)).scalars()}

    async def latest_for_email(self, email: str) -> Invitation | None:
        stmt = (
            select(Invitation)
            .where(Invitation.email == email.strip().lower())
            .order_by(Invitation.created_at.desc(), Invitation.id.desc())
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()


def shown_status(now: datetime) -> ColumnElement[str]:
    """SQL twin of `access_service._status` (needs the outer join to the invitation's outbox
    item): an open invitation reads `failed` when its delivery failed, `expired` past its date,
    `sent` once the provider has it; closed ones read their stored status."""
    return case(
        (Invitation.status.not_in(_OPEN), Invitation.status),
        (OutboxItem.status == OutboxStatus.FAILED.value, literal(InvitationStatus.FAILED.value)),
        (Invitation.expires_at <= now, literal(InvitationStatus.EXPIRED.value)),
        (OutboxItem.status == OutboxStatus.SENT.value, literal(InvitationStatus.SENT.value)),
        else_=Invitation.status,
    )
