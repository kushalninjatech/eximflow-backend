"""Members, invitations, roles and approval limits (SET-06/07/08, ONB-03; ADR 0077).

Invitations and member removals reach the auth provider only through the outbox (hard rule 4):
this service writes the row and the outbox item in the request transaction; the dispatcher calls
the provider. Accepting an invitation creates the membership through the provider's webhook
(`ClerkSyncService`), which takes the invited role from here (`accept_invitation`).
"""

from __future__ import annotations

import builtins
import uuid
from datetime import datetime, timedelta
from decimal import Decimal

from app.core import clock, copy
from app.core.access_constants import (
    OPEN_INVITATION_STATUSES,
    AuthOutboxKind,
    InvitationStatus,
)
from app.core.access_policy import AccessPolicy, FieldClass, SensitiveResource
from app.core.constants import AuditAction, MembershipStatus, OutboxStatus, Role
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, PermissionDeniedError
from app.core.http import ensure_version
from app.core.permissions import ROLE_ORDER, permissions_for
from app.core.tenancy import TenantContext
from app.models.company import ApprovalLimitSettings
from app.models.invitation import Invitation
from app.models.membership import Membership
from app.models.outbox import OutboxItem
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.company import ApprovalLimitSettingsRepository
from app.repositories.identity import AuthIdentityRepository, TenantRepository
from app.repositories.invitation import InvitationRepository
from app.repositories.membership import MembershipRepository
from app.repositories.platform_access import ApiKeyRepository
from app.repositories.reliability import OutboxRepository
from app.repositories.usage_limits import UsageLimitRepository
from app.schemas.access import (
    ApprovalLimitsRead,
    ApprovalLimitsUpdate,
    InvitationCreate,
    InvitationRead,
    MoneyThresholdRead,
    PermissionRead,
    RoleLimitRead,
    RoleRead,
)
from app.schemas.auth import CurrentUser
from app.schemas.pagination import Page
from app.services.usage_limit_gate import check_seat_available

INVITATION = "invitation"
MEMBERSHIP = "membership"
LIMITS = "approval_limit_settings"


class AccessService:
    def __init__(
        self,
        ctx: TenantContext,
        *,
        invitations: InvitationRepository,
        memberships: MembershipRepository,
        tenants: TenantRepository,
        identities: AuthIdentityRepository,
        outbox: OutboxRepository,
        limits: ApprovalLimitSettingsRepository,
        audit: AuditRepository,
        events: EventRepository,
        auth_provider: str,
        invitation_ttl: timedelta = timedelta(days=7),
        redirect_url: str | None = None,
        api_keys: ApiKeyRepository | None = None,
        usage_limits: UsageLimitRepository | None = None,
    ) -> None:
        # The seat limit (#717): unset (tests, tools) = never checked.
        self._usage_limits = usage_limits
        # A removed member's API keys are revoked with them (ADR 0146).
        self._api_keys = api_keys
        self._ctx = ctx
        self._invitations = invitations
        self._memberships = memberships
        self._tenants = tenants
        self._identities = identities
        self._outbox = outbox
        self._limits = limits
        self._audit = audit
        self._events = events
        self._provider = auth_provider
        self._ttl = invitation_ttl
        self._redirect = redirect_url

    # ================================================================ invitations

    async def list_invitations(
        self,
        *,
        statuses: builtins.list[InvitationStatus] | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[InvitationRead]:
        now = clock.now()
        rows, next_cursor = await self._invitations.search(
            statuses=statuses, now=now, cursor=cursor, limit=limit
        )
        items = await self._invitations.outbox_items(
            [r.outbox_item_id for r in rows if r.outbox_item_id is not None]
        )
        return Page(
            items=[
                _invitation_read(r, items.get(r.outbox_item_id) if r.outbox_item_id else None, now)
                for r in rows
            ],
            next_cursor=next_cursor,
        )

    async def invite(self, current: CurrentUser, data: InvitationCreate) -> InvitationRead:
        if data.role is Role.OWNER and current.role is not Role.OWNER:
            raise PermissionDeniedError(copy.ACCESS["owner_invite_owner_only"])
        tenant = await self._tenants.get(self._ctx.tenant_id)
        if tenant is None or not tenant.external_org_id:
            raise ConflictError(copy.ACCESS["not_linked"], details={"code": "not_linked"})
        if await self._memberships.active_by_email(data.email) is not None:
            raise ConflictError(
                copy.ACCESS["already_member"].format(email=data.email),
                details={"code": "already_member"},
            )
        now = clock.now()
        await self._close_lapsed_invitation(data.email, now)
        if self._usage_limits is not None:
            await check_seat_available(
                self._ctx,
                self._usage_limits,
                self._events,
                taken=sum((await self._memberships.count_by_role()).values())
                + await self._invitations.count_open(now),
            )
        invitation = await self._invitations.add(
            Invitation(
                tenant_id=self._ctx.tenant_id,
                email=data.email,
                role=data.role.value,
                status=InvitationStatus.PENDING.value,
                expires_at=now + self._ttl,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        inviter = await self._identities.subject_for_user(current.user_id, self._provider)
        item = await self._outbox.enqueue(
            tenant_id=self._ctx.tenant_id,
            kind=AuthOutboxKind.INVITE.value,
            payload={
                "org_external_id": tenant.external_org_id,
                "email": data.email,
                "invitation_id": str(invitation.id),
                "inviter_subject": inviter,
                "redirect_url": invitation_link(self._redirect, invitation.id),
                "expires_in_days": max(1, self._ttl.days),
                "summary": copy.ACCESS["invited"].format(
                    email=data.email, role=copy.ROLE_LABELS[data.role.value]
                ),
            },
            idempotency_key=f"invitation:{invitation.id}",
            now=now,
            subject_type=INVITATION,
            subject_id=invitation.id,
        )
        invitation.outbox_item_id = item.id
        await self._invitations.flush()
        summary = copy.ACCESS["invited"].format(
            email=data.email, role=copy.ROLE_LABELS[data.role.value]
        )
        await self._log(
            AuditAction.CREATE,
            invitation.id,
            summary,
            "invitation.created",
            {
                "role": data.role.value,
            },
        )
        return _invitation_read(invitation, item, now)

    async def _close_lapsed_invitation(self, email: str, now: datetime) -> None:
        """One open invitation per address: refuse while it is live; one that expired or could
        not be delivered is closed (its shown status stored) so the address can be invited
        again (a "resend")."""
        existing = await self._invitations.open_for_email(email, lock=True)
        if existing is None:
            return
        item = (
            await self._outbox.get(existing.outbox_item_id)
            if existing.outbox_item_id is not None
            else None
        )
        shown = _status(existing, item, now)
        if shown in OPEN_INVITATION_STATUSES:
            raise ConflictError(
                copy.ACCESS["invitation_open"].format(email=email),
                details={"code": "invitation_open"},
            )
        existing.status = shown.value
        existing.updated_by = self._ctx.actor_id
        await self._invitations.flush()
        await self._log(
            AuditAction.UPDATE,
            existing.id,
            copy.ACCESS["invitation_lapsed"].format(email=existing.email, status=shown.value),
            f"invitation.{shown.value}",
            {"status": shown.value},
        )

    async def revoke(self, invitation_id: uuid.UUID) -> InvitationRead:
        invitation = await self._invitations.get_locked(invitation_id)
        if invitation is None:
            raise NotFoundError(copy.ACCESS["invitation_not_found"])
        now = clock.now()
        item = (
            await self._outbox.get(invitation.outbox_item_id)
            if invitation.outbox_item_id is not None
            else None
        )
        shown = _status(invitation, item, now)
        if shown not in OPEN_INVITATION_STATUSES:
            raise ConflictError(
                copy.ACCESS["invitation_closed"].format(status=shown.value),
                details={"status": shown.value},
            )
        if item is not None and not await self._outbox.cancel(item.id):
            # Already handed to the provider: revoke it there too (through the outbox).
            external = invitation.external_id or item.provider_message_id
            tenant = await self._tenants.get(self._ctx.tenant_id)
            if external and tenant is not None and tenant.external_org_id:
                requester = (
                    await self._identities.subject_for_user(self._ctx.actor_id, self._provider)
                    if self._ctx.actor_id
                    else None
                )
                await self._outbox.enqueue(
                    tenant_id=self._ctx.tenant_id,
                    kind=AuthOutboxKind.REVOKE.value,
                    payload={
                        "org_external_id": tenant.external_org_id,
                        "external_id": external,
                        "requesting_subject": requester,
                        "summary": copy.ACCESS["invitation_revoked"].format(email=invitation.email),
                    },
                    idempotency_key=f"invitation-revoke:{invitation.id}",
                    now=now,
                    subject_type=INVITATION,
                    subject_id=invitation.id,
                )
        invitation.status = InvitationStatus.REVOKED.value
        invitation.revoked_at = now
        invitation.revoked_by = self._ctx.actor_id
        invitation.updated_by = self._ctx.actor_id
        await self._invitations.flush()
        await self._log(
            AuditAction.DELETE,
            invitation.id,
            copy.ACCESS["invitation_revoked"].format(email=invitation.email),
            "invitation.revoked",
            {},
        )
        return _invitation_read(invitation, await self._outbox.get(item.id) if item else None, now)

    # ================================================================ members

    async def remove_member(self, current: CurrentUser, membership_id: uuid.UUID) -> None:
        """Turn the member's access off here at once, then remove them from the provider's
        organization (outbox). Never the last owner."""
        found = await self._memberships.with_user(membership_id)
        if found is None:
            raise NotFoundError(copy.ACCESS["member_not_found"])
        membership, user = found
        await self._memberships.get_locked(membership.id)
        if membership.id == current.membership_id:
            raise ConflictError(copy.ACCESS["remove_self"], details={"code": "remove_self"})
        if membership.role == Role.OWNER.value and current.role is not Role.OWNER:
            raise PermissionDeniedError(copy.ACCESS["remove_owner_owner_only"])
        if membership.status == MembershipStatus.DISABLED.value:
            return
        if membership.role == Role.OWNER.value and await self._memberships.count_owners() <= 1:
            raise ConflictError(copy.ACCESS["last_owner"], details={"code": "last_owner"})
        membership.status = MembershipStatus.DISABLED.value
        membership.updated_by = self._ctx.actor_id
        await self._memberships.flush()
        if self._api_keys is not None:
            revoked = await self._api_keys.revoke_for_member(
                membership.id, now=clock.now(), by=self._ctx.actor_id
            )
            if revoked:
                await self._audit.record(
                    self._ctx,
                    action=AuditAction.UPDATE,
                    subject_type=MEMBERSHIP,
                    subject_id=membership.id,
                    summary=copy.PLATFORM_ACCESS["member_keys_revoked"].format(
                        count=revoked, name=user.full_name
                    ),
                )
        tenant = await self._tenants.get(self._ctx.tenant_id)
        subject = await self._identities.subject_for_user(user.id, self._provider)
        summary = copy.ACCESS["member_removed"].format(name=user.full_name)
        if tenant is not None and tenant.external_org_id and subject:
            await self._outbox.enqueue(
                tenant_id=self._ctx.tenant_id,
                kind=AuthOutboxKind.REMOVE_MEMBER.value,
                payload={
                    "org_external_id": tenant.external_org_id,
                    "user_subject": subject,
                    "summary": summary,
                },
                idempotency_key=f"membership-remove:{membership.id}:{clock.now().isoformat()}",
                now=clock.now(),
                subject_type=MEMBERSHIP,
                subject_id=membership.id,
            )
        await self._audit.record(
            self._ctx,
            action=AuditAction.DELETE,
            subject_type=MEMBERSHIP,
            subject_id=membership.id,
            summary=summary,
            changes={"status": {"from": "active", "to": "disabled"}},
        )
        await self._events.append(
            self._ctx,
            type="membership.removed",
            subject_type=MEMBERSHIP,
            subject_id=membership.id,
            payload={"user_id": str(user.id), "role": membership.role},
        )

    # ================================================================ roles

    async def roles(self) -> builtins.list[RoleRead]:
        counts = await self._memberships.count_by_role()
        return [
            RoleRead(
                role=role,
                label=copy.ROLE_LABELS[role.value],
                description=copy.ROLE_DESCRIPTIONS[role.value],
                permissions=[
                    PermissionRead(key=p, label=copy.PERMISSION_LABELS[p.value])
                    for p in sorted(permissions_for(role), key=lambda p: p.value)
                ],
                sees_full_bank_details=AccessPolicy.for_role(role).sees(
                    FieldClass.BANK, SensitiveResource.BANK_ACCOUNT
                ),
                member_count=counts.get(role.value, 0),
            )
            for role in ROLE_ORDER
        ]

    # ================================================================ approval limits

    async def approval_limits(self) -> ApprovalLimitsRead:
        return _limits_read(await self._limits.current())

    async def set_approval_limits(
        self, data: ApprovalLimitsUpdate, *, expected_version: int
    ) -> ApprovalLimitsRead:
        row = await self._limits.current(lock=True)
        ensure_version(expected_version, row.version if row is not None else 0)
        before = _limits_read(row).model_dump(mode="json")
        values = {
            "role_limits": [
                {"role": r.role.value, "amount": format(r.amount, "f"), "currency": r.currency}
                for r in data.role_limits
            ],
            "margin_floor_pct": data.margin_floor_pct,
            "payment_threshold_amount": (
                data.payment_threshold.amount if data.payment_threshold else None
            ),
            "payment_threshold_currency": (
                data.payment_threshold.currency if data.payment_threshold else None
            ),
        }
        if row is None:
            row = await self._limits.add(
                ApprovalLimitSettings(
                    tenant_id=self._ctx.tenant_id,
                    created_by=self._ctx.actor_id,
                    updated_by=self._ctx.actor_id,
                    version=1,
                    **values,
                )
            )
        else:
            for field, value in values.items():
                setattr(row, field, value)
            row.version += 1
            row.updated_by = self._ctx.actor_id
            await self._limits.flush()
        await self._limits.refresh(row)
        read = _limits_read(row)
        diff = changes_between(before, read.model_dump(mode="json"))
        diff.pop("version", None)
        diff.pop("updated_at", None)
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=LIMITS,
            subject_id=row.id,
            summary=copy.ACCESS["limits_updated"],
            changes=diff,
        )
        await self._events.append(
            self._ctx,
            type="settings.approval_limits_updated",
            subject_type=LIMITS,
            subject_id=row.id,
            payload={"fields": sorted(diff)},
        )
        return read

    # ================================================================ helpers

    async def _log(
        self,
        action: AuditAction,
        invitation_id: uuid.UUID,
        summary: str,
        event: str,
        payload: dict[str, str],
    ) -> None:
        await self._audit.record(
            self._ctx,
            action=action,
            subject_type=INVITATION,
            subject_id=invitation_id,
            summary=summary,
        )
        await self._events.append(
            self._ctx,
            type=event,
            subject_type=INVITATION,
            subject_id=invitation_id,
            payload=payload,
        )


# ---------------------------------------------------------------- acceptance (webhook path)


async def accept_invitation(
    ctx: TenantContext,
    invitations: InvitationRepository,
    *,
    email: str,
    now: datetime,
) -> tuple[Role, MembershipStatus, Invitation | None]:
    """The role and status a member joining through the auth provider gets: the role of their
    open invitation (which is marked accepted by the caller once the membership exists), viewer
    without one, and no access when their latest invitation was revoked (ADR 0077)."""
    open_invitation = await invitations.open_for_email(email, lock=True)
    if open_invitation is not None and open_invitation.expires_at > now:
        return Role(open_invitation.role), MembershipStatus.ACTIVE, open_invitation
    latest = await invitations.latest_for_email(email)
    if latest is not None and latest.status == InvitationStatus.REVOKED.value:
        return Role.VIEWER, MembershipStatus.DISABLED, None
    return Role.VIEWER, MembershipStatus.ACTIVE, None


def mark_accepted(invitation: Invitation, membership: Membership, now: datetime) -> None:
    invitation.status = InvitationStatus.ACCEPTED.value
    invitation.accepted_at = now
    invitation.membership_id = membership.id


# ---------------------------------------------------------------- reads


def invitation_link(base: str | None, invitation_id: uuid.UUID) -> str | None:
    """Where the auth provider's email sends the invitee: the accept-invitation page for this
    invitation (`<INVITATION_REDIRECT_URL>/<invitation id>`, ACC-03); the provider adds its own
    ticket parameter. None when no redirect URL is configured (the provider's default)."""
    if not base:
        return None
    return f"{base.rstrip('/')}/{invitation_id}"


def _status(invitation: Invitation, item: OutboxItem | None, now: datetime) -> InvitationStatus:
    status = InvitationStatus(invitation.status)
    if status not in OPEN_INVITATION_STATUSES:
        return status
    if item is not None and item.status == OutboxStatus.FAILED.value:
        return InvitationStatus.FAILED
    if invitation.expires_at <= now:
        return InvitationStatus.EXPIRED
    if item is not None and item.status == OutboxStatus.SENT.value:
        return InvitationStatus.SENT
    return status


def _invitation_read(
    invitation: Invitation, item: OutboxItem | None, now: datetime
) -> InvitationRead:
    status = _status(invitation, item, now)
    return InvitationRead(
        id=invitation.id,
        email=invitation.email,
        role=Role(invitation.role),
        status=status,
        expires_at=invitation.expires_at,
        invited_by=invitation.created_by,
        created_at=invitation.created_at,
        accepted_at=invitation.accepted_at,
        revoked_at=invitation.revoked_at,
        delivery_error=(
            item.last_error if item is not None and status is InvitationStatus.FAILED else None
        ),
    )


def _limits_read(row: ApprovalLimitSettings | None) -> ApprovalLimitsRead:
    if row is None:
        return ApprovalLimitsRead(
            role_limits=[],
            margin_floor_pct=None,
            payment_threshold=None,
            version=0,
            updated_at=None,
        )
    threshold = (
        MoneyThresholdRead(
            amount=row.payment_threshold_amount, currency=row.payment_threshold_currency
        )
        if row.payment_threshold_amount is not None and row.payment_threshold_currency
        else None
    )
    return ApprovalLimitsRead(
        role_limits=[
            RoleLimitRead(
                role=Role(str(r["role"])),
                amount=Decimal(str(r["amount"])),
                currency=str(r["currency"]),
            )
            for r in row.role_limits
        ],
        margin_floor_pct=row.margin_floor_pct,
        payment_threshold=threshold,
        version=row.version,
        updated_at=row.updated_at,
    )
