"""Data access for outside people and their access grants (ADR 0410). Tenant-scoped by RLS; lists
are keyset-paginated newest first."""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError

from app.core import copy
from app.core.access_constants import AuthOutboxKind
from app.core.constants import ExternalGrantSubject
from app.core.exceptions import ConflictError
from app.models.external_user import ExternalAccessGrant, ExternalUser
from app.models.membership import Membership
from app.models.orders import PurchaseOrder
from app.models.outbox import OutboxItem
from app.models.party import Party
from app.models.shipment import Shipment
from app.models.user import User
from app.repositories.base import BaseRepository

EMAIL_INDEX = "ux_external_users_tenant_email_live"
# The outbox subject of every invitation item of an outside person.
SUBJECT = "external_user"


def _like(q: str) -> str:
    escaped = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _email_taken(exc: IntegrityError) -> Exception:
    """A concurrent invite took the address between the service's check and the write."""
    if EMAIL_INDEX not in str(exc.orig):
        return exc
    return ConflictError(
        copy.EXTERNAL_USERS["exists_race"], details={"code": "external_user_exists"}
    )


@dataclass(frozen=True)
class ExternalUserFilters:
    q: str | None = None
    kind: str | None = None
    status: str | None = None
    party_id: uuid.UUID | None = None
    include_archived: bool = False


@dataclass(frozen=True)
class PartyInfo:
    id: uuid.UUID
    name: str
    country: str
    roles: tuple[str, ...]


# Which shipment column names the party, per kind (ADR 0410 §2).
SHIPMENT_PARTY_COLUMN = {
    "cha": Shipment.cha_id,
    "forwarder": Shipment.forwarder_id,
    "buyer": Shipment.customer_id,
    "supplier": Shipment.shipper_id,
}


class ExternalUserRepository(BaseRepository[ExternalUser]):
    model = ExternalUser

    async def add(self, obj: ExternalUser) -> ExternalUser:
        try:
            return await super().add(obj)
        except IntegrityError as exc:
            raise _email_taken(exc) from exc

    async def get_one(
        self, external_user_id: uuid.UUID, *, lock: bool = False
    ) -> ExternalUser | None:
        """The row, archived or not."""
        stmt = select(ExternalUser).where(ExternalUser.id == external_user_id)
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def live_by_email(self, email: str) -> ExternalUser | None:
        stmt = select(ExternalUser).where(
            func.lower(ExternalUser.email) == email.strip().lower(),
            ExternalUser.archived_at.is_(None),
        )
        return (await self.db.execute(stmt.limit(1))).scalar_one_or_none()

    async def search(
        self, filters: ExternalUserFilters, *, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[ExternalUser], str | None]:
        stmt = select(ExternalUser)
        if not filters.include_archived:
            stmt = stmt.where(ExternalUser.archived_at.is_(None))
        if filters.kind:
            stmt = stmt.where(ExternalUser.kind == filters.kind)
        if filters.status:
            stmt = stmt.where(ExternalUser.status == filters.status)
        if filters.party_id is not None:
            stmt = stmt.where(ExternalUser.party_id == filters.party_id)
        if filters.q and filters.q.strip():
            like = _like(filters.q)
            party_match = select(Party.id).where(
                or_(Party.legal_name.ilike(like), Party.display_name.ilike(like))
            )
            stmt = stmt.where(
                or_(
                    ExternalUser.name.ilike(like),
                    ExternalUser.email.ilike(like),
                    ExternalUser.party_id.in_(party_match),
                )
            )
        return await self.page(
            stmt,
            sort=[ExternalUser.created_at, ExternalUser.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )


class ExternalAccessGrantRepository(BaseRepository[ExternalAccessGrant]):
    model = ExternalAccessGrant

    async def for_users(
        self, ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[ExternalAccessGrant]]:
        out: dict[uuid.UUID, builtins.list[ExternalAccessGrant]] = defaultdict(list)
        if not ids:
            return out
        stmt = (
            select(ExternalAccessGrant)
            .where(ExternalAccessGrant.external_user_id.in_(list(set(ids))))
            .order_by(ExternalAccessGrant.created_at, ExternalAccessGrant.id)
        )
        for row in (await self.db.execute(stmt)).scalars():
            out[row.external_user_id].append(row)
        return out

    async def replace(
        self,
        tenant_id: uuid.UUID,
        external_user_id: uuid.UUID,
        grants: Iterable[tuple[ExternalGrantSubject, uuid.UUID]],
    ) -> None:
        """Replace the whole set in the caller's transaction (all or nothing)."""
        await self.db.execute(
            delete(ExternalAccessGrant).where(
                ExternalAccessGrant.external_user_id == external_user_id
            )
        )
        rows = [
            ExternalAccessGrant(
                tenant_id=tenant_id,
                external_user_id=external_user_id,
                subject_type=subject.value,
                subject_id=subject_id,
            )
            for subject, subject_id in grants
        ]
        self.db.add_all(rows)
        await self.db.flush()


class ExternalLookups(BaseRepository[Party]):
    """Reads of other modules' rows the outside-people service checks against (all RLS-scoped):
    parties, shipments, purchase orders, member names and invitation outbox items."""

    model = Party

    async def live_party(self, party_id: uuid.UUID) -> PartyInfo | None:
        stmt = select(Party).where(Party.id == party_id, Party.archived_at.is_(None))
        row = (await self.db.execute(stmt)).scalar_one_or_none()
        return _party_info(row) if row is not None else None

    async def parties(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, PartyInfo]:
        """Archived or not: a read shows the party the person was linked to."""
        if not ids:
            return {}
        stmt = select(Party).where(Party.id.in_(list(set(ids))))
        return {p.id: _party_info(p) for p in (await self.db.execute(stmt)).scalars()}

    async def party_shipments(
        self, kind: str, party_id: uuid.UUID, ids: Sequence[uuid.UUID]
    ) -> set[uuid.UUID]:
        """Of `ids`, the live shipments where the party plays the kind's role."""
        if not ids:
            return set()
        column = SHIPMENT_PARTY_COLUMN[kind]
        stmt = select(Shipment.id).where(
            Shipment.id.in_(list(set(ids))),
            column == party_id,
            Shipment.archived_at.is_(None),
        )
        return set((await self.db.execute(stmt)).scalars())

    async def supplier_purchase_orders(
        self, party_id: uuid.UUID, ids: Sequence[uuid.UUID]
    ) -> set[uuid.UUID]:
        """Of `ids`, the live purchase orders to the party (as supplier)."""
        if not ids:
            return set()
        stmt = select(PurchaseOrder.id).where(
            PurchaseOrder.id.in_(list(set(ids))),
            PurchaseOrder.supplier_id == party_id,
            PurchaseOrder.archived_at.is_(None),
        )
        return set((await self.db.execute(stmt)).scalars())

    async def member_names(self, user_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        """Names of people who are or were members of this workspace (memberships are RLS-scoped;
        users are global, so the query starts from memberships)."""
        ids = [u for u in set(user_ids) if u is not None]
        if not ids:
            return {}
        stmt = (
            select(User.id, User.full_name)
            .join(Membership, Membership.user_id == User.id)
            .where(User.id.in_(ids))
        )
        return {uid: name for uid, name in (await self.db.execute(stmt)).all()}

    async def invite_items(self, external_user_id: uuid.UUID) -> builtins.list[OutboxItem]:
        """The person's invitation outbox items, newest first."""
        stmt = (
            select(OutboxItem)
            .where(
                OutboxItem.subject_type == SUBJECT,
                OutboxItem.subject_id == external_user_id,
                OutboxItem.kind == AuthOutboxKind.EXTERNAL_INVITE.value,
            )
            .order_by(OutboxItem.created_at.desc(), OutboxItem.id.desc())
        )
        return list((await self.db.execute(stmt)).scalars())

    async def outbox_state(self, item_id: uuid.UUID) -> tuple[str, str | None]:
        """(status, provider id) of an outbox item as stored now, not as first loaded."""
        stmt = select(OutboxItem.status, OutboxItem.provider_message_id).where(
            OutboxItem.id == item_id
        )
        status, provider_id = (await self.db.execute(stmt)).one()
        return str(status), provider_id

    async def revoke_count(self, external_user_id: uuid.UUID) -> int:
        stmt = select(func.count()).where(
            OutboxItem.subject_type == SUBJECT,
            OutboxItem.subject_id == external_user_id,
            OutboxItem.kind == AuthOutboxKind.EXTERNAL_REVOKE.value,
        )
        return int((await self.db.execute(stmt)).scalar_one())


def _party_info(p: Party) -> PartyInfo:
    return PartyInfo(
        id=p.id,
        name=p.display_name or p.legal_name,
        country=p.country,
        roles=tuple(p.roles or ()),
    )


# --- #182 portal session (ADR 0410 §5)
from datetime import datetime  # noqa: E402

from sqlalchemy import text, update  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.models.tenant import Tenant  # noqa: E402


@dataclass(frozen=True)
class PortalLink:
    """Where an outside person has a row: nothing else crosses tenants."""

    tenant_id: uuid.UUID
    external_user_id: uuid.UUID


class PortalLinkLookup:
    """Cross-tenant lookups for the portal sign-in resolver, through the SECURITY DEFINER
    functions of migration 0801 (they return tenant and row ids only). Call in a system session."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def for_subject(self, subject: str) -> builtins.list[PortalLink]:
        """Every row (archived or not) linked to the Clerk user."""
        return await self._call("SELECT * FROM portal_links_for_subject(:v)", subject)

    async def invitations_for_email(self, email: str) -> builtins.list[PortalLink]:
        """Live rows invited at the address that no Clerk user is linked to yet."""
        return await self._call("SELECT * FROM portal_invitations_for_email(:v)", email)

    async def _call(self, sql: str, value: str) -> builtins.list[PortalLink]:
        rows = (await self.db.execute(text(sql), {"v": value})).all()
        return [PortalLink(tenant_id=r[0], external_user_id=r[1]) for r in rows]

    async def tenants(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Tenant]:
        """The workspaces (a global table) by id."""
        if not ids:
            return {}
        stmt = select(Tenant).where(Tenant.id.in_(list(set(ids))))
        return {t.id: t for t in (await self.db.execute(stmt)).scalars()}


class PortalUserRepository(BaseRepository[ExternalUser]):
    """The resolver's reads and writes inside the person's tenant (RLS-scoped)."""

    model = ExternalUser

    async def touch_seen(self, external_user_id: uuid.UUID, at: datetime) -> None:
        """`last_seen_at` only: not a change a member made, so `version` stays."""
        await self.db.execute(
            update(ExternalUser)
            .where(ExternalUser.id == external_user_id)
            .values(last_seen_at=at)
            .execution_options(synchronize_session=False)
        )

    async def granted(
        self, external_user_id: uuid.UUID
    ) -> tuple[frozenset[uuid.UUID], frozenset[uuid.UUID]]:
        """(shipment ids, purchase order ids) granted to the person."""
        stmt = select(ExternalAccessGrant.subject_type, ExternalAccessGrant.subject_id).where(
            ExternalAccessGrant.external_user_id == external_user_id
        )
        shipments: set[uuid.UUID] = set()
        orders: set[uuid.UUID] = set()
        for subject_type, subject_id in (await self.db.execute(stmt)).all():
            if subject_type == ExternalGrantSubject.SHIPMENT.value:
                shipments.add(subject_id)
            elif subject_type == ExternalGrantSubject.PURCHASE_ORDER.value:
                orders.add(subject_id)
        return frozenset(shipments), frozenset(orders)


# --- end #182
