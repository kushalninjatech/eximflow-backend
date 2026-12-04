"""Share links (ADR 0391). Tenant-scoped by RLS like every repository; the only cross-tenant read
is `tenant_for_key` (the SECURITY DEFINER function `tenant_for_share_link`, migration 0492, which
returns a tenant id and nothing else).

Every read joins the link's shipment, so a member limited to some legal entities (ADR 0130) sees
only the links of shipments they can see."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import Select, and_, select, text
from sqlalchemy.sql.elements import ColumnElement

from app.core.share_tokens import ShareLinkStatus
from app.models.document import Document
from app.models.share_link import ShareLink
from app.models.shipment import Shipment
from app.models.user import User
from app.repositories.base import BaseRepository


def _status_is(status: ShareLinkStatus, now: datetime) -> ColumnElement[bool]:
    """The SQL twin of `share_tokens.status_of`."""
    live = ShareLink.revoked_at.is_(None)
    if status is ShareLinkStatus.REVOKED:
        return ShareLink.revoked_at.is_not(None)
    if status is ShareLinkStatus.PENDING_APPROVAL:
        return and_(live, ShareLink.approved.is_(False))
    if status is ShareLinkStatus.EXPIRED:
        return and_(live, ShareLink.approved.is_(True), ShareLink.expires_at <= now)
    return and_(live, ShareLink.approved.is_(True), ShareLink.expires_at > now)


class ShareLinkRepository(BaseRepository[ShareLink]):
    model = ShareLink

    def _visible(self) -> Select[ShareLink]:
        return select(ShareLink).join(Shipment, Shipment.id == ShareLink.shipment_id)

    async def get_visible(self, link_id: uuid.UUID, *, lock: bool = False) -> ShareLink | None:
        stmt = self._visible().where(ShareLink.id == link_id)
        if lock:
            stmt = stmt.with_for_update(of=ShareLink)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        *,
        now: datetime,
        shipment_id: uuid.UUID | None,
        status: ShareLinkStatus | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[ShareLink], str | None]:
        """Newest first, keyset-paged on `(created_at, id)`."""
        stmt = self._visible()
        if shipment_id is not None:
            stmt = stmt.where(ShareLink.shipment_id == shipment_id)
        if status is not None:
            stmt = stmt.where(_status_is(status, now))
        return await self.page(
            stmt,
            sort=[ShareLink.created_at, ShareLink.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def by_key_id(self, key_id: str) -> ShareLink | None:
        stmt = select(ShareLink).where(ShareLink.key_id == key_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def tenant_for_key(self, key_id: str) -> uuid.UUID | None:
        """Which workspace holds a link with this public id, whatever its state (no rows read)."""
        row = await self.db.execute(
            text("SELECT tenant_for_share_link(:key_id)"), {"key_id": key_id}
        )
        value = row.scalar_one_or_none()
        return uuid.UUID(str(value)) if value is not None else None

    # ---------------------------------------------------------------- what a link points at

    async def shipment(self, shipment_id: uuid.UUID) -> Shipment | None:
        """The shipment, archived or not, if the caller can see it."""
        stmt = select(Shipment).where(Shipment.id == shipment_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def documents_on_shipment(
        self, shipment_id: uuid.UUID, document_ids: Sequence[uuid.UUID]
    ) -> set[uuid.UUID]:
        """Which of `document_ids` are live (not archived) documents of the shipment."""
        if not document_ids:
            return set()
        stmt = select(Document.id).where(
            Document.id.in_(set(document_ids)),
            Document.shipment_id == shipment_id,
            Document.archived_at.is_(None),
        )
        return set((await self.db.execute(stmt)).scalars())

    async def shipment_refs(self, shipment_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not shipment_ids:
            return {}
        stmt = select(Shipment.id, Shipment.ref).where(Shipment.id.in_(set(shipment_ids)))
        return {r[0]: str(r[1]) for r in (await self.db.execute(stmt)).all()}

    async def user_names(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not ids:
            return {}
        stmt = select(User.id, User.full_name).where(User.id.in_(set(ids)))
        return {r[0]: str(r[1]) for r in (await self.db.execute(stmt)).all()}
