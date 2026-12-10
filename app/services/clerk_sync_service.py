"""Keep tenants, users and memberships in step with Clerk's webhooks (ADR 0009, 0037).

Handled events (payload shapes per Clerk's `OrganizationJSON`, `UserJSON` and
`OrganizationMembershipJSON`):

- `organization.created` / `organization.updated` -> upsert the tenant by `external_org_id`.
- `user.created` / `user.updated` -> upsert the user and its auth identity (`provider`, `sub`).
- `organizationMembership.created` -> ensure the user, the tenant and an active membership;
  `.updated` -> ensure they exist (never re-enables a member removed here, ADR 0077);
  `.deleted` -> disable the membership.

Roles live in our database, never in Clerk (ADR 0009): a new membership takes the role of the
member's open invitation (ADR 0077), else `viewer`, except the organization's creator, who becomes
`owner`. A member whose latest invitation was revoked joins without access. Clerk role changes
never change our roles. Every handler is an upsert, so duplicates and out-of-order deliveries
converge.

A workspace created from the app (`POST /workspaces`, ADR 0457) exists before its organization:
the organization carries `public_metadata.eximflow_tenant_id`, and `organization.created` (or a
membership event) for it *adopts* that claimed tenant (`activate_workspace`) instead of creating a
second one. Clerk's `public_metadata` is writable only from its Backend API, so it is trusted.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from typing import Any

from app.core import clock, copy
from app.core.config import Settings
from app.core.constants import (
    ActorType,
    AuditAction,
    MembershipStatus,
    Role,
    TenantStatus,
    TradeRole,
)
from app.core.exceptions import JurisdictionRestrictedError
from app.core.logging import get_logger
from app.core.setup_constants import ScreeningSource
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, system_session, tenant_session
from app.models.membership import Membership
from app.models.tenant import Tenant
from app.packs.registry import get_pack
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.identity import AuthIdentityRepository, TenantRepository, UserRepository
from app.repositories.invitation import InvitationRepository
from app.repositories.membership import MembershipRepository
from app.repositories.numbering import NumberingRepository
from app.repositories.usage_limits import UsageLimitRepository
from app.services.access_service import accept_invitation, mark_accepted
from app.services.numbering_service import NumberingService
from app.services.screening_service import ScreeningService
from app.services.usage_limit_gate import check_seat_for_join

log = get_logger("clerk_sync")

# ISO "unknown" codes until onboarding sets the company details (ADR 0037).
UNKNOWN_COUNTRY = "ZZ"
UNKNOWN_CURRENCY = "XXX"
_SLUG_SAFE = re.compile(r"[^a-z0-9]+")


def _s(value: object, limit: int = 200) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text[:limit] if text else None


def slugify(name: str, fallback: str) -> str:
    slug = _SLUG_SAFE.sub("-", name.lower()).strip("-")[:60].strip("-")
    if len(slug) < 3:
        slug = _SLUG_SAFE.sub("-", fallback.lower()).strip("-")[:60].strip("-") or "workspace"
    return slug


def primary_email(user: Mapping[str, Any]) -> str | None:
    emails = user.get("email_addresses")
    primary = user.get("primary_email_address_id")
    if isinstance(emails, list):
        found = [e for e in emails if isinstance(e, dict) and e.get("email_address")]
        chosen = next((e for e in found if e.get("id") == primary), found[0] if found else None)
        if chosen is not None:
            return str(chosen["email_address"]).strip().lower()
    return None


def full_name(first: object, last: object, fallback: str) -> str:
    name = " ".join(p for p in (_s(first), _s(last)) if p)
    return (name or fallback)[:200]


class ClerkSyncService:
    def __init__(self, sessions: SessionMaker, settings: Settings) -> None:
        self._sessions = sessions
        # Must equal the `Principal.provider` our token verifier reports for Clerk tokens.
        self._provider = settings.auth_provider
        self._cell = settings.cell_id
        # --- #168 platform operators: the staff organisation is never a workspace (ADR 0269).
        self._staff_org = (settings.ops_staff_org_id or "").strip() or None
        # --- end #168

    async def handle(self, event_type: str, data: Mapping[str, Any]) -> bool:
        # --- #168 platform operators: organisation and membership events of the EximFlow staff
        # organisation create no tenant or membership (its tokens stay off `/api/v1`); user
        # events still sync, so operators have a user and an identity (ADR 0269).
        if self._staff_org is not None and event_type.startswith(
            ("organization.", "organizationMembership.")
        ):
            org = (
                data.get("organization")
                if event_type.startswith("organizationMembership.")
                else data
            )
            if isinstance(org, Mapping) and _s(org.get("id"), 255) == self._staff_org:
                log.info("clerk_sync_staff_org_ignored", event_type=event_type)
                return False
        # --- end #168
        match event_type:
            case "organization.created" | "organization.updated":
                return await self._organization(data) is not None
            case "user.created" | "user.updated":
                return await self._user(data) is not None
            case "organizationMembership.created":
                return await self._membership(data, active=True)
            case "organizationMembership.updated":
                return await self._membership(data, active=True, reactivate=False)
            case "organizationMembership.deleted":
                return await self._membership(data, active=False)
        return False

    # ---------------------------------------------------------------- organizations

    async def _organization(self, org: Mapping[str, Any]) -> uuid.UUID | None:
        org_id = _s(org.get("id"), 255)
        name = _s(org.get("name")) or "New workspace"
        if org_id is None:
            return None
        meta = org.get("public_metadata")
        meta = meta if isinstance(meta, dict) else {}
        country = _s(meta.get("country"), 2)
        currency = _s(meta.get("base_currency"), 3)
        async with system_session(self._sessions) as s:
            tenants = TenantRepository(s)
            tenant = await tenants.get_by_external_org_id(org_id)
            if tenant is not None:
                tenant.name = name
                await tenants.flush()
                return tenant.id
        claimed = _claimed_tenant_id(meta)
        if claimed is not None:
            # Created from the app (ADR 0457): adopt the claimed workspace, never a second one.
            return await self._adopt(claimed, org_id)
        country = country.upper() if country and len(country) == 2 else UNKNOWN_COUNTRY
        # Screened before it exists (ADR 0120): a refused organization never becomes a tenant;
        # its tokens get 403 `workspace_refused`. Acknowledged, so the provider doesn't retry.
        screening = ScreeningService(self._sessions)
        try:
            review = await screening.check_new_workspace(
                country=country,
                source=ScreeningSource.AUTH_WEBHOOK,
                name=name,
                external_org_id=org_id,
            )
        except JurisdictionRestrictedError:
            return None
        async with system_session(self._sessions) as s:
            tenants = TenantRepository(s)
            tenant = await tenants.get_by_external_org_id(org_id)
            if tenant is not None:  # created meanwhile by a concurrent delivery
                return tenant.id
            slug = slugify(_s(org.get("slug")) or name, org_id)
            if await tenants.get_by_slug(slug) is not None:
                slug = f"{slug[:50]}-{uuid.uuid4().hex[:8]}"
            iso2 = country.upper() if country and len(country) == 2 else UNKNOWN_COUNTRY
            tenant = await tenants.add(
                Tenant(
                    name=name,
                    slug=slug,
                    external_org_id=org_id,
                    home_cell=self._cell,
                    country=iso2,
                    base_currency=(
                        currency.upper() if currency and len(currency) == 3 else UNKNOWN_CURRENCY
                    ),
                    timezone="UTC",
                    # The country's usual fiscal year (April in India): fiscal-year number series
                    # (PI/26-27/001) are right from the first document; the owner may change it.
                    fiscal_year_start_month=get_pack(iso2).fiscal_year_start_month,
                    trade_roles=[TradeRole.EXPORTER.value],
                )
            )
            tenant_id, fy_start = tenant.id, tenant.fiscal_year_start_month
        ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
        async with tenant_session(ctx, self._sessions) as s:
            await AuditRepository(s).record(
                ctx,
                action=AuditAction.CREATE,
                subject_type="tenant",
                subject_id=tenant_id,
                summary=f"Workspace {name} created",
            )
            await NumberingService(
                ctx, NumberingRepository(s), AuditRepository(s), fiscal_year_start_month=fy_start
            ).ensure_defaults()
        if review is not None:
            await screening.flag_new_workspace(
                tenant_id, review, source=ScreeningSource.AUTH_WEBHOOK
            )
        log.info("clerk_org_provisioned", tenant_id=str(tenant_id))
        return tenant_id

    async def _adopt(self, tenant_id: uuid.UUID, org_id: str) -> uuid.UUID | None:
        """The claimed workspace this organization was created for, activated; None (nothing
        provisioned, acknowledged) when that workspace belongs to another organization."""
        await activate_workspace(self._sessions, tenant_id, org_id)
        async with system_session(self._sessions) as s:
            tenant = await TenantRepository(s).get(tenant_id)
            if tenant is not None and tenant.external_org_id == org_id:
                return tenant.id
        log.warning("workspace_orphan_org", tenant_id=str(tenant_id), org=org_id)
        return None

    # ---------------------------------------------------------------- users

    async def _user(self, user: Mapping[str, Any]) -> uuid.UUID | None:
        subject = _s(user.get("id"), 255)
        email = primary_email(user)
        if subject is None or email is None:
            return None
        name = full_name(user.get("first_name"), user.get("last_name"), email.split("@")[0])
        return await ensure_user(
            self._sessions,
            provider=self._provider,
            subject=subject,
            email=email,
            name=name,
            update=True,
        )

    # ---------------------------------------------------------------- memberships

    async def _membership(
        self, data: Mapping[str, Any], *, active: bool, reactivate: bool = True
    ) -> bool:
        org = data.get("organization")
        member = data.get("public_user_data")
        if not isinstance(org, dict) or not isinstance(member, dict):
            return False
        subject = _s(member.get("user_id"), 255)
        email = _s(member.get("identifier"), 320)
        if subject is None:
            return False
        tenant_id = await self._organization(org)
        if tenant_id is None:
            return False
        async with system_session(self._sessions) as s:
            identity = await AuthIdentityRepository(s).find(self._provider, subject)
            user_id = identity.user_id if identity is not None else None
        if user_id is None:
            if not active:
                return True  # never seen; nothing to remove
            if email is None or "@" not in email:
                return False
            name = full_name(member.get("first_name"), member.get("last_name"), email.split("@")[0])
            user_id = await ensure_user(
                self._sessions,
                provider=self._provider,
                subject=subject,
                email=email.lower(),
                name=name,
                update=False,
            )
        return await ensure_membership(
            self._sessions,
            tenant_id,
            user_id,
            email=email,
            is_creator=_s(org.get("created_by"), 255) == subject,
            active=active,
            reactivate=reactivate,
        )


# ---------------------------------------------------------------- shared provisioning
#
# Used by the webhooks above and by just-in-time provisioning on a first request (ADR 0262), so
# both write the same rows the same way and converge whichever arrives first.


async def ensure_user(
    sessions: SessionMaker, *, provider: str, subject: str, email: str, name: str, update: bool
) -> uuid.UUID:
    """The user behind the auth identity (`provider`, `subject`), created or linked by email when
    missing; `update` refreshes the name and email of an existing user (the `user.*` events)."""
    async with system_session(sessions) as s:
        users, identities = UserRepository(s), AuthIdentityRepository(s)
        identity = await identities.find(provider, subject)
        user = await users.get(identity.user_id) if identity is not None else None
        if user is None:
            user = await users.get_by_email(email)
        if user is None:
            user = await users.create(email=email, full_name=name)
        elif update:
            user.full_name = name
            if await users.get_by_email(email) is None:
                user.email = email
            await users.flush()
        if identity is None:
            await identities.link(provider=provider, subject=subject, user_id=user.id)
        return user.id


async def ensure_membership(
    sessions: SessionMaker,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    email: str | None,
    is_creator: bool,
    active: bool = True,
    reactivate: bool = True,
) -> bool:
    """Ensure the user's membership of the tenant (ADR 0077): a new one takes the role of the
    user's open invitation, else `viewer` (no access when their latest invitation was revoked),
    except the organization's creator in a workspace without an owner, who becomes `owner`. An
    existing one is enabled (`active`, unless `reactivate` is False) or disabled. Audited."""
    ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, sessions) as s:
        memberships = MembershipRepository(s)
        membership = await memberships.get_by_user(user_id)
        if membership is None:
            if not active:
                return True
            invitations = InvitationRepository(s)
            now = clock.now()
            role, status, invitation = await accept_invitation(
                ctx, invitations, email=email or "", now=now
            )
            first_owner = is_creator and await memberships.count_owners() == 0
            if first_owner:
                role, status, invitation = Role.OWNER, MembershipStatus.ACTIVE, None
            # Seat limit (#809); the first owner of an empty new organisation is never checked.
            if status is MembershipStatus.ACTIVE and not first_owner:
                await check_seat_for_join(
                    ctx,
                    memberships=memberships,
                    invitations=invitations,
                    limits=UsageLimitRepository(s),
                    events=EventRepository(s),
                    holds_invitation=invitation is not None,
                )
            membership = await memberships.add(
                Membership(
                    tenant_id=tenant_id,
                    user_id=user_id,
                    role=role.value,
                    status=status.value,
                )
            )
            summary = f"Member added as {role.value}"
            if invitation is not None:
                mark_accepted(invitation, membership, now)
                await invitations.flush()
                summary = copy.ACCESS["invitation_accepted"].format(
                    email=invitation.email, role=copy.ROLE_LABELS[role.value]
                )
                await EventRepository(s).append(
                    ctx,
                    type="invitation.accepted",
                    subject_type="invitation",
                    subject_id=invitation.id,
                    payload={"membership_id": str(membership.id), "role": role.value},
                )
            elif status is MembershipStatus.DISABLED:
                summary = copy.ACCESS["invitation_revoked_join"].format(email=email or "")
        else:
            status = MembershipStatus.ACTIVE if active else MembershipStatus.DISABLED
            if membership.status == status.value or (active and not reactivate):
                return True
            if status is MembershipStatus.ACTIVE:  # seat limit (#809)
                await check_seat_for_join(
                    ctx,
                    memberships=memberships,
                    invitations=InvitationRepository(s),
                    limits=UsageLimitRepository(s),
                    events=EventRepository(s),
                )
            membership.status = status.value
            await memberships.flush()
            summary = "Member access enabled" if active else "Member removed"
        await AuditRepository(s).record(
            ctx,
            action=AuditAction.UPDATE,
            subject_type="membership",
            subject_id=membership.id,
            summary=summary,
        )
    return True


# ---------------------------------------------------------------- workspaces created from the app
#
# ADR 0457: `POST /workspaces` claims a suspended tenant without an organization, asks Clerk for
# the organization, then activates the claim; the `organization.created` webhook may get there
# first. Whoever comes first activates it, through this one helper, and only that one emits
# `workspace.created`.

TENANT_ID_META = "eximflow_tenant_id"


def _claimed_tenant_id(meta: Mapping[str, Any]) -> uuid.UUID | None:
    raw = meta.get(TENANT_ID_META)
    if not isinstance(raw, str):
        return None
    try:
        return uuid.UUID(raw)
    except ValueError:
        return None


async def activate_workspace(
    sessions: SessionMaker,
    tenant_id: uuid.UUID,
    org_id: str,
    *,
    actor_id: uuid.UUID | None = None,
) -> bool:
    """Give a claimed workspace (suspended, no organization) its organization and make it active.
    True only on that transition, which appends `workspace.created` once; False when it was
    already activated (with this organization) or belongs to another organization, which is
    logged `workspace_orphan_org`."""
    async with system_session(sessions) as s:
        tenants = TenantRepository(s)
        tenant = await tenants.get_for_update(tenant_id)
        if tenant is None or tenant.creation_key is None:
            # Only a claim made by `POST /workspaces` is ever adopted.
            log.warning("workspace_orphan_org", tenant_id=str(tenant_id), org=org_id)
            return False
        if tenant.external_org_id is not None or tenant.status != TenantStatus.SUSPENDED:
            if tenant.external_org_id != org_id:
                log.warning("workspace_orphan_org", tenant_id=str(tenant_id), org=org_id)
            return False
        if await tenants.get_by_external_org_id(org_id) is not None:
            log.warning("workspace_orphan_org", tenant_id=str(tenant_id), org=org_id)
            return False
        tenant.external_org_id = org_id
        tenant.status = TenantStatus.ACTIVE.value
        await tenants.flush()
        name = tenant.name
    ctx = TenantContext(
        tenant_id=tenant_id,
        actor_type=ActorType.HUMAN if actor_id is not None else ActorType.SYSTEM,
        actor_id=actor_id,
    )
    async with tenant_session(ctx, sessions) as s:
        await EventRepository(s).append(
            ctx,
            type="workspace.created",
            subject_type="tenant",
            subject_id=tenant_id,
            payload={"name": name, "external_org_id": org_id},
        )
    log.info("workspace_activated", tenant_id=str(tenant_id))
    return True
