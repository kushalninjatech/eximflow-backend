"""Create a workspace and its first owner. Used by the auth provider's webhook, the seed CLI and
tests. Idempotent per slug / external org id: provisioning the same workspace twice returns it."""

from __future__ import annotations

import uuid

from app.core.config import get_settings
from app.core.constants import ActorType, AuditAction, MembershipStatus, Role
from app.core.exceptions import ConflictError
from app.core.setup_constants import ScreeningSource
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, system_session, tenant_session
from app.models.membership import Membership
from app.models.tenant import Tenant
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.entity import LegalEntityRepository
from app.repositories.identity import AuthIdentityRepository, TenantRepository, UserRepository
from app.repositories.invitation import InvitationRepository
from app.repositories.membership import MembershipRepository
from app.repositories.numbering import NumberingRepository
from app.repositories.usage_limits import UsageLimitRepository
from app.schemas.auth import TenantProvision
from app.services.numbering_service import NumberingService
from app.services.screening_service import ScreeningService
from app.services.usage_limit_gate import check_seat_for_join


class ProvisioningService:
    def __init__(self, sessions: SessionMaker) -> None:
        self._sessions = sessions

    async def provision(
        self,
        data: TenantProvision,
        *,
        fiscal_year_start_month: int = 1,
        early_access: bool = True,  # --- #707: False leaves the workspace off credits (tests)
    ) -> tuple[uuid.UUID, uuid.UUID]:
        """Returns (tenant_id, owner user_id). A new workspace is screened first (ADR 0120): one in
        a refused jurisdiction is not created (403 `jurisdiction_restricted`, logged); one that
        matches a review entry is created and flagged for review."""
        screening = ScreeningService(self._sessions)
        async with system_session(self._sessions) as s:
            tenants = TenantRepository(s)
            existing = await tenants.get_by_slug(data.slug)
            if existing is None and data.external_org_id:
                existing = await tenants.get_by_external_org_id(data.external_org_id)
        review = None
        if existing is None:
            review = await screening.check_new_workspace(
                country=data.country,
                source=ScreeningSource.SIGNUP,
                name=data.name,
                external_org_id=data.external_org_id,
            )
        async with system_session(self._sessions) as s:
            tenants, users, identities = (
                TenantRepository(s),
                UserRepository(s),
                AuthIdentityRepository(s),
            )
            tenant = await tenants.get_by_slug(data.slug)
            if tenant is None and data.external_org_id:
                tenant = await tenants.get_by_external_org_id(data.external_org_id)
            if tenant is not None and tenant.external_org_id != data.external_org_id:
                raise ConflictError(f"The workspace address {data.slug} is taken.")
            if tenant is None:
                tenant = await tenants.add(
                    Tenant(
                        name=data.name,
                        slug=data.slug,
                        external_org_id=data.external_org_id,
                        home_cell=get_settings().cell_id,
                        country=data.country,
                        base_currency=data.base_currency,
                        timezone=data.timezone,
                        fiscal_year_start_month=fiscal_year_start_month,
                        trade_roles=[r.value for r in data.trade_roles],
                    )
                )
            user = await users.get_by_email(data.owner_email)
            if user is None:
                user = await users.create(email=data.owner_email, full_name=data.owner_name)
            if await identities.find(data.owner_auth_provider, data.owner_auth_subject) is None:
                await identities.link(
                    provider=data.owner_auth_provider,
                    subject=data.owner_auth_subject,
                    user_id=user.id,
                )
            tenant_id, user_id, fy_start = tenant.id, user.id, tenant.fiscal_year_start_month

        ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
        async with tenant_session(ctx, self._sessions) as s:
            memberships = MembershipRepository(s)
            if await memberships.get_by_user(user_id) is None:
                await memberships.add(
                    Membership(
                        tenant_id=tenant_id,
                        user_id=user_id,
                        role=Role.OWNER.value,
                        status=MembershipStatus.ACTIVE.value,
                    )
                )
                await AuditRepository(s).record(
                    ctx,
                    action=AuditAction.CREATE,
                    subject_type="tenant",
                    subject_id=tenant_id,
                    summary=f"Workspace {data.name} created",
                )
            # The workspace's default legal entity, from its company profile (ADR 0130).
            await LegalEntityRepository(s).default()
            numbering = NumberingService(
                ctx, NumberingRepository(s), AuditRepository(s), fiscal_year_start_month=fy_start
            )
            await numbering.ensure_defaults()
            # --- #707 early access plan: the plan and this month's AI credits.
            if early_access:
                from app.services.early_access_service import EarlyAccessService

                await EarlyAccessService.on(ctx, s).ensure_cycle()
            # --- end #707
        if review is not None:
            await screening.flag_new_workspace(tenant_id, review, source=ScreeningSource.SIGNUP)
        return tenant_id, user_id

    async def add_member(
        self,
        tenant_id: uuid.UUID,
        *,
        email: str,
        full_name: str,
        role: Role,
        auth_provider: str,
        auth_subject: str,
    ) -> uuid.UUID:
        """Add (or re-activate) a member; returns the user id."""
        async with system_session(self._sessions) as s:
            users, identities = UserRepository(s), AuthIdentityRepository(s)
            user = await users.get_by_email(email)
            if user is None:
                user = await users.create(email=email, full_name=full_name)
            if await identities.find(auth_provider, auth_subject) is None:
                await identities.link(provider=auth_provider, subject=auth_subject, user_id=user.id)
            user_id = user.id
        ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
        async with tenant_session(ctx, self._sessions) as s:
            memberships = MembershipRepository(s)
            existing = await memberships.get_by_user(user_id)
            if existing is None or existing.status != MembershipStatus.ACTIVE.value:
                # Seat limit (#809): staff provisioning is exempt in `pause` mode (ADR 0763).
                await check_seat_for_join(
                    ctx,
                    memberships=memberships,
                    invitations=InvitationRepository(s),
                    limits=UsageLimitRepository(s),
                    events=EventRepository(s),
                    exempt=True,
                )
            if existing is None:
                await memberships.add(
                    Membership(tenant_id=tenant_id, user_id=user_id, role=role.value)
                )
            else:
                existing.role = role.value
                existing.status = MembershipStatus.ACTIVE.value
                await memberships.flush()
        return user_id
