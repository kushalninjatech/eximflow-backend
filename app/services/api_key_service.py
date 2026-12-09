"""Workspace API keys (SET-18, ADR 0146): create (the token is shown once), list, change, rotate
with an overlap, revoke, and read the audit of a key's use.

A key acts for one member and never does more than they may: its permissions are the member's
narrowed to its scopes, at every request. So a key can only be made for a member whose access is
within the creator's (nobody mints a key to act as someone more powerful), and it stops working
when the member is removed.
"""

from __future__ import annotations

import builtins
import uuid
from datetime import datetime, timedelta
from typing import Any

from app.core import api_keys, clock, copy
from app.core.constants import AuditAction, MembershipStatus
from app.core.diff import changes_between
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.http import ensure_version
from app.core.platform_constants import (
    MAX_API_KEYS,
    ApiKeyState,
    ApiKeyStatus,
    ApiScope,
)
from app.core.public_api import operations_for
from app.core.tenancy import TenantContext
from app.models.platform_access import ApiKey
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.platform_access import (
    ApiKeyRepository,
    ApiKeyRequestRepository,
    CustomRoleRepository,
    KeyHolder,
)
from app.schemas.auth import CurrentUser
from app.schemas.pagination import Page
from app.schemas.platform_access import (
    ApiKeyCreate,
    ApiKeyMember,
    ApiKeyRead,
    ApiKeyRequestRead,
    ApiKeyRotate,
    ApiKeySecret,
    ApiKeyUpdate,
    ApiScopeRead,
)
from app.services.auth_service import member_entities, membership_access

SUBJECT = "api_key"

SCOPE_LABELS: dict[ApiScope, str] = {
    ApiScope.SHIPMENTS_READ: "Read shipments, their lines, containers, bookings and milestones",
    ApiScope.SHIPMENTS_WRITE: "Create and change shipments",
    ApiScope.ORDERS_READ: "Read enquiries, quotations, sales orders and purchase orders",
    ApiScope.ORDERS_WRITE: "Create and change enquiries",
    ApiScope.PARTIES_READ: "Read parties, contacts and addresses",
    ApiScope.PARTIES_WRITE: "Create and change parties, contacts and addresses",
    ApiScope.PRODUCTS_READ: "Read products",
    ApiScope.PRODUCTS_WRITE: "Create and change products",
    ApiScope.DOCUMENTS_READ: "Read and download documents",
    ApiScope.INVOICES_READ: "Read invoices",
    ApiScope.PAYMENTS_READ: "Read payments received",
    ApiScope.REFERENCE_READ: "Read reference data (countries, currencies, ports, units)",
}


def key_state(key: ApiKey, now: datetime) -> ApiKeyState:
    if key.status == ApiKeyStatus.REVOKED.value:
        return ApiKeyState.REVOKED
    if key.expires_at is not None and key.expires_at <= now:
        return ApiKeyState.EXPIRED
    if key.rotated_at is not None:
        return ApiKeyState.ROTATING
    return ApiKeyState.ACTIVE


def scopes_catalogue() -> list[ApiScopeRead]:
    return [
        ApiScopeRead(key=s, label=SCOPE_LABELS[s], operations=operations_for(s)) for s in ApiScope
    ]


class ApiKeyService:
    def __init__(
        self,
        ctx: TenantContext,
        keys: ApiKeyRepository,
        requests: ApiKeyRequestRepository,
        roles: CustomRoleRepository,
        audit: AuditRepository,
        events: EventRepository,
        *,
        default_rate_per_minute: int,
    ) -> None:
        self._ctx = ctx
        self._keys = keys
        self._requests = requests
        self._roles = roles
        self._audit = audit
        self._events = events
        self._default_rate = default_rate_per_minute

    # ------------------------------------------------------------ reads

    async def list(
        self,
        *,
        include_revoked: bool = False,
        member_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[ApiKeyRead]:
        rows, next_cursor = await self._keys.search(
            include_revoked=include_revoked, member_id=member_id, cursor=cursor, limit=limit
        )
        holders = await self._keys.holders(list({r.member_id for r in rows}))
        now = clock.now()
        return Page(
            items=[self._read(r, holders.get(r.member_id), now) for r in rows],
            next_cursor=next_cursor,
        )

    async def get(self, key_row_id: uuid.UUID) -> ApiKeyRead:
        key = await self._require(key_row_id)
        return self._read(key, await self._keys.holder(key.member_id), clock.now())

    async def requests(
        self, key_row_id: uuid.UUID, *, cursor: str | None = None, limit: int | None = None
    ) -> Page[ApiKeyRequestRead]:
        await self._require(key_row_id)
        rows, next_cursor = await self._requests.requests(key_row_id, cursor=cursor, limit=limit)
        return Page(
            items=[ApiKeyRequestRead.model_validate(r, from_attributes=True) for r in rows],
            next_cursor=next_cursor,
        )

    # ------------------------------------------------------------ writes

    async def create(self, current: CurrentUser, data: ApiKeyCreate) -> ApiKeySecret:
        if await self._keys.count_active() >= MAX_API_KEYS:
            raise ConflictError(
                copy.PLATFORM_ACCESS["key_limit"].format(limit=MAX_API_KEYS),
                details={"code": "api_key_limit"},
            )
        now = clock.now()
        if data.expires_at is not None and data.expires_at <= now:
            raise UnprocessableError(
                copy.PLATFORM_ACCESS["key_expiry_past"],
                details={"code": "expiry_past", "field": "expires_at"},
            )
        holder = await self._holder(current, data.member_id or current.membership_id)
        new = api_keys.generate()
        key = await self._keys.add(
            ApiKey(
                tenant_id=self._ctx.tenant_id,
                name=data.name,
                key_id=new.key_id,
                secret_hash=new.secret_hash,
                member_id=holder.membership.id,
                scopes=sorted(s.value for s in set(data.scopes)),
                status=ApiKeyStatus.ACTIVE.value,
                expires_at=data.expires_at,
                ip_allowlist=_networks(data.ip_allowlist),
                rate_limit_per_minute=data.rate_limit_per_minute,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._log(
            key,
            AuditAction.CREATE,
            copy.PLATFORM_ACCESS["key_created"].format(name=key.name, hint=new.hint),
            "api_key.created",
        )
        read = self._read(key, holder, now)
        return ApiKeySecret(**read.model_dump(), token=new.token)

    async def update(
        self,
        current: CurrentUser,
        key_row_id: uuid.UUID,
        data: ApiKeyUpdate,
        *,
        expected_version: int,
    ) -> ApiKeyRead:
        key = await self._require(key_row_id, lock=True)
        ensure_version(expected_version, key.version)
        if key.status == ApiKeyStatus.REVOKED.value:
            raise ConflictError(
                copy.PLATFORM_ACCESS["key_revoked_already"], details={"code": "api_key_revoked"}
            )
        holder = await self._holder(current, key.member_id)
        before = _snapshot(key)
        if data.name is not None:
            key.name = data.name
        if data.scopes is not None:
            key.scopes = sorted(s.value for s in set(data.scopes))
        if data.ip_allowlist is not None:
            key.ip_allowlist = _networks(data.ip_allowlist)
        if "rate_limit_per_minute" in data.model_fields_set:
            key.rate_limit_per_minute = data.rate_limit_per_minute
        diff = changes_between(before, _snapshot(key))
        if diff:
            key.version += 1
            key.updated_by = self._ctx.actor_id
            await self._keys.flush()
            await self._log(
                key,
                AuditAction.UPDATE,
                copy.PLATFORM_ACCESS["key_updated"].format(name=key.name),
                "api_key.updated",
                changes=diff,
            )
        await self._keys.refresh(key)
        return self._read(key, holder, clock.now())

    async def rotate(
        self, current: CurrentUser, key_row_id: uuid.UUID, data: ApiKeyRotate
    ) -> ApiKeySecret:
        """A new key with the same name, member, scopes and limits; the old one keeps working
        for `overlap_hours` (never past its own expiry), so integrations switch without
        downtime."""
        old = await self._require(key_row_id, lock=True)
        now = clock.now()
        if key_state(old, now) in (ApiKeyState.REVOKED, ApiKeyState.EXPIRED):
            raise ConflictError(
                copy.PLATFORM_ACCESS["key_revoked_already"], details={"code": "api_key_revoked"}
            )
        holder = await self._holder(current, old.member_id)
        until = now + timedelta(hours=data.overlap_hours)
        if old.expires_at is not None:
            until = min(until, old.expires_at)
        old.expires_at = until
        old.rotated_at = now
        old.version += 1
        old.updated_by = self._ctx.actor_id
        new = api_keys.generate()
        key = await self._keys.add(
            ApiKey(
                tenant_id=self._ctx.tenant_id,
                name=old.name,
                key_id=new.key_id,
                secret_hash=new.secret_hash,
                member_id=old.member_id,
                scopes=list(old.scopes),
                status=ApiKeyStatus.ACTIVE.value,
                expires_at=None,
                rotated_from_id=old.id,
                ip_allowlist=list(old.ip_allowlist),
                rate_limit_per_minute=old.rate_limit_per_minute,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._log(
            old,
            AuditAction.UPDATE,
            copy.PLATFORM_ACCESS["key_rotated"].format(name=old.name, until=until.isoformat()),
            "api_key.rotated",
            payload={"replaced_by": str(key.id), "old_key_until": until.isoformat()},
        )
        await self._log(
            key,
            AuditAction.CREATE,
            copy.PLATFORM_ACCESS["key_created"].format(name=key.name, hint=new.hint),
            "api_key.created",
            payload={"rotated_from": str(old.id)},
        )
        read = self._read(key, holder, now)
        return ApiKeySecret(**read.model_dump(), token=new.token)

    async def revoke(self, key_row_id: uuid.UUID) -> ApiKeyRead:
        """Immediate and final. Revoking a revoked key changes nothing."""
        key = await self._require(key_row_id, lock=True)
        now = clock.now()
        if key.status != ApiKeyStatus.REVOKED.value:
            key.status = ApiKeyStatus.REVOKED.value
            key.revoked_at = now
            key.revoked_by = self._ctx.actor_id
            key.version += 1
            key.updated_by = self._ctx.actor_id
            await self._keys.flush()
            await self._log(
                key,
                AuditAction.UPDATE,
                copy.PLATFORM_ACCESS["key_revoked"].format(name=key.name),
                "api_key.revoked",
            )
        return self._read(key, await self._keys.holder(key.member_id), now)

    # ------------------------------------------------------------ helpers

    async def _require(self, key_row_id: uuid.UUID, *, lock: bool = False) -> ApiKey:
        key = await (self._keys.get_locked(key_row_id) if lock else self._keys.get(key_row_id))
        if key is None:
            raise NotFoundError(copy.PLATFORM_ACCESS["key_not_found"])
        return key

    async def _holder(self, current: CurrentUser, member_id: uuid.UUID) -> KeyHolder:
        """The member a key acts for: active, and not more powerful than the person managing
        the key (no acting as someone who can do or see more than you)."""
        holder = await self._keys.holder(member_id)
        if (
            holder is None
            or holder.membership.status != MembershipStatus.ACTIVE.value
            or not holder.user.is_active
        ):
            raise UnprocessableError(
                copy.PLATFORM_ACCESS["key_member_inactive"],
                details={"code": "member_inactive", "field": "member_id"},
            )
        if holder.membership.id != current.membership_id:
            policy, _ = await membership_access(self._roles, holder.membership)
            if not policy.is_within(current.policy):
                raise PermissionDeniedError(
                    copy.PLATFORM_ACCESS["role_wider_than_you"],
                    details={"code": "role_wider_than_you"},
                )
            if current.entity_ids is not None:
                theirs, _ = await member_entities(self._keys.db, holder.membership)
                if theirs is None or not theirs <= current.entity_ids:
                    raise PermissionDeniedError(
                        copy.PLATFORM_ACCESS["entity_wider_than_you"],
                        details={"code": "entity_wider_than_you"},
                    )
        return holder

    def _read(self, key: ApiKey, holder: KeyHolder | None, now: datetime) -> ApiKeyRead:
        known = {s.value: s for s in ApiScope}
        return ApiKeyRead(
            id=key.id,
            name=key.name,
            hint=api_keys.hint(key.key_id),
            key_id=key.key_id,
            state=key_state(key, now),
            scopes=[known[s] for s in key.scopes if s in known],
            member=(
                ApiKeyMember(
                    id=holder.membership.id, name=holder.user.full_name, email=holder.user.email
                )
                if holder is not None
                else None
            ),
            expires_at=key.expires_at,
            rotated_from_id=key.rotated_from_id,
            rotated_at=key.rotated_at,
            revoked_at=key.revoked_at,
            last_used_at=key.last_used_at,
            last_used_ip=key.last_used_ip,
            ip_allowlist=list(key.ip_allowlist),
            rate_limit_per_minute=key.rate_limit_per_minute or self._default_rate,
            version=key.version,
            created_at=key.created_at,
            created_by=key.created_by,
        )

    async def _log(
        self,
        key: ApiKey,
        action: AuditAction,
        summary: str,
        event: str,
        *,
        changes: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        # Never the token or its hash: the public id identifies the key.
        await self._audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=key.id,
            summary=summary[:500],
            changes=changes,
        )
        await self._events.append(
            self._ctx,
            type=event,
            subject_type=SUBJECT,
            subject_id=key.id,
            payload={"key_id": key.key_id, "name": key.name, **(payload or {})},
        )


def _networks(values: builtins.list[str]) -> builtins.list[str]:
    try:
        return api_keys.normalise_networks(values)
    except ValueError:
        bad = next(v for v in values if not _valid_network(v))
        raise UnprocessableError(
            copy.PLATFORM_ACCESS["key_ip_invalid"].format(value=bad[:64]),
            details={"code": "invalid_ip", "field": "ip_allowlist"},
        ) from None


def _valid_network(value: str) -> bool:
    try:
        api_keys.normalise_networks([value])
    except ValueError:
        return False
    return True


def _snapshot(key: ApiKey) -> dict[str, Any]:
    return {
        "name": key.name,
        "scopes": sorted(key.scopes),
        "ip_allowlist": list(key.ip_allowlist),
        "rate_limit_per_minute": key.rate_limit_per_minute,
    }
