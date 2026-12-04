"""Outside people: invite, change access, suspend and archive (ADR 0410; SET-06b, POR-02..06).

An outside person (customs broker, forwarder, buyer or supplier contact) is never a member: no
membership, role or permission. They are an `external_users` row linked to one live party whose
roles match their kind, and they see either every record of that party in their role or exactly
the records granted here.

Inviting is a person's act (the member's click is the approval, hard rule 2) and reaches the auth
provider only through the outbox (hard rule 4) as an application-level invitation,
`auth.external_invitation.create` (ADR 0450), never a member (organization) invitation. Every write
is audited and emits an `external_user.*` event in the same transaction.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from app.core import clock, copy
from app.core.access_constants import AuthOutboxKind
from app.core.constants import (
    EXTERNAL_KIND_PARTY_ROLE,
    AuditAction,
    ExternalAccessMode,
    ExternalGrantSubject,
    ExternalUserKind,
    ExternalUserStatus,
    OutboxStatus,
)
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.models.external_user import ExternalAccessGrant, ExternalUser
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.external_user import (
    SUBJECT,
    ExternalAccessGrantRepository,
    ExternalLookups,
    ExternalUserFilters,
    ExternalUserRepository,
    PartyInfo,
)
from app.repositories.reliability import OutboxRepository
from app.schemas.external_user import (
    ExternalAccess,
    ExternalAccessRead,
    ExternalUserCreate,
    ExternalUserRead,
    ExternalUserUpdate,
)
from app.schemas.pagination import Page
from app.services.record_support import ensure_can_see_archived

Grant = tuple[ExternalGrantSubject, uuid.UUID]


@dataclass(frozen=True)
class ExternalUserRepositories:
    users: ExternalUserRepository
    grants: ExternalAccessGrantRepository
    lookups: ExternalLookups
    outbox: OutboxRepository
    audit: AuditRepository
    events: EventRepository


# ---------------------------------------------------------------- rules (pure)


def invite_key(external_user_id: uuid.UUID, n: int) -> str:
    """The outbox idempotency key of the person's n-th invitation (1 = the first, ADR 0410 §0)."""
    return f"external-user:{external_user_id}:invite:{n}"


def revoke_key(external_user_id: uuid.UUID, n: int) -> str:
    return f"external-user:{external_user_id}:revoke:{n}"


def ensure_party_role(kind: ExternalUserKind, party: PartyInfo) -> None:
    """`cha` needs a customs broker, `forwarder` a freight forwarder, `buyer` a customer and
    `supplier` a supplier (ADR 0410 §1)."""
    role = EXTERNAL_KIND_PARTY_ROLE[kind]
    if role.value not in party.roles:
        raise UnprocessableError(
            copy.EXTERNAL_USERS["party_role_mismatch"].format(
                party=party.name, role=copy.EXTERNAL_USER_ROLE_LABELS[role.value]
            ),
            details={"code": "party_role_mismatch", "kind": kind.value, "needs_role": role.value},
        )


def requested_grants(access: ExternalAccess) -> builtins.list[Grant]:
    """The grant set `access` asks for: none for `all_for_party` (any ids sent with it are ignored,
    ADR 0410 §2), else each id once, in order."""
    if access.mode is ExternalAccessMode.ALL_FOR_PARTY:
        return []
    out: builtins.list[Grant] = []
    seen: set[Grant] = set()
    pairs = [(ExternalGrantSubject.SHIPMENT, i) for i in access.shipment_ids] + [
        (ExternalGrantSubject.PURCHASE_ORDER, i) for i in access.purchase_order_ids
    ]
    for pair in pairs:
        if pair not in seen:
            seen.add(pair)
            out.append(pair)
    return out


def status_after(current: ExternalUserStatus, requested: str, *, signed_in: bool) -> str:
    """A member suspends an invited or active person, or lifts a suspension: back to `active` if
    they have signed in, else back to `invited` (only the sign-in resolver activates). `active` on
    a person who isn't suspended changes nothing (ADR 0410 §1)."""
    if requested == ExternalUserStatus.SUSPENDED.value:
        return ExternalUserStatus.SUSPENDED.value
    if current is ExternalUserStatus.SUSPENDED:
        return (ExternalUserStatus.ACTIVE if signed_in else ExternalUserStatus.INVITED).value
    return current.value


def access_read(mode: str, grants: Sequence[ExternalAccessGrant]) -> ExternalAccessRead:
    return ExternalAccessRead(
        mode=ExternalAccessMode(mode),
        shipment_ids=[
            g.subject_id for g in grants if g.subject_type == ExternalGrantSubject.SHIPMENT.value
        ],
        purchase_order_ids=[
            g.subject_id
            for g in grants
            if g.subject_type == ExternalGrantSubject.PURCHASE_ORDER.value
        ],
    )


# ---------------------------------------------------------------- service


class ExternalUserService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: ExternalUserRepositories,
        *,
        permissions: frozenset[Permission] = frozenset(),
        invitation_ttl: timedelta = timedelta(days=7),
        redirect_url: str | None = None,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._permissions = permissions
        self._ttl = invitation_ttl
        self._redirect = redirect_url

    # ------------------------------------------------------------ reads

    async def list(
        self,
        *,
        q: str | None = None,
        kind: ExternalUserKind | None = None,
        status: ExternalUserStatus | None = None,
        party_id: uuid.UUID | None = None,
        include_archived: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[ExternalUserRead]:
        ensure_can_see_archived(self._permissions, include_archived)
        rows, next_cursor = await self._r.users.search(
            ExternalUserFilters(
                q=q,
                kind=kind.value if kind else None,
                status=status.value if status else None,
                party_id=party_id,
                include_archived=include_archived,
            ),
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def get(self, external_user_id: uuid.UUID) -> ExternalUserRead:
        return (await self._reads([await self._require(external_user_id)]))[0]

    # ------------------------------------------------------------ writes

    async def create(self, data: ExternalUserCreate) -> ExternalUserRead:
        party = await self._live_party(data.party_id)
        if await self._r.users.live_by_email(data.email) is not None:
            raise ConflictError(
                copy.EXTERNAL_USERS["exists"].format(email=data.email),
                details={"code": "external_user_exists"},
            )
        ensure_party_role(data.kind, party)
        grants = await self._checked_grants(data.kind, party, data.access)
        now = clock.now()
        row = await self._r.users.add(
            ExternalUser(
                tenant_id=self._ctx.tenant_id,
                party_id=party.id,
                email=data.email,
                name=data.name,
                kind=data.kind.value,
                language=data.language,
                status=ExternalUserStatus.INVITED.value,
                access_mode=data.access.mode.value,
                invited_by=self._ctx.actor_id,
                invited_at=now,
                invite_expires_at=now + self._ttl,
                version=1,
            )
        )
        await self._r.grants.replace(self._ctx.tenant_id, row.id, grants)
        await self._enqueue_invite(row, 1, now)
        await self._log(
            row,
            AuditAction.CREATE,
            copy.EXTERNAL_USERS["invited"].format(name=row.name, email=row.email),
            "external_user.invited",
            changes={"status": {"from": None, "to": row.status}},
            payload={"grants": len(grants)},
        )
        return await self._fresh(row)

    async def update(
        self, external_user_id: uuid.UUID, data: ExternalUserUpdate, *, expected_version: int
    ) -> ExternalUserRead:
        row = await self._writable(external_user_id, expected_version)
        before = _audit_view(row)
        if data.name is not None:
            row.name = data.name
        if data.language is not None:
            row.language = data.language
        if data.status is not None:
            row.status = status_after(
                ExternalUserStatus(row.status), data.status, signed_in=row.auth_subject is not None
            )
        grants_changed: dict[str, Any] | None = None
        if data.access is not None:
            party = await self._live_party(row.party_id)
            grants = await self._checked_grants(ExternalUserKind(row.kind), party, data.access)
            old = (await self._r.grants.for_users([row.id])).get(row.id, [])
            old_set = {(ExternalGrantSubject(g.subject_type), g.subject_id) for g in old}
            row.access_mode = data.access.mode.value
            if old_set != set(grants):
                grants_changed = {"from": len(old_set), "to": len(grants)}
                # The whole set is replaced in this transaction: all of it or none of it.
                await self._r.grants.replace(self._ctx.tenant_id, row.id, grants)
        changes = changes_between(before, _audit_view(row))
        if grants_changed is not None:
            changes["grants"] = grants_changed
        if not changes:
            return (await self._reads([row]))[0]
        row.version += 1
        await self._log(
            row,
            AuditAction.UPDATE,
            copy.EXTERNAL_USERS["updated"].format(name=row.name),
            "external_user.updated",
            changes=changes,
            payload={"fields": sorted(changes)},
        )
        return await self._fresh(row)

    async def archive(self, external_user_id: uuid.UUID, *, expected_version: int) -> None:
        """Access ends at once: archived and suspended; the grants stay for history and a pending
        invitation is withdrawn."""
        row = await self._writable(external_user_id, expected_version)
        now = clock.now()
        before = _audit_view(row)
        # Never signed in (invited, or suspended before signing in): the invitation may still be
        # open at the provider, so it is withdrawn whatever the status (ADR 0410 §0).
        if row.auth_subject is None:
            await self._withdraw_invitation(row, now)
        row.status = ExternalUserStatus.SUSPENDED.value
        row.archived_at = now
        row.version += 1
        changes = changes_between(before, _audit_view(row))
        changes["archived_at"] = {"from": None, "to": now.isoformat()}
        await self._log(
            row,
            AuditAction.ARCHIVE,
            copy.EXTERNAL_USERS["archived"].format(name=row.name),
            "external_user.archived",
            changes=changes,
        )

    async def resend_invite(
        self, external_user_id: uuid.UUID, *, expected_version: int | None
    ) -> ExternalUserRead:
        """For someone who hasn't signed in yet: the previous invitation is withdrawn, a new one
        sent, and the expiry moved."""
        row = await self._require(external_user_id, lock=True)
        _ensure_live(row)
        # Status before version: a repeat with an old ETag still gets the meaningful 409.
        if row.status != ExternalUserStatus.INVITED.value:
            raise ConflictError(
                copy.EXTERNAL_USERS["not_invited"],
                details={"code": "external_user_not_invited", "status": row.status},
            )
        if expected_version is not None:
            ensure_version(expected_version, row.version)
        now = clock.now()
        previous = await self._withdraw_invitation(row, now)
        before = _audit_view(row)
        row.invite_expires_at = now + self._ttl
        row.version += 1
        await self._enqueue_invite(row, previous + 1, now)
        await self._log(
            row,
            AuditAction.SEND,
            copy.EXTERNAL_USERS["invite_resent"].format(email=row.email),
            "external_user.invited",
            changes=changes_between(before, _audit_view(row)),
            payload={"resent": True},
        )
        return await self._fresh(row)

    # ------------------------------------------------------------ invitations (outbox)

    async def _enqueue_invite(self, row: ExternalUser, n: int, now: datetime) -> None:
        """One application-level invitation (ADR 0450): never an organization invitation, so
        accepting it can't create a membership."""
        await self._r.outbox.enqueue(
            tenant_id=self._ctx.tenant_id,
            kind=AuthOutboxKind.EXTERNAL_INVITE.value,
            payload={
                "email": row.email,
                "external_user_id": str(row.id),
                "redirect_url": self._redirect,
                "expires_in_days": max(1, self._ttl.days),
                "summary": copy.EXTERNAL_USERS["invited"].format(name=row.name, email=row.email),
            },
            idempotency_key=invite_key(row.id, n),
            now=now,
            subject_type=SUBJECT,
            subject_id=row.id,
        )

    async def _withdraw_invitation(self, row: ExternalUser, now: datetime) -> int:
        """Cancel the latest invitation if it hasn't left yet, else revoke it at the provider
        through the outbox. Returns how many invitations the person has had.

        An invitation the dispatcher is sending right now (`dispatching`) can be neither cancelled
        nor revoked yet (no provider id), so the write is refused with 409
        `external_user_invite_sending` and the caller retries once it has been sent (ADR 0410 §0).
        """
        items = await self._r.lookups.invite_items(row.id)
        if not items:
            return 0
        latest = items[0]
        status, provider_id = latest.status, latest.provider_message_id
        if status == OutboxStatus.PENDING.value:
            if await self._r.outbox.cancel(latest.id):
                return len(items)
            # The dispatcher claimed it between our read and the cancel: read it again.
            status, provider_id = await self._r.lookups.outbox_state(latest.id)
        if status == OutboxStatus.DISPATCHING.value:
            raise ConflictError(
                copy.EXTERNAL_USERS["invite_sending"],
                details={"code": "external_user_invite_sending"},
            )
        if status == OutboxStatus.SENT.value and provider_id:
            row.invitation_external_id = provider_id
            revokes = await self._r.lookups.revoke_count(row.id)
            await self._r.outbox.enqueue(
                tenant_id=self._ctx.tenant_id,
                kind=AuthOutboxKind.EXTERNAL_REVOKE.value,
                payload={
                    "external_id": provider_id,
                    "summary": copy.EXTERNAL_USERS["invite_withdrawn"].format(email=row.email),
                },
                idempotency_key=revoke_key(row.id, revokes + 1),
                now=now,
                subject_type=SUBJECT,
                subject_id=row.id,
            )
        # Sent without a provider id (the address already had a sign-in), failed or cancelled:
        # there is nothing at the provider to withdraw.
        return len(items)

    # ------------------------------------------------------------ helpers

    async def _require(self, external_user_id: uuid.UUID, *, lock: bool = False) -> ExternalUser:
        row = await self._r.users.get_one(external_user_id, lock=lock)
        if row is None:
            raise NotFoundError(
                copy.EXTERNAL_USERS["not_found"],
                details={"code": "external_user_not_found"},
                context={"external_user_id": str(external_user_id)},
            )
        return row

    async def _writable(self, external_user_id: uuid.UUID, expected_version: int) -> ExternalUser:
        """Order of answers (ADR 0074): 404, archived (409), then the version (412)."""
        row = await self._require(external_user_id, lock=True)
        _ensure_live(row)
        ensure_version(expected_version, row.version)
        return row

    async def _live_party(self, party_id: uuid.UUID) -> PartyInfo:
        party = await self._r.lookups.live_party(party_id)
        if party is None:
            raise NotFoundError(
                copy.EXTERNAL_USERS["party_not_found"],
                details={"code": "party_not_found"},
                context={"party_id": str(party_id)},
            )
        return party

    async def _checked_grants(
        self, kind: ExternalUserKind, party: PartyInfo, access: ExternalAccess
    ) -> builtins.list[Grant]:
        """Each selected id must be a live record of the party in the kind's role (ADR 0410 §2);
        only a supplier can be given purchase orders."""
        grants = requested_grants(access)
        shipments = [i for s, i in grants if s is ExternalGrantSubject.SHIPMENT]
        orders = [i for s, i in grants if s is ExternalGrantSubject.PURCHASE_ORDER]
        found_shipments = await self._r.lookups.party_shipments(kind.value, party.id, shipments)
        found_orders = (
            await self._r.lookups.supplier_purchase_orders(party.id, orders)
            if kind is ExternalUserKind.SUPPLIER
            else set()
        )
        missing_shipments = [str(i) for i in shipments if i not in found_shipments]
        missing_orders = [str(i) for i in orders if i not in found_orders]
        if missing_shipments or missing_orders:
            raise UnprocessableError(
                copy.EXTERNAL_USERS["access_record_not_found"].format(
                    party=party.name, kind=copy.EXTERNAL_USER_KIND_LABELS[kind.value]
                ),
                details={
                    "code": "access_record_not_found",
                    "shipment_ids": missing_shipments,
                    "purchase_order_ids": missing_orders,
                },
            )
        return grants

    async def _log(
        self,
        row: ExternalUser,
        action: AuditAction,
        summary: str,
        event: str,
        *,
        changes: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        await self._r.users.flush()
        await self._r.audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=row.id,
            summary=summary[:500],
            changes=changes or None,
        )
        # Events reach the workspace activity feed: kind, party and status only, no address.
        await self._r.events.append(
            self._ctx,
            type=event,
            subject_type=SUBJECT,
            subject_id=row.id,
            payload={
                "kind": row.kind,
                "party_id": str(row.party_id),
                "status": row.status,
                **(payload or {}),
            },
        )

    async def _fresh(self, row: ExternalUser) -> ExternalUserRead:
        """The row as stored after a write (server-side timestamps reloaded)."""
        await self._r.users.flush()
        await self._r.users.refresh(row)
        return (await self._reads([row]))[0]

    async def _reads(self, rows: Sequence[ExternalUser]) -> builtins.list[ExternalUserRead]:
        if not rows:
            return []
        parties = await self._r.lookups.parties([r.party_id for r in rows])
        grants = await self._r.grants.for_users([r.id for r in rows])
        names = await self._r.lookups.member_names(
            [r.invited_by for r in rows if r.invited_by is not None]
        )
        out: builtins.list[ExternalUserRead] = []
        for r in rows:
            party = parties.get(r.party_id)
            out.append(
                ExternalUserRead(
                    id=r.id,
                    email=r.email,
                    name=r.name,
                    kind=ExternalUserKind(r.kind),
                    party_id=r.party_id,
                    party_name=party.name if party else "",
                    party_country=party.country if party else "",
                    access=access_read(r.access_mode, grants.get(r.id, [])),
                    language=r.language,
                    status=ExternalUserStatus(r.status),
                    invited_at=r.invited_at,
                    invited_by_name=(names.get(r.invited_by) if r.invited_by is not None else None)
                    or copy.EXTERNAL_USERS["someone"],
                    invite_expires_at=r.invite_expires_at,
                    last_seen_at=r.last_seen_at,
                    pending_uploads=0,
                    version=r.version,
                    archived_at=r.archived_at,
                    created_at=r.created_at,
                    updated_at=r.updated_at,
                )
            )
        return out


def _ensure_live(row: ExternalUser) -> None:
    if row.archived_at is not None:
        raise ConflictError(copy.RECORDS["subject_archived"], details={"code": "subject_archived"})


def _audit_view(row: ExternalUser) -> dict[str, Any]:
    return {
        "name": row.name,
        "language": row.language,
        "status": row.status,
        "access_mode": row.access_mode,
        "invite_expires_at": row.invite_expires_at.isoformat() if row.invite_expires_at else None,
    }
