"""The caller's workspace: profile, settings and members."""

from __future__ import annotations

import uuid

from app.core.constants import AuditAction, MembershipStatus, Role
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, PermissionDeniedError
from app.core.tenancy import TenantContext
from app.models.membership import Membership
from app.models.tenant import Tenant
from app.models.user import User
from app.repositories.activity import AuditRepository
from app.repositories.identity import TenantRepository, UserRepository
from app.repositories.membership import MembershipRepository
from app.schemas.auth import CurrentUser, MemberRead, MemberUpdate, MeRead, TenantRead, TenantUpdate


class TenantService:
    def __init__(
        self,
        ctx: TenantContext,
        tenants: TenantRepository,
        users: UserRepository,
        memberships: MembershipRepository,
        audit: AuditRepository,
    ) -> None:
        self._ctx = ctx
        self._tenants = tenants
        self._users = users
        self._memberships = memberships
        self._audit = audit

    async def me(self, current: CurrentUser) -> MeRead:
        user = await self._users.get(current.user_id)
        if user is None:
            raise NotFoundError("User not found.")
        return MeRead(
            user_id=user.id,
            email=user.email,
            full_name=user.full_name,
            role=current.role,
            permissions=sorted(current.permissions),
            tenant=TenantRead.model_validate(await self._tenant()),
        )

    async def get(self) -> TenantRead:
        return TenantRead.model_validate(await self._tenant())

    async def update(self, data: TenantUpdate) -> TenantRead:
        tenant = await self._tenant()
        before = TenantRead.model_validate(tenant).model_dump(mode="json")
        changes = data.model_dump(mode="json", exclude_unset=True, exclude_none=True)
        for field, value in changes.items():
            setattr(tenant, field, value)
        await self._tenants.flush()
        await self._tenants.refresh(tenant)
        read = TenantRead.model_validate(tenant)
        diff = changes_between(before, read.model_dump(mode="json"), fields=changes)
        if diff:
            await self._audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type="tenant",
                subject_id=tenant.id,
                summary="Company settings updated",
                changes=diff,
            )
        return read

    async def members(self) -> list[MemberRead]:
        return [_member(m, u) for m, u in await self._memberships.list_with_users()]

    async def update_member(
        self, current: CurrentUser, membership_id: uuid.UUID, data: MemberUpdate
    ) -> MemberRead:
        membership = await self._memberships.get(membership_id)
        if membership is None:
            raise NotFoundError("Member not found.")
        changes = data.model_dump(exclude_unset=True)
        new_role = changes.get("role")
        if new_role == Role.OWNER and current.role != Role.OWNER:
            raise PermissionDeniedError("Only an owner can make someone an owner.")
        if membership.role == Role.OWNER and current.role != Role.OWNER:
            raise PermissionDeniedError("Only an owner can change another owner.")
        losing_owner = membership.role == Role.OWNER and (
            (new_role is not None and new_role != Role.OWNER)
            or changes.get("status") not in (None, MembershipStatus.ACTIVE)
        )
        if losing_owner and await self._memberships.count_owners() <= 1:
            raise ConflictError("A workspace needs at least one owner.")
        before = {k: _plain(getattr(membership, k)) for k in changes}
        for field, value in changes.items():
            setattr(
                membership,
                field,
                value.value if isinstance(value, Role | MembershipStatus) else value,
            )
        membership.updated_by = self._ctx.actor_id
        await self._memberships.flush()
        after = {k: _plain(getattr(membership, k)) for k in changes}
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type="membership",
            subject_id=membership.id,
            summary="Member access changed",
            changes=changes_between(before, after),
        )
        user = await self._users.get(membership.user_id)
        assert user is not None
        return _member(membership, user)

    async def _tenant(self) -> Tenant:
        tenant = await self._tenants.get(self._ctx.tenant_id)
        if tenant is None:
            raise NotFoundError("Workspace not found.")
        return tenant


def _plain(value: object) -> object:
    """JSON-safe value for audit changes (enums to their value, Decimal to str)."""
    if isinstance(value, Role | MembershipStatus):
        return value.value
    if value is None or isinstance(value, str | int | bool):
        return value
    return str(value)


def _member(m: Membership, u: User) -> MemberRead:
    return MemberRead(
        membership_id=m.id,
        user_id=u.id,
        email=u.email,
        full_name=u.full_name,
        role=Role(m.role),
        status=MembershipStatus(m.status),
        approval_limit_amount=m.approval_limit_amount,
        approval_limit_currency=m.approval_limit_currency,
    )
