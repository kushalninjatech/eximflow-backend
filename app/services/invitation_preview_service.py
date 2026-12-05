"""The public invitation preview (#61, ACC-03): which workspace invited the person, as what role, by
whom, and whether the invitation is still good, before they sign in or up.

No token: the invitation's UUID in the link Clerk emails (`<INVITATION_REDIRECT_URL>/<id>`) is the
only key. The workspace is found through `invitation_tenant` (a SECURITY DEFINER lookup that
returns a tenant id and nothing else, the webhook pattern); the invitation is then read in that
tenant's own RLS transaction. The answer carries only display data: no tenant id, no slug, the
address masked.

An unknown or malformed id, or one from a deleted workspace, is one 404 `invitation_not_found`,
and each takes the same path (the lookup, then a tenant transaction) so the timing tells nothing
either. Reads only: nothing is audited; each preview is logged with the invitation id (never the
address).
"""

from __future__ import annotations

import uuid
from datetime import datetime

from app.core import clock, copy
from app.core.access_constants import OPEN_INVITATION_STATUSES, InvitationStatus
from app.core.constants import ActorType, OutboxStatus, Role, TenantStatus
from app.core.exceptions import NotFoundError
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, system_session, tenant_session
from app.repositories.invitation_preview import InvitationPreviewRepository
from app.schemas.invitation_preview import InvitationPreview, InvitationPreviewStatus

log = get_logger("invitation_preview")

NOT_FOUND_CODE = "invitation_not_found"
# Looked up when the id is malformed or unknown, so every miss takes the same path. No invitation
# and no tenant has the nil UUID.
_NIL = uuid.UUID(int=0)


def not_found() -> NotFoundError:
    return NotFoundError(copy.ACCESS["invitation_not_found"], details={"code": NOT_FOUND_CODE})


def parse_id(raw: str) -> uuid.UUID | None:
    """The canonical UUID in the link, or None for anything else."""
    if len(raw) > 64:
        return None
    try:
        return uuid.UUID(raw)
    except ValueError:
        return None


def mask_email(address: str) -> str:
    """`nina@harbourlane.example` -> `n***@h***.example`: the first letter of the mailbox and of
    the domain, and the top-level domain; nothing else."""
    local, at, domain = address.strip().lower().rpartition("@")
    if not at or not local or not domain:
        return "***"
    host, dot, tld = domain.rpartition(".")
    masked_domain = f"{host[:1]}***.{tld}" if dot and host and tld else f"{domain[:1]}***"
    return f"{local[:1]}***@{masked_domain}"


def workspace_initial(name: str) -> str:
    """The first letter or digit of the workspace's name, upper-cased, for its avatar."""
    first = next((c for c in name if c.isalnum()), "?")
    return first.upper()[:1]


def first_name(full_name: str | None) -> str | None:
    parts = (full_name or "").split()
    return parts[0] if parts else None


def preview_status(
    stored: str, outbox_status: str | None, expires_at: datetime, now: datetime
) -> InvitationPreviewStatus:
    """What the invitee sees. An open invitation (waiting or sent) is `pending` until it expires;
    one the auth provider refused, or closed as lapsed, is `expired` (ask for a new one)."""
    status = InvitationStatus(stored)
    if status is InvitationStatus.ACCEPTED:
        return "accepted"
    if status is InvitationStatus.REVOKED:
        return "revoked"
    if status not in OPEN_INVITATION_STATUSES:
        return "expired"  # expired, or failed
    if outbox_status == OutboxStatus.FAILED.value or expires_at <= now:
        return "expired"
    return "pending"


class InvitationPreviewService:
    def __init__(self, sessions: SessionMaker) -> None:
        self._sessions = sessions

    async def preview(self, raw_id: str) -> InvitationPreview:
        invitation_id = parse_id(raw_id)
        async with system_session(self._sessions) as db:
            tenant_id = await InvitationPreviewRepository(db).tenant_for(invitation_id or _NIL)
        ctx = TenantContext(tenant_id=tenant_id or _NIL, actor_type=ActorType.SYSTEM)
        async with tenant_session(ctx, self._sessions) as db:
            row = await InvitationPreviewRepository(db).load(invitation_id or _NIL)
        if (
            invitation_id is None
            or tenant_id is None
            or row is None
            or row.tenant.status == TenantStatus.DELETED.value
        ):
            log.info("invitation_preview_not_found", invitation_id=invitation_id)
            raise not_found()
        invitation, tenant = row.invitation, row.tenant
        role = Role(invitation.role)
        status = preview_status(
            invitation.status,
            row.outbox_item.status if row.outbox_item is not None else None,
            invitation.expires_at,
            clock.now(),
        )
        log.info("invitation_preview", invitation_id=invitation.id, status=status)
        return InvitationPreview(
            workspace_name=tenant.name,
            workspace_initial=workspace_initial(tenant.name),
            workspace_country=tenant.country,
            role=role,
            role_label=copy.ROLE_LABELS[role.value],
            invited_by=first_name(row.inviter.full_name if row.inviter is not None else None),
            email_masked=mask_email(invitation.email),
            status=status,
            expires_at=invitation.expires_at,
        )
