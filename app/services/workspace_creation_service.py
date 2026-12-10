"""Create a workspace from the app (`POST /workspaces`, ADR 0457).

Claim first, then the auth provider, then activate:

1. Screen the country (ADR 0120). A refused jurisdiction: 403, nothing created anywhere.
2. Claim: the tenant row, fully provisioned (owner membership, default legal entity, numbering
   defaults, audit), `suspended` and without an organization, so no token can reach it. The
   (person, Idempotency-Key) unique index makes retries and parallel requests converge on it.
3. Ask the auth provider (Clerk) for the organization, its `public_metadata` naming the claim.
4. Activate (`activate_workspace`): the organization id goes on the claim, the workspace becomes
   `active`, `workspace.created` is emitted once. The `organization.created` webhook may do this
   first (it adopts the claim); whoever does it, it happens once.

A provider failure leaves only an unreachable suspended claim; a retry with the same key resumes
it. The 201 answer is built from the tenant row, so a replay never expires.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from app.clients.auth.base import DirectoryError, OrganizationDirectory, Principal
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
from app.core.exceptions import (
    AppError,
    ConflictError,
    PreconditionRequiredError,
    UnauthorizedError,
    UnprocessableError,
    UpstreamUnavailableError,
)
from app.core.logging import get_logger
from app.core.platform_ops_constants import SIGNUP_APPROVAL_REQUIRED, PlatformHold
from app.core.setup_constants import ScreeningAction, ScreeningSource, ScreeningStatus
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, system_session, tenant_session
from app.models.membership import Membership
from app.models.tenant import Tenant
from app.packs.registry import get_pack
from app.repositories.activity import AuditRepository
from app.repositories.entity import LegalEntityRepository
from app.repositories.identity import AuthIdentityRepository, TenantRepository, UserRepository
from app.repositories.membership import MembershipRepository
from app.repositories.numbering import NumberingRepository
from app.repositories.platform_settings import PlatformSettingsRepository
from app.schemas.workspace_create import SignedInUser, WorkspaceCreate, WorkspaceCreated
from app.services.clerk_sync_service import (
    TENANT_ID_META,
    activate_workspace,
    ensure_user,
    full_name,
    slugify,
)
from app.services.idempotency_service import request_hash
from app.services.numbering_service import NumberingService
from app.services.operator_mail_service import OperatorMailService
from app.services.screening_service import (
    ScreeningService,
    restricted_error,
    screen_location,
)

log = get_logger("workspace_creation")

PATH = "/api/v1/workspaces"
# At most this many workspaces created by one person in any rolling 24 hours.
DAILY_LIMIT = 5
DAILY_WINDOW = timedelta(hours=24)
# A claim without an organization younger than this is taken to be in its provider call.
IN_PROGRESS_FOR = timedelta(seconds=60)
# The only provider whose directory may create the user on first sight (ADR 0262).
JIT_PROVIDER = "clerk"
NOT_SET_UP = "This account isn't set up yet."


def _code(code: str) -> dict[str, str]:
    return {"code": code}


async def resolve_signed_in_user(
    sessions: SessionMaker, principal: Principal, directory: OrganizationDirectory | None
) -> SignedInUser:
    """The person behind a verified token, without requiring a workspace: their auth identity,
    else (Clerk only) the provider's directory through the JIT helper (ADR 0262); else 401."""
    async with system_session(sessions) as s:
        identity = await AuthIdentityRepository(s).find(principal.provider, principal.subject)
        user_id = identity.user_id if identity is not None else None
    if user_id is None:
        user_id = await _provision_user(sessions, principal, directory)
    async with system_session(sessions) as s:
        user = await UserRepository(s).get(user_id)
        if user is None or not user.is_active:
            raise UnauthorizedError("This account is disabled.")
        return SignedInUser(
            user_id=user.id,
            provider=principal.provider,
            subject=principal.subject,
            email=user.email,
        )


async def _provision_user(
    sessions: SessionMaker, principal: Principal, directory: OrganizationDirectory | None
) -> uuid.UUID:
    if principal.provider != JIT_PROVIDER or directory is None:
        raise UnauthorizedError(NOT_SET_UP, context={"subject": principal.subject})
    try:
        found = await directory.get_user(principal.subject)
    except DirectoryError as exc:
        log.warning("jit_lookup_failed", lookup="user", error=str(exc))
        raise UnauthorizedError(NOT_SET_UP, context={"subject": principal.subject}) from exc
    if found is None or found.subject != principal.subject or "@" not in found.email:
        raise UnauthorizedError(NOT_SET_UP, context={"subject": principal.subject})
    email = found.email.strip().lower()
    try:
        return await ensure_user(
            sessions,
            provider=principal.provider,
            subject=principal.subject,
            email=email,
            name=full_name(found.first_name, found.last_name, email.split("@")[0]),
            update=False,
        )
    except Exception:
        # Lost a race with the `user.*` webhook or a parallel first request (ADR 0262 §4).
        async with system_session(sessions) as s:
            identity = await AuthIdentityRepository(s).find(principal.provider, principal.subject)
        if identity is None:
            raise
        return identity.user_id


class WorkspaceCreationService:
    def __init__(
        self,
        sessions: SessionMaker,
        directory: OrganizationDirectory | None,
        settings: Settings,
    ) -> None:
        self._sessions = sessions
        self._directory = directory
        self._settings = settings

    async def create(
        self, user: SignedInUser, body: WorkspaceCreate, key: str | None
    ) -> WorkspaceCreated:
        if key is None or not key.strip():
            raise PreconditionRequiredError(
                copy.WORKSPACE_CREATION["idempotency_key_required"],
                details=_code("idempotency_key_required"),
            )
        key = key.strip()
        if body.data_region is not None and body.data_region != self._settings.region:
            raise ConflictError(
                copy.WORKSPACE_CREATION["region_unavailable"].format(
                    requested=body.data_region, available=self._settings.region
                ),
                details=_code("region_unavailable"),
            )
        digest = request_hash("POST", PATH, body)
        claim = await self._claim_for(user, key)
        if claim is not None:
            return await self._resume(user, claim, digest)
        await self._check_daily_limit(user)
        # Refuses (403, logged) here; a review match is flagged in `_finish` before the provider
        # call, on this request and on any resume, so an active workspace is never unflagged.
        await ScreeningService(self._sessions).check_new_workspace(
            country=body.country,
            source=ScreeningSource.SIGNUP,
            name=body.name,
            external_org_id=None,
        )
        claim, mine = await self._claim(user, body, key, digest)
        if not mine:  # a parallel request with the same key claimed first
            return await self._resume(user, claim, digest)
        return await self._finish(user, claim)

    async def _resume(self, user: SignedInUser, claim: Tenant, digest: str) -> WorkspaceCreated:
        """The same key again: replay a finished workspace, finish an abandoned claim, refuse a
        different body or a claim whose first request is still in its provider call."""
        if claim.creation_request_hash != digest:
            raise ConflictError(
                copy.WORKSPACE_CREATION["idempotency_key_reused"],
                details=_code("idempotency_key_reused"),
            )
        if claim.external_org_id is None and claim.created_at > clock.now() - IN_PROGRESS_FOR:
            raise self._in_progress()
        return await self._finish(user, claim)

    @staticmethod
    def _in_progress() -> ConflictError:
        return ConflictError(
            copy.WORKSPACE_CREATION["workspace_creation_in_progress"],
            details=_code("workspace_creation_in_progress"),
        )

    # ---------------------------------------------------------------- steps

    async def _claim_for(self, user: SignedInUser, key: str) -> Tenant | None:
        async with system_session(self._sessions) as s:
            return await TenantRepository(s).get_by_creation_key(user.user_id, key)

    async def _check_daily_limit(self, user: SignedInUser) -> None:
        """Early answer before screening; `_claim` checks again under the person's lock."""
        async with system_session(self._sessions) as s:
            await self._limit(TenantRepository(s), user)

    @staticmethod
    async def _limit(tenants: TenantRepository, user: SignedInUser) -> None:
        """Workspaces created in the last 24 hours: those with an organization, plus claims still
        in their provider call. A claim whose provider call failed doesn't count."""
        now = clock.now()
        count = await tenants.count_created_by_since(
            user.user_id, now - DAILY_WINDOW, pending_since=now - IN_PROGRESS_FOR
        )
        if count >= DAILY_LIMIT:
            raise ConflictError(
                copy.WORKSPACE_CREATION["workspace_limit"].format(limit=DAILY_LIMIT),
                details=_code("workspace_limit"),
            )

    async def _claim(
        self, user: SignedInUser, body: WorkspaceCreate, key: str, digest: str
    ) -> tuple[Tenant, bool]:
        """Insert the suspended, organization-less tenant and provision it; (claim, True). When a
        parallel request with the same key claimed first: (theirs, False).

        One transaction holds the person's row lock (`SELECT ... FOR UPDATE` on `users`), so the
        daily limit is counted and the claim inserted without a parallel request in between. A
        slug taken meanwhile by someone else is retried once with a random suffix."""
        fy_start = get_pack(body.country).fiscal_year_start_month
        tenant_id: uuid.UUID | None = None
        for attempt in range(2):
            try:
                async with system_session(self._sessions) as s:
                    await UserRepository(s).get_for_update(user.user_id)
                    tenants = TenantRepository(s)
                    existing = await tenants.get_by_creation_key(user.user_id, key)
                    if existing is not None:
                        return existing, False
                    await self._limit(tenants, user)
                    # --- #713 sign-up approval: decided when the row is inserted, under this lock.
                    pending = await PlatformSettingsRepository(s).get_bool(
                        SIGNUP_APPROVAL_REQUIRED, False
                    )
                    # --- end #713
                    slug = slugify(body.name, "workspace")
                    if attempt > 0 or await tenants.get_by_slug(slug) is not None:
                        slug = f"{slug[:50]}-{uuid.uuid4().hex[:8]}"
                    tenant = await tenants.add(
                        Tenant(
                            name=body.name,
                            slug=slug,
                            external_org_id=None,
                            status=TenantStatus.SUSPENDED.value,
                            home_cell=self._settings.cell_id,
                            country=body.country,
                            base_currency=body.base_currency,
                            timezone="UTC",
                            fiscal_year_start_month=fy_start,
                            trade_roles=[r.value for r in body.trade_roles],
                            created_by_user_id=user.user_id,
                            creation_key=key,
                            creation_request_hash=digest,
                            created_at=clock.now(),
                            # --- #713: pending until an operator approves (ADR 0705)
                            platform_hold=PlatformHold.PENDING_APPROVAL.value if pending else None,
                            platform_hold_at=clock.now() if pending else None,
                            # --- end #713
                        )
                    )
                    tenant_id = tenant.id
                break
            except AppError:
                raise
            except Exception:
                # Services can't import SQLAlchemy's IntegrityError: the re-read decides. The
                # (person, key) index: theirs is the claim. Else the slug: one more try.
                theirs = await self._claim_for(user, key)
                if theirs is not None:
                    log.info("workspace_claim_converged")
                    return theirs, False
                if attempt > 0:
                    raise
                log.info("workspace_slug_retry")
        assert tenant_id is not None
        await self._provision(user, tenant_id, body.name, fy_start)
        log.info("workspace_claimed", tenant_id=str(tenant_id))
        claim = await self._claim_for(user, key)
        assert claim is not None
        return claim, True

    async def _provision(
        self, user: SignedInUser, tenant_id: uuid.UUID, name: str, fy_start: int
    ) -> None:
        """The claim's tenant rows, in one transaction as the person creating it: owner
        membership, audit, default legal entity, numbering defaults (ProvisioningService's
        order). Idempotent, so a resumed claim can run it again."""
        ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.HUMAN, actor_id=user.user_id)
        async with tenant_session(ctx, self._sessions) as s:
            memberships = MembershipRepository(s)
            if await memberships.get_by_user(user.user_id) is None:
                await memberships.add(
                    Membership(
                        tenant_id=tenant_id,
                        user_id=user.user_id,
                        role=Role.OWNER.value,
                        status=MembershipStatus.ACTIVE.value,
                    )
                )
                await AuditRepository(s).record(
                    ctx,
                    action=AuditAction.CREATE,
                    subject_type="tenant",
                    subject_id=tenant_id,
                    summary=f"Workspace {name} created",
                )
            await LegalEntityRepository(s).default()
            await NumberingService(
                ctx, NumberingRepository(s), AuditRepository(s), fiscal_year_start_month=fy_start
            ).ensure_defaults()
            # --- #707 early access plan: the plan and this month's AI credits, as the system.
            from app.services.early_access_service import EarlyAccessService

            await EarlyAccessService.on(
                TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM), s
            ).ensure_cycle()
            # --- end #707

    async def _finish(self, user: SignedInUser, claim: Tenant) -> WorkspaceCreated:
        """Resume a claim: (re)provision its rows, create the organization if it has none,
        activate it, answer from the row."""
        if claim.external_org_id is None:
            await self._provision(user, claim.id, claim.name, claim.fiscal_year_start_month)
            await self._screen_claim(claim)
            org_id = await self._create_organization(user, claim)
            if not await activate_workspace(
                self._sessions, claim.id, org_id, actor_id=user.user_id
            ):
                log.info("workspace_activated_elsewhere", tenant_id=str(claim.id))
            async with system_session(self._sessions) as s:
                found = await TenantRepository(s).get(claim.id)
            assert found is not None
            claim = found
        if claim.external_org_id is None:  # pragma: no cover - activation always sets it
            raise UpstreamUnavailableError(
                copy.WORKSPACE_CREATION["auth_provider_unavailable"],
                details=_code("auth_provider_unavailable"),
            )
        # --- #712 operator emails: the new-sign-up notice, after the claim is active
        await self._notify_operators(claim.id)
        # --- end #712
        return self._read(claim, claim.external_org_id)

    # --- #712 operator emails
    async def _notify_operators(self, tenant_id: uuid.UUID) -> None:
        """Never fails a sign-up; keyed per operator, so a resumed or replayed request adds
        nothing."""
        if not self._settings.ops_signup_notice_enabled:
            return
        try:
            await OperatorMailService(self._sessions, self._settings).notify_signup(tenant_id)
        except Exception:
            log.warning("operator_signup_notice_failed", tenant_id=str(tenant_id), exc_info=True)

    # --- end #712

    async def _screen_claim(self, claim: Tenant) -> None:
        """Before the provider call, on the first request and on every resume: flag a review
        match (idempotent, ADR 0120), so the workspace is never active and unflagged; refuse a
        jurisdiction the list now refuses (the claim stays unreachable)."""
        entry = screen_location(claim.country)
        if entry is None:
            return
        if entry.action is ScreeningAction.REFUSE:
            raise restricted_error(entry)
        await ScreeningService(self._sessions).flag_new_workspace(
            claim.id, entry, source=ScreeningSource.SIGNUP
        )

    async def _create_organization(self, user: SignedInUser, claim: Tenant) -> str:
        if self._directory is None:
            log.warning("workspace_directory_missing", tenant_id=str(claim.id))
            raise UpstreamUnavailableError(
                copy.WORKSPACE_CREATION["auth_provider_unavailable"],
                details=_code("auth_provider_unavailable"),
            )
        try:
            return await self._directory.create_organization(
                name=claim.name,
                created_by=user.subject,
                public_metadata={
                    "country": claim.country,
                    "base_currency": claim.base_currency,
                    "trade_roles": list(claim.trade_roles),
                    TENANT_ID_META: str(claim.id),
                },
            )
        except DirectoryError as exc:
            log.warning(
                "workspace_org_failed",
                tenant_id=str(claim.id),
                retryable=exc.retryable,
                error=str(exc),
            )
            if exc.retryable:
                raise UpstreamUnavailableError(
                    copy.WORKSPACE_CREATION["auth_provider_unavailable"],
                    details=_code("auth_provider_unavailable"),
                ) from exc
            raise UnprocessableError(
                copy.WORKSPACE_CREATION["auth_provider_refused"],
                details=_code("auth_provider_refused"),
            ) from exc

    def _read(self, tenant: Tenant, org_id: str) -> WorkspaceCreated:
        return WorkspaceCreated(
            tenant_id=tenant.id,
            external_org_id=org_id,
            name=tenant.name,
            slug=tenant.slug,
            country=tenant.country,
            base_currency=tenant.base_currency,
            trade_roles=[TradeRole(r) for r in tenant.trade_roles],
            fiscal_year_start_month=tenant.fiscal_year_start_month,
            data_region=self._settings.region,
            screening="review" if tenant.screening_status == ScreeningStatus.REVIEW else "clear",
        )
