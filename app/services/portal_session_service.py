"""Resolve a verified portal token to an outside person's session in one workspace (ADR 0410 §5).

Separate from `AuthService.resolve` (members): a portal token carries no organization, and the
person is found through `external_users`, never `memberships`.

1. A system transaction asks the SECURITY DEFINER lookups (migration 0801) where the Clerk user is
   linked; they return `(tenant_id, external_user_id)` pairs only.
2. When that isn't enough (no link at all, or the requested workspace isn't linked), the Clerk
   user's verified primary email is read from the provider's Backend API (never token claims,
   ADR 0262 §2) and matched against live invitations nobody is linked to yet.
3. Each candidate row is read inside its own tenant's transaction (RLS), and the chosen one is
   linked on first sign-in (`auth_subject`, `status=active`, audited as the outside person).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

import structlog

from app.clients.auth.base import DirectoryError, OrganizationDirectory, Principal
from app.clients.storage.base import ObjectStorage
from app.core import clock, copy
from app.core.constants import (
    ActorType,
    AuditAction,
    ExternalAccessMode,
    ExternalUserKind,
    ExternalUserStatus,
    TenantStatus,
)
from app.core.exceptions import (
    AppError,
    ConflictError,
    PermissionDeniedError,
    UpstreamUnavailableError,
)
from app.core.logging import get_logger
from app.core.portal import CAPABILITIES, LAST_SEEN_EVERY, PortalErrorCode, PortalSession
from app.core.tenancy import TenantContext
from app.db.session import DbSession, SessionMaker, system_session, tenant_session
from app.models.external_user import ExternalUser
from app.models.tenant import Tenant
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.external_user import (
    ExternalLookups,
    PortalLink,
    PortalLinkLookup,
    PortalUserRepository,
)
from app.repositories.identity import TenantRepository
from app.schemas.portal import (
    PortalCapabilitiesRead,
    PortalMeRead,
    PortalPartyRead,
    PortalUserRead,
    PortalWorkspaceRead,
)
from app.services.workspace_hold_service import current_hold, hold_refusal

log = get_logger("portal")

SUBJECT = "external_user"
LOGO_URL_TTL = timedelta(minutes=10)
# How long a Clerk user's verified email (or "no such user") is remembered per process, so a
# repeated portal request doesn't call the provider each time (ADR 0410 §5).
EMAIL_TTL = timedelta(minutes=5)
NO_EMAIL_TTL = timedelta(seconds=60)
EMAIL_CACHE_MAX = 10_000


class EmailCache:
    """Process-local subject -> verified email (None: the provider knows no such user), bounded;
    expired entries go first, then the oldest. Provider failures are never remembered."""

    def __init__(self, max_entries: int = EMAIL_CACHE_MAX) -> None:
        self._max = max_entries
        self._entries: dict[str, tuple[str | None, datetime]] = {}

    def get(self, subject: str) -> tuple[bool, str | None]:
        entry = self._entries.get(subject)
        if entry is None:
            return False, None
        email, until = entry
        if until <= clock.now():
            del self._entries[subject]
            return False, None
        return True, email

    def put(self, subject: str, email: str | None) -> None:
        now = clock.now()
        if subject not in self._entries and len(self._entries) >= self._max:
            for stale in [k for k, (_, until) in self._entries.items() if until <= now]:
                del self._entries[stale]
            while len(self._entries) >= self._max:
                del self._entries[next(iter(self._entries))]
        self._entries.pop(subject, None)
        self._entries[subject] = (email, now + (EMAIL_TTL if email else NO_EMAIL_TTL))

    def clear(self) -> None:
        self._entries.clear()


email_cache = EmailCache()


class _State(StrEnum):
    USABLE = "usable"
    SUSPENDED = "suspended"
    REFUSED = "refused"
    # The workspace itself is suspended, deleted or on a platform hold.
    UNAVAILABLE = "unavailable"


def not_invited() -> PermissionDeniedError:
    return PermissionDeniedError(
        copy.PORTAL["not_invited"], details={"code": PortalErrorCode.NOT_INVITED.value}
    )


def suspended() -> PermissionDeniedError:
    return PermissionDeniedError(
        copy.PORTAL["access_suspended"], details={"code": PortalErrorCode.ACCESS_SUSPENDED.value}
    )


def workspace_refusal(tenant: Tenant | None) -> AppError | None:
    """Why the workspace can't open a portal session now, as the member path refuses it
    (`AuthService._account`, ADR 0704 holds); None when it can."""
    code = {"code": PortalErrorCode.ACCESS_SUSPENDED.value}
    if tenant is None or tenant.status == TenantStatus.DELETED:
        return PermissionDeniedError(copy.DATA_RIGHTS["workspace_deleted"], details=code)
    if tenant.status != TenantStatus.ACTIVE:
        return PermissionDeniedError(copy.PORTAL["workspace_suspended"], details=code)
    hold = current_hold(tenant)
    if hold is not None:
        return hold_refusal(hold)
    return None


def state_of(row: ExternalUser, subject: str) -> _State:
    """What a row means for this Clerk user right now (ADR 0410 §1, §5)."""
    if row.auth_subject is not None and row.auth_subject != subject:
        return _State.REFUSED  # someone else's row: email changes never re-link
    if row.archived_at is not None or row.status == ExternalUserStatus.SUSPENDED.value:
        return _State.SUSPENDED
    if row.status == ExternalUserStatus.ACTIVE.value:
        return _State.USABLE if row.auth_subject == subject else _State.REFUSED
    # `invited`: usable until the invitation expires (a linked row is never `invited`).
    if row.invite_expires_at is not None and row.invite_expires_at <= clock.now():
        return _State.REFUSED
    return _State.USABLE


@dataclass(frozen=True)
class _Candidate:
    link: PortalLink
    state: _State
    refusal: AppError | None = None


class PortalSessionService:
    def __init__(
        self, sessions: SessionMaker, directory: OrganizationDirectory | None = None
    ) -> None:
        """`directory`: the auth provider's directory, asked for the Clerk user's verified email
        (remembered per process for `EMAIL_TTL`)."""
        self._sessions = sessions
        self._directory = directory

    # ---------------------------------------------------------------- resolve

    async def resolve(
        self, principal: Principal, workspace: uuid.UUID | None = None
    ) -> PortalSession:
        """`workspace`: the tenant id from `X-Portal-Workspace`, if the request named one."""
        if principal.org_external_id:
            # The portal signs in without an organization; a member session never opens it.
            raise not_invited()
        subject = principal.subject
        async with system_session(self._sessions) as s:
            linked = await PortalLinkLookup(s).for_subject(subject)
        links = {link.tenant_id: link for link in linked}
        # Open invitations at the verified email always join the choice: a person linked in A
        # and newly invited by B sees B too.
        for link in await self._invitations(subject):
            links.setdefault(link.tenant_id, link)

        if workspace is not None:
            chosen = links.get(workspace)
            if chosen is None:
                raise not_invited()
            candidate = await self._candidate(chosen, subject)
        else:
            candidates = [await self._candidate(link, subject) for link in links.values()]
            usable = [c for c in candidates if c.state is _State.USABLE]
            if len(usable) > 1:
                raise await self._choose(usable)
            if not usable:
                for c in candidates:
                    if c.refusal is not None:
                        raise c.refusal
                if any(c.state is _State.SUSPENDED for c in candidates):
                    raise suspended()
                raise not_invited()
            candidate = usable[0]
        if candidate.refusal is not None:
            raise candidate.refusal
        if candidate.state is _State.SUSPENDED:
            raise suspended()
        if candidate.state is not _State.USABLE:
            raise not_invited()
        return await self._open(candidate.link, subject)

    async def _invitations(self, subject: str) -> list[PortalLink]:
        """Live, unlinked invitations at the Clerk user's verified primary email."""
        if self._directory is None:
            return []
        known, email = email_cache.get(subject)
        if not known:
            try:
                user = await self._directory.get_user(subject)
            except DirectoryError as exc:
                log.warning("portal_directory_unavailable", subject=subject, error=str(exc))
                raise UpstreamUnavailableError(
                    copy.PORTAL["sign_in_unavailable"],
                    details={"code": PortalErrorCode.SIGN_IN_UNAVAILABLE.value},
                ) from exc
            email = user.email if user is not None and "@" in user.email else None
            email_cache.put(subject, email)
        if email is None:
            return []
        async with system_session(self._sessions) as s:
            return await PortalLinkLookup(s).invitations_for_email(email)

    async def _candidate(self, link: PortalLink, subject: str) -> _Candidate:
        async with tenant_session(self._ctx(link, ActorType.SYSTEM), self._sessions) as s:
            row = await PortalUserRepository(s).get(link.external_user_id)
            state = state_of(row, subject) if row is not None else _State.REFUSED
            refusal = workspace_refusal(await TenantRepository(s).get(link.tenant_id))
        if refusal is not None and state is not _State.REFUSED:
            return _Candidate(link=link, state=_State.UNAVAILABLE, refusal=refusal)
        return _Candidate(link=link, state=state)

    async def _choose(self, usable: list[_Candidate]) -> ConflictError:
        async with system_session(self._sessions) as s:
            tenants = await PortalLinkLookup(s).tenants([c.link.tenant_id for c in usable])
        workspaces = [
            {"id": str(c.link.tenant_id), "name": tenants[c.link.tenant_id].name}
            for c in usable
            if c.link.tenant_id in tenants
        ]
        return ConflictError(
            copy.PORTAL["workspace_required"],
            details={"code": PortalErrorCode.WORKSPACE_REQUIRED.value, "workspaces": workspaces},
        )

    async def _open(self, link: PortalLink, subject: str) -> PortalSession:
        """Inside the person's tenant, as the person: link on first sign-in, note the visit at
        most once per `LAST_SEEN_EVERY`, and read the grants."""
        ctx = self._ctx(link, ActorType.EXTERNAL)
        async with tenant_session(ctx, self._sessions) as s:
            users = PortalUserRepository(s)
            row = await users.get_for_update(link.external_user_id)
            if row is None:
                raise not_invited()
            refusal = workspace_refusal(await TenantRepository(s).get(link.tenant_id))
            if refusal is not None:
                raise refusal
            state = state_of(row, subject)  # again, under the row lock
            if state is _State.SUSPENDED:
                raise suspended()
            if state is not _State.USABLE:
                raise not_invited()
            now = clock.now()
            if row.auth_subject is None:
                await self._link(s, ctx, row, subject, now)
            elif row.last_seen_at is None or now - row.last_seen_at >= LAST_SEEN_EVERY:
                await users.touch_seen(row.id, now)
            shipments: frozenset[uuid.UUID] = frozenset()
            orders: frozenset[uuid.UUID] = frozenset()
            if row.access_mode == ExternalAccessMode.SELECTED.value:
                shipments, orders = await users.granted(row.id)
            session = PortalSession(
                tenant_id=row.tenant_id,
                external_user_id=row.id,
                party_id=row.party_id,
                kind=ExternalUserKind(row.kind),
                language=row.language,
                access_mode=row.access_mode,
                shipment_ids=shipments,
                purchase_order_ids=orders,
            )
        structlog.contextvars.bind_contextvars(
            external_user_id=str(session.external_user_id), tenant_id=str(session.tenant_id)
        )
        return session

    async def _link(
        self, s: DbSession, ctx: TenantContext, row: ExternalUser, subject: str, now: datetime
    ) -> None:
        """First sign-in: the Clerk user becomes this row's, for good (ADR 0410 §5)."""
        before = row.status
        row.auth_subject = subject
        row.status = ExternalUserStatus.ACTIVE.value
        row.last_seen_at = now
        row.version += 1
        await s.flush()
        await AuditRepository(s).record(
            ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=row.id,
            summary=copy.PORTAL["activated"].format(name=row.name)[:500],
            changes={"status": [before, row.status], "auth_subject": [None, "set"]},
        )
        await EventRepository(s).append(
            ctx,
            type="external_user.activated",
            subject_type=SUBJECT,
            subject_id=row.id,
            payload={"kind": row.kind, "party_id": str(row.party_id), "status": row.status},
        )

    @staticmethod
    def _ctx(link: PortalLink, actor: ActorType) -> TenantContext:
        return TenantContext(
            tenant_id=link.tenant_id,
            actor_type=actor,
            actor_id=link.external_user_id if actor is ActorType.EXTERNAL else None,
        )

    # ---------------------------------------------------------------- GET /portal/me

    async def me(self, portal: PortalSession, storage: ObjectStorage) -> PortalMeRead:
        ctx = TenantContext(
            tenant_id=portal.tenant_id,
            actor_type=ActorType.EXTERNAL,
            actor_id=portal.external_user_id,
        )
        async with tenant_session(ctx, self._sessions) as s:
            row = await PortalUserRepository(s).get(portal.external_user_id)
            if row is None:
                raise not_invited()
            party = (await ExternalLookups(s).parties([row.party_id])).get(row.party_id)
            tenant = await TenantRepository(s).get(portal.tenant_id)
            if party is None or tenant is None:
                raise not_invited()
            logo_key = tenant.logo_key
            workspace_name, workspace_country = tenant.name, tenant.country
        logo_url = (
            await storage.signed_url(ctx, logo_key, LOGO_URL_TTL) if logo_key is not None else None
        )
        caps = CAPABILITIES[portal.kind]
        return PortalMeRead(
            user=PortalUserRead(
                id=row.id, name=row.name, email=row.email, kind=portal.kind, language=row.language
            ),
            party=PortalPartyRead(id=party.id, name=party.name, country=party.country),
            workspace=PortalWorkspaceRead(
                name=workspace_name, country=workspace_country, logo_url=logo_url
            ),
            capabilities=PortalCapabilitiesRead(
                shipments=caps.shipments,
                orders=caps.orders,
                invoices=caps.invoices,
                purchase_orders=caps.purchase_orders,
                upload_kinds=list(caps.upload_kinds),
                milestone_codes=list(caps.milestone_codes),
            ),
        )
