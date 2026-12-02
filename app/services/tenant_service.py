"""The caller's workspace: profile, settings and members."""

from __future__ import annotations

import uuid
from typing import Any

from app.core import copy
from app.core.constants import AuditAction, MembershipStatus, Role
from app.core.diff import changes_between
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.ids import new_id
from app.core.tenancy import TenantContext
from app.models.membership import Membership
from app.models.tenant import Tenant
from app.models.user import User
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.entity import LegalEntityRepository
from app.repositories.identity import TenantRepository, UserRepository
from app.repositories.membership import MembershipRepository
from app.schemas.auth import (
    CurrentUser,
    MemberRead,
    MemberUpdate,
    MeRead,
    SecurityPolicyRead,
    SecurityPolicyUpdate,
    TenantRead,
    TenantUpdate,
)
from app.services.entity_service import mirror_tenant_to_entity
from app.services.screening_service import ScreeningService


class TenantService:
    def __init__(
        self,
        ctx: TenantContext,
        tenants: TenantRepository,
        users: UserRepository,
        memberships: MembershipRepository,
        audit: AuditRepository,
        events: EventRepository | None = None,
        *,
        screening: ScreeningService | None = None,
        entities: LegalEntityRepository | None = None,
    ) -> None:
        self._ctx = ctx
        self._entities = entities
        self._tenants = tenants
        self._users = users
        self._memberships = memberships
        self._audit = audit
        self._events = events
        self._screening = screening

    async def me(self, current: CurrentUser) -> MeRead:
        user = await self._users.get(current.user_id)
        if user is None:
            raise NotFoundError("User not found.")
        membership = await self._memberships.get(current.membership_id)
        return MeRead(
            user_id=user.id,
            email=user.email,
            full_name=user.full_name,
            role=current.role,
            permissions=sorted(current.permissions),
            tenant=await self._read(await self._tenant()),
            phone=user.phone,
            timezone=user.timezone,
            language=user.locale,
            has_signature=membership is not None and membership.signature_key is not None,
        )

    async def get(self) -> TenantRead:
        return await self._read(await self._tenant())

    async def update(self, data: TenantUpdate) -> TenantRead:
        tenant = await self._tenant()
        before = (await self._read(tenant)).model_dump(mode="json")
        changes = data.model_dump(mode="json", exclude_unset=True, exclude_none=True)
        if self._screening is not None and {"country", "registered_address"} & changes.keys():
            # ADR 0120: a refused jurisdiction is 403 (and flags the workspace); a review match
            # flags it and the change goes through.
            await self._screening.check_profile_change(
                tenant.id,
                country=changes.get("country", tenant.country),
                address=changes.get("registered_address", tenant.registered_address),
                actor_id=self._ctx.actor_id,
            )
        if "signatories" in changes:
            changes["signatories"] = await self._signatories(changes["signatories"])
        for field, value in changes.items():
            setattr(tenant, field, value)
        await self._tenants.flush()
        await self._tenants.refresh(tenant)
        if self._entities is not None:
            # The default legal entity mirrors the company profile (ADR 0130 §1).
            entity = await self._entities.default()
            if mirror_tenant_to_entity(tenant, entity):
                entity.version += 1
                await self._entities.flush()
        read = await self._read(tenant)
        diff = changes_between(before, read.model_dump(mode="json"), fields=changes)
        if diff:
            await self._audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type="tenant",
                subject_id=tenant.id,
                summary=copy.COMPANY["updated"],
                changes=diff,
            )
            if self._events is not None:
                await self._events.append(
                    self._ctx,
                    type="workspace.updated",
                    subject_type="tenant",
                    subject_id=tenant.id,
                    payload={"fields": sorted(diff)},
                )
        return read

    # ------------------------------------------------------------ sign-in security (ADR 0119 §3)

    async def security(self, current: CurrentUser) -> SecurityPolicyRead:
        tenant = await self._tenant()
        return _security(tenant, current)

    async def update_security(
        self, current: CurrentUser, data: SecurityPolicyUpdate
    ) -> SecurityPolicyRead:
        """Turn the two-factor requirement on or off. Turning it on needs a second factor in the
        caller's own session, so an owner can't lock the workspace out by mistake."""
        tenant = await self._tenants.get_for_update(self._ctx.tenant_id)
        if tenant is None:
            raise NotFoundError("Workspace not found.")
        if data.require_two_factor and not current.two_factor:
            raise ConflictError(
                copy.SETUP["two_factor_enable_first"],
                details={"code": "two_factor_enable_first"},
            )
        before = tenant.require_two_factor
        if before != data.require_two_factor:
            tenant.require_two_factor = data.require_two_factor
            await self._tenants.flush()
            await self._audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type="tenant",
                subject_id=tenant.id,
                summary=copy.SETUP["security_updated"],
                changes={"require_two_factor": {"from": before, "to": data.require_two_factor}},
            )
            if self._events is not None:
                await self._events.append(
                    self._ctx,
                    type="workspace.security_updated",
                    subject_type="tenant",
                    subject_id=tenant.id,
                    payload={"require_two_factor": data.require_two_factor},
                )
        return _security(tenant, current)

    async def _signatories(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Give new signatories an id and check that linked members belong here."""
        linked = [uuid.UUID(str(r["membership_id"])) for r in rows if r.get("membership_id")]
        found = await self._memberships.by_ids(linked)
        out: list[dict[str, Any]] = []
        for row in rows:
            member = row.get("membership_id")
            if member and uuid.UUID(str(member)) not in found:
                raise UnprocessableError(
                    copy.COMPANY["signatory_member_unknown"].format(name=row["name"]),
                    details={"code": "signatory_member_unknown"},
                )
            out.append(
                {
                    "id": row.get("id") or str(new_id()),
                    "name": row["name"],
                    "designation": row["designation"],
                    "membership_id": row.get("membership_id"),
                    "is_default": bool(row.get("is_default", False)),
                }
            )
        return out

    async def _read(self, tenant: Tenant) -> TenantRead:
        read = TenantRead.model_validate(tenant)
        linked = [s.membership_id for s in read.signatories if s.membership_id is not None]
        if linked:
            members = await self._memberships.by_ids(linked)
            for s in read.signatories:
                m = members.get(s.membership_id) if s.membership_id else None
                s.has_signature = m is not None and m.signature_key is not None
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


def _security(tenant: Tenant, current: CurrentUser) -> SecurityPolicyRead:
    return SecurityPolicyRead(
        require_two_factor=tenant.require_two_factor,
        session_two_factor=current.two_factor,
        sso=copy.SETUP["sso_note"],
    )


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
