"""Contact support (ST-02 "Report this", SH-05 "Contact support").

Stores the request in the workspace and queues one internal email to the support inbox through the
outbox (`support.email`, hard rule 4). The email carries what the person typed plus ids (workspace,
member, page, error reference), never record contents. The recipient is the configured inbox, set
at send time by `SupportEmailSender`; nothing from the request picks it.
"""

from __future__ import annotations

import re
import uuid

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.exceptions import NotFoundError
from app.core.record_constants import (
    SUPPORT_EMAIL_KIND,
    SUPPORT_REFERENCE_PREFIX,
    SUPPORT_REQUEST_SUBJECT,
    SUPPORT_USER_AGENT_MAX,
)
from app.core.tenancy import TenantContext
from app.models.support_request import SupportRequest
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.identity import TenantRepository
from app.repositories.reliability import OutboxRepository
from app.repositories.support_request import SupportRequestRepository
from app.schemas.support_request import SupportRequestCreate, SupportRequestRead

_WHITESPACE = re.compile(r"\s+")


def reference_for(request_id: uuid.UUID) -> str:
    """`SUP-` and the first 8 hex digits of the row id, upper case."""
    return f"{SUPPORT_REFERENCE_PREFIX}{request_id.hex[:8].upper()}"


def _one_line(text: str) -> str:
    return _WHITESPACE.sub(" ", text).strip()


class SupportRequestService:
    def __init__(
        self,
        ctx: TenantContext,
        requests: SupportRequestRepository,
        tenants: TenantRepository,
        outbox: OutboxRepository,
        audit: AuditRepository,
        events: EventRepository,
        *,
        member_email: str,
    ) -> None:
        self._ctx = ctx
        self._requests = requests
        self._tenants = tenants
        self._outbox = outbox
        self._audit = audit
        self._events = events
        self._member_email = member_email

    async def create(
        self, data: SupportRequestCreate, *, user_agent: str | None
    ) -> SupportRequestRead:
        tenant = await self._tenants.get(self._ctx.tenant_id)
        if tenant is None:
            raise NotFoundError(copy.SUPPORT["workspace_not_found"])
        request_id = uuid.uuid4()
        row = await self._requests.add(
            SupportRequest(
                id=request_id,
                tenant_id=self._ctx.tenant_id,
                reference=reference_for(request_id),
                kind=data.kind.value,
                message=data.message,
                error_reference=data.error_reference,
                page=data.page,
                user_agent=(user_agent or "")[:SUPPORT_USER_AGENT_MAX] or None,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._requests.flush()
        await self._requests.refresh(row)
        none = copy.SUPPORT["none_given"]
        kind_label = copy.SUPPORT[f"kind_labels_{row.kind}"]
        await self._outbox.enqueue(
            tenant_id=self._ctx.tenant_id,
            kind=SUPPORT_EMAIL_KIND,
            payload={
                "subject": copy.SUPPORT["email_subject"].format(
                    reference=row.reference, kind=kind_label, workspace=_one_line(tenant.name)
                )[:200],
                "body_text": copy.SUPPORT["email_body"].format(
                    reference=row.reference,
                    kind=kind_label,
                    workspace=tenant.name,
                    tenant_id=tenant.id,
                    email=self._member_email,
                    user_id=self._ctx.actor_id,
                    page=row.page or none,
                    error_reference=row.error_reference or none,
                    message=row.message,
                ),
                "reply_to": self._member_email,
                "summary": copy.SUPPORT["email_summary"].format(reference=row.reference),
            },
            idempotency_key=f"support-request:{row.id}",
            now=clock.now(),
            subject_type=SUPPORT_REQUEST_SUBJECT,
            subject_id=row.id,
        )
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUPPORT_REQUEST_SUBJECT,
            subject_id=row.id,
            summary=copy.SUPPORT["audit_summary"].format(reference=row.reference),
            changes={"kind": row.kind, "page": row.page, "error_reference": row.error_reference},
        )
        await self._events.append(
            self._ctx,
            type="support_request.created",
            subject_type=SUPPORT_REQUEST_SUBJECT,
            subject_id=row.id,
            payload={"reference": row.reference, "kind": row.kind},
        )
        return SupportRequestRead.model_validate(row)
