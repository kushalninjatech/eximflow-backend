"""Share links: read-only, expiring links to a shipment for outside people (SHP-21, ADR 0391).

A member with `trade:write` creates a link to a shipment, or to a chosen set of its documents, for
someone with no account (a CHA, a forwarder, a buyer). The token is `shl_<key_id>.<secret>`
(`app.core.share_tokens`): it is returned once, on create, with its URL `{WEB_APP_URL}/s/{token}`;
the database keeps only its SHA-256, its public key id and its last four characters. Nothing here
logs the token: logs carry the link id and the token hint only. The public page is #222.

Rules (ADR 0391):
- Expiry is required, in the future and at most 90 days ahead (422 `expiry_out_of_range`).
- A document set names at least one document (422 `document_set_empty`), every one a live
  document of the shipment (422 `documents_not_on_shipment`); a whole-shipment link names none.
- Archived or cancelled shipments can't get new links (409 `shipment_not_shareable`).
- Commercial values are shared only by someone who can see them (403
  `share_commercial_not_allowed`).
- Commercial values or downloads need a person who can approve (`approvals:decide`). The approval
  service has no way to propose a person's own internal request (its proposals name an
  automation), so a member without `approvals:decide` is refused (403
  `share_link_needs_approver`) instead of creating a link pending approval: option C of the
  orchestrator's amendment on #214. `approved`/`approval_id` exist so a later approval path can
  hold a link at `pending_approval` without a migration.
- Revoking is immediate and permanent; revoking again changes nothing (no second audit row).
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from typing import Any

from app.core import clock, copy
from app.core.access_policy import AccessPolicy, FieldClass, SensitiveResource, field_visible
from app.core.constants import AuditAction
from app.core.diff import changes_between
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnauthorizedError,
    UnprocessableError,
)
from app.core.logging import get_logger
from app.core.permissions import Permission
from app.core.share_tokens import (
    MAX_LIFETIME,
    ShareLinkStatus,
    ShareSubjectType,
    generate,
    status_of,
)
from app.core.shipment_constants import ShipmentStatus
from app.core.tenancy import TenantContext
from app.models.share_link import ShareLink
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.share_link import ShareLinkRepository
from app.schemas.pagination import Page
from app.schemas.share_links import ShareLinkCreate, ShareLinkCreated, ShareLinkRead
from app.services.invoice_tax.send_gate import EInvoiceSendGate

SUBJECT = "share_link"
log = get_logger("share_links")


def share_url(web_app_url: str, token: str) -> str:
    return f"{web_app_url.rstrip('/')}/s/{token}"


def may_share_commercial(policy: AccessPolicy) -> bool:
    """Commercial values on a shared shipment are document values: the sharer must see costs on
    documents (finance, trade writers, and no custom rule hiding them)."""
    return field_visible(policy, FieldClass.COST, SensitiveResource.DOCUMENT)


class ShareLinkService:
    def __init__(
        self,
        ctx: TenantContext,
        links: ShareLinkRepository,
        audit: AuditRepository,
        events: EventRepository,
        *,
        permissions: frozenset[Permission],
        policy: AccessPolicy | None = None,
        web_app_url: str,
        send_gate: EInvoiceSendGate | None = None,
    ) -> None:
        self._ctx = ctx
        self._links = links
        self._audit = audit
        self._events = events
        self._permissions = permissions
        self._policy = policy if policy is not None else AccessPolicy.build(permissions)
        self._web_app_url = web_app_url
        # The e-invoice send gate (#496) defaults to one on the repository's own session.
        self._send_gate = send_gate

    @property
    def _user(self) -> uuid.UUID:
        if self._ctx.actor_id is None:  # pragma: no cover - requests always carry a user
            raise UnauthorizedError("Sign in to continue.")
        return self._ctx.actor_id

    # ---------------------------------------------------------------- reads

    async def list(
        self,
        *,
        shipment_id: uuid.UUID | None = None,
        status: ShareLinkStatus | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[ShareLinkRead]:
        rows, next_cursor = await self._links.search(
            now=clock.now(), shipment_id=shipment_id, status=status, cursor=cursor, limit=limit
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def get(self, share_link_id: uuid.UUID) -> ShareLinkRead:
        link = await self._links.get_visible(share_link_id)
        if link is None:
            raise _not_found()
        [read] = await self._reads([link])
        return read

    async def replay(self, share_link_id: uuid.UUID) -> ShareLinkCreated:
        """A create retried with the same `Idempotency-Key`. The token was shown once and only
        its hash is kept, so it can't be shown again: 409 with the link's id (revoke it and
        create a new one)."""
        raise ConflictError(
            copy.SHARE_LINKS["token_shown_once"],
            details={"code": "share_token_shown_once", "share_link_id": str(share_link_id)},
        )

    # ---------------------------------------------------------------- writes

    async def create(self, data: ShareLinkCreate) -> ShareLinkCreated:
        now = clock.now()
        if data.expires_at <= now or data.expires_at > now + MAX_LIFETIME:
            raise UnprocessableError(
                copy.SHARE_LINKS["expiry_out_of_range"].format(days=MAX_LIFETIME.days),
                details={"code": "expiry_out_of_range", "max_days": MAX_LIFETIME.days},
            )
        document_ids = list(dict.fromkeys(data.document_ids))
        if data.subject_type is ShareSubjectType.DOCUMENT_SET and not document_ids:
            raise UnprocessableError(
                copy.SHARE_LINKS["document_set_empty"], details={"code": "document_set_empty"}
            )
        if data.subject_type is ShareSubjectType.SHIPMENT and document_ids:
            raise UnprocessableError(
                copy.SHARE_LINKS["document_ids_not_allowed"],
                details={"code": "document_ids_not_allowed"},
            )
        if data.show_commercial and not may_share_commercial(self._policy):
            raise PermissionDeniedError(
                copy.SHARE_LINKS["share_commercial_not_allowed"],
                details={"code": "share_commercial_not_allowed"},
            )
        if (data.show_commercial or data.allow_download) and (
            Permission.APPROVALS_DECIDE not in self._permissions
        ):
            raise PermissionDeniedError(
                copy.SHARE_LINKS["share_link_needs_approver"],
                details={"code": "share_link_needs_approver"},
            )

        shipment = await self._links.shipment(data.shipment_id)
        if shipment is None:
            raise NotFoundError(
                copy.SHARE_LINKS["shipment_not_found"], details={"code": "shipment_not_found"}
            )
        state = (
            "archived"
            if shipment.archived_at is not None
            else "cancelled"
            if shipment.status == ShipmentStatus.CANCELLED.value
            else None
        )
        if state is not None:
            raise ConflictError(
                copy.SHARE_LINKS["shipment_not_shareable"].format(
                    state=copy.SHARE_LINKS[f"state_{state}"]
                ),
                details={"code": "shipment_not_shareable", "state": state},
            )
        if document_ids:
            found = await self._links.documents_on_shipment(shipment.id, document_ids)
            missing = [d for d in document_ids if d not in found]
            if missing:
                raise UnprocessableError(
                    copy.SHARE_LINKS["documents_not_on_shipment"],
                    details={
                        "code": "documents_not_on_shipment",
                        "document_ids": [str(d) for d in missing],
                    },
                )

        # An invoice in scope of e-invoicing is shared only with its reference (#496, ADR 0453):
        # after every check above, before the token exists.
        gate = self._send_gate or EInvoiceSendGate(self._links.db)
        if document_ids:
            await gate.require_documents(document_ids)
        else:
            await gate.require_shipment(shipment.id)

        token = generate()
        link = await self._links.add(
            ShareLink(
                tenant_id=self._ctx.tenant_id,
                created_by=self._user,
                updated_by=self._user,
                key_id=token.key_id,
                secret_hash=token.secret_hash,
                token_hint=token.hint,
                subject_type=data.subject_type.value,
                shipment_id=shipment.id,
                document_ids=document_ids,
                recipient_name=data.recipient_name,
                recipient_email=data.recipient_email,
                show_commercial=data.show_commercial,
                allow_download=data.allow_download,
                note=data.note,
                expires_at=data.expires_at,
                approved=True,
                view_count=0,
            )
        )
        await self._links.refresh(link)
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=link.id,
            summary=copy.SHARE_LINKS["audit_created"].format(
                shipment_ref=shipment.ref, recipient_name=link.recipient_name, hint=link.token_hint
            ),
            changes=changes_between({}, _fields(link)),
        )
        await self._events.append(
            self._ctx,
            type="share_link.created",
            subject_type=SUBJECT,
            subject_id=link.id,
            payload={
                "shipment_id": str(link.shipment_id),
                "recipient_name": link.recipient_name,
                "token_hint": link.token_hint,
                "subject_type": link.subject_type,
                "show_commercial": link.show_commercial,
                "allow_download": link.allow_download,
                "expires_at": link.expires_at.isoformat(),
            },
        )
        log.info("share_link_created", share_link_id=str(link.id), token_hint=link.token_hint)
        [read] = await self._reads([link])
        return ShareLinkCreated(
            **read.model_dump(), token=token.token, url=share_url(self._web_app_url, token.token)
        )

    async def revoke(self, share_link_id: uuid.UUID) -> None:
        """Immediate and permanent. A link already revoked stays as it is (no new audit row)."""
        link = await self._links.get_visible(share_link_id, lock=True)
        if link is None:
            raise _not_found()
        if link.revoked_at is not None:
            return
        now = clock.now()
        link.revoked_at = now
        link.revoked_by = self._user
        link.updated_by = self._user
        await self._links.flush()
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=link.id,
            summary=copy.SHARE_LINKS["audit_revoked"].format(
                recipient_name=link.recipient_name, hint=link.token_hint
            ),
            changes={
                "revoked_at": {"from": None, "to": now.isoformat()},
                "revoked_by": {"from": None, "to": str(self._user)},
            },
        )
        await self._events.append(
            self._ctx,
            type="share_link.revoked",
            subject_type=SUBJECT,
            subject_id=link.id,
            payload={
                "shipment_id": str(link.shipment_id),
                "recipient_name": link.recipient_name,
                "token_hint": link.token_hint,
            },
        )
        log.info("share_link_revoked", share_link_id=str(link.id), token_hint=link.token_hint)

    # ---------------------------------------------------------------- helpers

    async def _reads(self, links: Sequence[ShareLink]) -> builtins.list[ShareLinkRead]:
        refs = await self._links.shipment_refs([link.shipment_id for link in links])
        people = {link.created_by for link in links} | {link.revoked_by for link in links}
        names = await self._links.user_names([p for p in people if p is not None])
        now = clock.now()
        former = copy.SHARE_LINKS["former_member"]
        return [
            ShareLinkRead(
                id=link.id,
                subject_type=ShareSubjectType(link.subject_type),
                shipment_id=link.shipment_id,
                shipment_ref=refs.get(link.shipment_id, ""),
                document_ids=list(link.document_ids),
                recipient_name=link.recipient_name,
                recipient_email=link.recipient_email,
                show_commercial=link.show_commercial,
                allow_download=link.allow_download,
                note=link.note,
                expires_at=link.expires_at,
                status=status_of(
                    revoked_at=link.revoked_at,
                    approved=link.approved,
                    expires_at=link.expires_at,
                    now=now,
                ),
                token_hint=link.token_hint,
                created_by_name=(names.get(link.created_by, former) if link.created_by else former),
                created_at=link.created_at,
                revoked_at=link.revoked_at,
                revoked_by_name=(
                    names.get(link.revoked_by, former) if link.revoked_by is not None else None
                ),
                last_viewed_at=link.last_viewed_at,
                view_count=link.view_count,
            )
            for link in links
        ]


def _not_found() -> NotFoundError:
    return NotFoundError(copy.SHARE_LINKS["not_found"], details={"code": "share_link_not_found"})


def _fields(link: ShareLink) -> dict[str, Any]:
    """What a link's history shows (never the hash or the token)."""
    return {
        "subject_type": link.subject_type,
        "shipment_id": str(link.shipment_id),
        "document_ids": [str(d) for d in link.document_ids],
        "recipient_name": link.recipient_name,
        "recipient_email": link.recipient_email,
        "show_commercial": link.show_commercial,
        "allow_download": link.allow_download,
        "note": link.note,
        "expires_at": link.expires_at.isoformat(),
        "token_hint": link.token_hint,
    }
