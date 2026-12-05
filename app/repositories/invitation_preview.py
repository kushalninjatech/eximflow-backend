"""The public invitation preview's reads (#61, ACC-03).

The only cross-tenant read is `tenant_for` (the SECURITY DEFINER function `invitation_tenant`,
migration 0311, which returns a tenant id and nothing else). `load` runs in that tenant's own RLS
transaction, so it can only ever see that tenant's invitation.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select, text

from app.models.invitation import Invitation
from app.models.outbox import OutboxItem
from app.models.tenant import Tenant
from app.models.user import User
from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class InvitationPreviewRow:
    invitation: Invitation
    tenant: Tenant
    # The outbox item that sends it (its failure shows as a closed invitation).
    outbox_item: OutboxItem | None
    inviter: User | None


class InvitationPreviewRepository(BaseRepository[Invitation]):
    model = Invitation

    async def tenant_for(self, invitation_id: uuid.UUID) -> uuid.UUID | None:
        """Cross-tenant lookup through a SECURITY DEFINER function: returns the tenant id only."""
        row = await self.db.execute(
            text("SELECT invitation_tenant(:invitation_id)"), {"invitation_id": invitation_id}
        )
        value = row.scalar_one_or_none()
        return value if isinstance(value, uuid.UUID) else None

    async def load(self, invitation_id: uuid.UUID) -> InvitationPreviewRow | None:
        """The invitation (RLS: the session's tenant only), its workspace, its outbox item and the
        person who sent it; None when the session's tenant has no such invitation."""
        stmt = (
            select(Invitation, Tenant, OutboxItem, User)
            .join(Tenant, Tenant.id == Invitation.tenant_id)
            .outerjoin(OutboxItem, OutboxItem.id == Invitation.outbox_item_id)
            .outerjoin(User, User.id == Invitation.created_by)
            .where(Invitation.id == invitation_id)
        )
        row = (await self.db.execute(stmt)).first()
        if row is None:
            return None
        return InvitationPreviewRow(
            invitation=row[0], tenant=row[1], outbox_item=row[2], inviter=row[3]
        )
