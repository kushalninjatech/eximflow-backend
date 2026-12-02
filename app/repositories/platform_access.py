"""Custom roles, API keys and webhooks (ADR 0145-0147). Tenant-scoped by RLS like every
repository; the only cross-tenant read is `tenant_for_key` (a SECURITY DEFINER function that
returns a tenant id, migration 0075)."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select, text, update

from app.core.constants import MembershipStatus
from app.core.platform_constants import ApiKeyStatus, WebhookStatus
from app.models.membership import Membership
from app.models.outbox import OutboxItem
from app.models.platform_access import (
    ApiKey,
    ApiKeyRequest,
    CustomRole,
    WebhookDelivery,
    WebhookDeliveryAttempt,
    WebhookSubscription,
)
from app.models.user import User
from app.repositories.base import BaseRepository

# ---------------------------------------------------------------- custom roles


class CustomRoleRepository(BaseRepository[CustomRole]):
    model = CustomRole

    async def search(self, *, include_archived: bool = False) -> builtins.list[CustomRole]:
        stmt = select(CustomRole)
        if not include_archived:
            stmt = stmt.where(CustomRole.archived_at.is_(None))
        stmt = stmt.order_by(func.lower(CustomRole.name), CustomRole.id)
        return list((await self.db.execute(stmt)).scalars())

    async def get_locked(self, role_id: uuid.UUID) -> CustomRole | None:
        stmt = select(CustomRole).where(CustomRole.id == role_id).with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def by_name(self, name: str) -> CustomRole | None:
        stmt = select(CustomRole).where(
            func.lower(CustomRole.name) == name.strip().lower(), CustomRole.archived_at.is_(None)
        )
        return (await self.db.execute(stmt)).scalars().first()

    async def count_live(self) -> int:
        stmt = select(func.count()).select_from(CustomRole).where(CustomRole.archived_at.is_(None))
        return int((await self.db.execute(stmt)).scalar_one())

    async def by_ids(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, CustomRole]:
        if not ids:
            return {}
        stmt = select(CustomRole).where(CustomRole.id.in_(list(ids)))
        return {r.id: r for r in (await self.db.execute(stmt)).scalars()}

    async def member_counts(self) -> dict[uuid.UUID, int]:
        """Active members per custom role."""
        stmt = (
            select(Membership.custom_role_id, func.count())
            .where(
                Membership.custom_role_id.is_not(None),
                Membership.status == MembershipStatus.ACTIVE.value,
            )
            .group_by(Membership.custom_role_id)
        )
        return {r[0]: int(r[1]) for r in (await self.db.execute(stmt)).all() if r[0] is not None}

    async def dependents(self, role_id: uuid.UUID) -> dict[str, int]:
        """What still uses a role: members (any status) and live webhook subscriptions."""
        members = (
            select(func.count()).select_from(Membership).where(Membership.custom_role_id == role_id)
        )
        hooks = (
            select(func.count())
            .select_from(WebhookSubscription)
            .where(
                WebhookSubscription.custom_role_id == role_id,
                WebhookSubscription.archived_at.is_(None),
            )
        )
        return {
            "members": int((await self.db.execute(members)).scalar_one()),
            "webhook_subscriptions": int((await self.db.execute(hooks)).scalar_one()),
        }


# ---------------------------------------------------------------- API keys


@dataclass(frozen=True)
class KeyHolder:
    """The member an API key acts for, with the user behind the membership."""

    membership: Membership
    user: User


class ApiKeyRepository(BaseRepository[ApiKey]):
    model = ApiKey

    async def tenant_for_key(self, key_id: str) -> uuid.UUID | None:
        """Which workspace holds an active, unexpired key with this public id (no rows read)."""
        row = await self.db.execute(text("SELECT tenant_for_api_key(:key_id)"), {"key_id": key_id})
        value = row.scalar_one_or_none()
        return uuid.UUID(str(value)) if value is not None else None

    async def by_key_id(self, key_id: str) -> ApiKey | None:
        stmt = select(ApiKey).where(ApiKey.key_id == key_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def get_locked(self, key_row_id: uuid.UUID) -> ApiKey | None:
        stmt = select(ApiKey).where(ApiKey.id == key_row_id).with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        *,
        include_revoked: bool,
        member_id: uuid.UUID | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[ApiKey], str | None]:
        stmt = select(ApiKey)
        if not include_revoked:
            stmt = stmt.where(ApiKey.status == ApiKeyStatus.ACTIVE.value)
        if member_id is not None:
            stmt = stmt.where(ApiKey.member_id == member_id)
        return await self.page(
            stmt, sort=[ApiKey.created_at, ApiKey.id], cursor=cursor, limit=limit, descending=True
        )

    async def count_active(self) -> int:
        stmt = (
            select(func.count())
            .select_from(ApiKey)
            .where(ApiKey.status == ApiKeyStatus.ACTIVE.value)
        )
        return int((await self.db.execute(stmt)).scalar_one())

    async def holder(self, membership_id: uuid.UUID) -> KeyHolder | None:
        stmt = (
            select(Membership, User)
            .join(User, User.id == Membership.user_id)
            .where(Membership.id == membership_id)
        )
        row = (await self.db.execute(stmt)).first()
        return KeyHolder(row[0], row[1]) if row is not None else None

    async def holders(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, KeyHolder]:
        if not ids:
            return {}
        stmt = (
            select(Membership, User)
            .join(User, User.id == Membership.user_id)
            .where(Membership.id.in_(list(ids)))
        )
        return {m.id: KeyHolder(m, u) for m, u in (await self.db.execute(stmt)).all()}

    async def touch(self, key: ApiKey, *, now: datetime, ip: str | None, resolution_s: int) -> None:
        """Record last use, at most once per `resolution_s` per key (no write per request)."""
        if (
            key.last_used_at is not None
            and now - key.last_used_at < timedelta(seconds=resolution_s)
            and key.last_used_ip == ip
        ):
            return
        await self.db.execute(
            update(ApiKey)
            .where(ApiKey.id == key.id)
            .values(last_used_at=now, last_used_ip=ip)
            .execution_options(synchronize_session=False)
        )

    async def revoke_for_member(
        self, member_id: uuid.UUID, *, now: datetime, by: uuid.UUID | None
    ) -> int:
        result = await self.db.execute(
            update(ApiKey)
            .where(ApiKey.member_id == member_id, ApiKey.status == ApiKeyStatus.ACTIVE.value)
            .values(status=ApiKeyStatus.REVOKED.value, revoked_at=now, revoked_by=by)
            .execution_options(synchronize_session=False)
        )
        return int(getattr(result, "rowcount", 0) or 0)


class ApiKeyRequestRepository(BaseRepository[ApiKeyRequest]):
    """The audit of key use (append-only)."""

    model = ApiKeyRequest

    async def log(self, row: ApiKeyRequest) -> None:
        self.db.add(row)
        await self.db.flush()

    async def requests(
        self, key_row_id: uuid.UUID, *, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[ApiKeyRequest], str | None]:
        stmt = select(ApiKeyRequest).where(ApiKeyRequest.api_key_id == key_row_id)
        return await self.page(
            stmt,
            sort=[ApiKeyRequest.created_at, ApiKeyRequest.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def purge_requests(self, *, before: datetime, limit: int) -> int:
        result = await self.db.execute(
            text("SELECT purge_api_key_requests(:before, :n)"), {"before": before, "n": limit}
        )
        return int(result.scalar_one())


# ---------------------------------------------------------------- webhooks


@dataclass(frozen=True)
class DeliveryRow:
    delivery: WebhookDelivery
    outbox: OutboxItem | None


class WebhookSubscriptionRepository(BaseRepository[WebhookSubscription]):
    model = WebhookSubscription

    async def search(
        self, *, include_archived: bool, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[WebhookSubscription], str | None]:
        stmt = select(WebhookSubscription)
        if not include_archived:
            stmt = stmt.where(WebhookSubscription.archived_at.is_(None))
        return await self.page(
            stmt,
            sort=[WebhookSubscription.created_at, WebhookSubscription.id],
            cursor=cursor,
            limit=limit,
        )

    async def get_locked(self, subscription_id: uuid.UUID) -> WebhookSubscription | None:
        stmt = (
            select(WebhookSubscription)
            .where(WebhookSubscription.id == subscription_id)
            .with_for_update()
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def count_live(self) -> int:
        stmt = (
            select(func.count())
            .select_from(WebhookSubscription)
            .where(WebhookSubscription.archived_at.is_(None))
        )
        return int((await self.db.execute(stmt)).scalar_one())

    async def active_for(self, event_type: str) -> builtins.list[WebhookSubscription]:
        stmt = (
            select(WebhookSubscription)
            .where(
                WebhookSubscription.archived_at.is_(None),
                WebhookSubscription.status == WebhookStatus.ACTIVE.value,
                WebhookSubscription.event_types.contains([event_type]),
            )
            .order_by(WebhookSubscription.id)
        )
        return list((await self.db.execute(stmt)).scalars())


class WebhookDeliveryRepository(BaseRepository[WebhookDelivery]):
    model = WebhookDelivery

    async def search(
        self,
        subscription_id: uuid.UUID,
        *,
        statuses: Sequence[str] | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[WebhookDelivery], str | None]:
        stmt = select(WebhookDelivery).where(WebhookDelivery.subscription_id == subscription_id)
        if statuses:
            stmt = stmt.outerjoin(
                OutboxItem, OutboxItem.id == WebhookDelivery.outbox_item_id
            ).where(OutboxItem.status.in_(list(statuses)))
        return await self.page(
            stmt,
            sort=[WebhookDelivery.created_at, WebhookDelivery.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def outbox_items(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, OutboxItem]:
        if not ids:
            return {}
        stmt = select(OutboxItem).where(OutboxItem.id.in_(list(ids)))
        return {o.id: o for o in (await self.db.execute(stmt)).scalars()}

    async def attempts(self, delivery_id: uuid.UUID) -> builtins.list[WebhookDeliveryAttempt]:
        stmt = (
            select(WebhookDeliveryAttempt)
            .where(WebhookDeliveryAttempt.delivery_id == delivery_id)
            .order_by(WebhookDeliveryAttempt.attempt_no, WebhookDeliveryAttempt.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def add_attempt(self, attempt: WebhookDeliveryAttempt) -> None:
        self.db.add(attempt)
        await self.db.flush()

    async def get_locked(self, delivery_id: uuid.UUID) -> WebhookDelivery | None:
        stmt = select(WebhookDelivery).where(WebhookDelivery.id == delivery_id).with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def cancel_pending(self, subscription_id: uuid.UUID, *, reason: str) -> int:
        """Cancel the subscription's queued deliveries (archived or disabled subscription)."""
        pending = (
            select(WebhookDelivery.outbox_item_id)
            .where(
                WebhookDelivery.subscription_id == subscription_id,
                WebhookDelivery.outbox_item_id.is_not(None),
            )
            .scalar_subquery()
        )
        result = await self.db.execute(
            update(OutboxItem)
            .where(OutboxItem.id.in_(pending), OutboxItem.status == "pending")
            .values(status="cancelled", last_error=reason)
            .execution_options(synchronize_session=False)
        )
        return int(getattr(result, "rowcount", 0) or 0)

    async def purge(self, *, before: datetime, limit: int) -> int:
        result = await self.db.execute(
            text("SELECT purge_webhook_deliveries(:before, :n)"), {"before": before, "n": limit}
        )
        return int(result.scalar_one())
