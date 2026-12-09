"""The correction note to the customs broker (CUS-03, #702).

A person returned the broker's checklist with corrections; this drafts the note that tells the
broker what to fix. It is a message, so it only ever becomes an approval (ADR 0213): nothing
reaches the broker until it is approved, and then the outbox sends it. The body is a fixed
template filled from the corrections; their `found` values may come from an outside file, so they
are quoted data (body and scanner excerpts only), never part of anything a model reads as an
instruction.
"""

from __future__ import annotations

import uuid
from typing import Any

from app.core import copy
from app.core.approval_constants import ActionType, ApprovalRoute, AutomationKey, RouteReason
from app.core.constants import AuditAction, Channel
from app.core.customs_constants import ChecklistStatus
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.approval import ApprovalRepository
from app.repositories.customs import (
    CustomsChecklistRepository,
    CustomsJobRepository,
    CustomsLookupRepository,
)
from app.repositories.entity import LegalEntityRepository
from app.repositories.identity import TenantRepository
from app.repositories.party import ContactRepository
from app.schemas.approval import ProposalCreate, Reasoning
from app.schemas.customs import CorrectionNoteIn, CorrectionNoteRead
from app.services.approval_service import ApprovalService
from app.services.payments_support import message_contact

SUBJECT = "shipment"
MAX_BODY = 20_000
# ApprovalService._excerpts also caps the total excerpt characters it keeps for the scanner.
MAX_EXCERPTS = 5
MAX_EXCERPT_CHARS = 4000


class CustomsCorrectionNoteService:
    def __init__(
        self,
        ctx: TenantContext,
        jobs: CustomsJobRepository,
        checklists: CustomsChecklistRepository,
        lookup: CustomsLookupRepository,
        contacts: ContactRepository,
        tenants: TenantRepository,
        entities: LegalEntityRepository,
        approval_rows: ApprovalRepository,
        approvals: ApprovalService,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._jobs = jobs
        self._checklists = checklists
        self._lookup = lookup
        self._contacts = contacts
        self._tenants = tenants
        self._entities = entities
        self._approval_rows = approval_rows
        self._approvals = approvals
        self._audit = audit
        self._events = events

    async def draft(
        self, shipment_id: uuid.UUID, version_no: int, data: CorrectionNoteIn
    ) -> CorrectionNoteRead:
        c = copy.CUSTOMS
        shipment = await self._lookup.shipment(shipment_id)
        if shipment is None:
            raise NotFoundError(
                copy.SHIPMENT["not_found"], context={"shipment_id": str(shipment_id)}
            )
        job = await self._jobs.for_shipment(shipment.id, lock=True)
        checklist = (
            await self._checklists.by_version(job.id, version_no) if job is not None else None
        )
        if job is None or checklist is None:
            raise NotFoundError(c["checklist_not_found"])
        if checklist.status != ChecklistStatus.RETURNED.value:
            raise ConflictError(
                c["checklist_not_returned"],
                details={"code": "checklist_not_returned", "status": checklist.status},
            )
        dedupe_key = f"customs_checklist:{checklist.id}:corrections"
        existing = await self._approval_rows.by_dedupe_key(dedupe_key)
        if (
            existing is not None
            and existing.recipient_party_id is not None
            and existing.channel is not None
        ):
            # A repeat call answers the same approval, whatever the new request body says.
            return CorrectionNoteRead(
                approval_id=existing.id,
                route=ApprovalRoute(existing.route),
                route_reason=RouteReason(existing.route_reason),
                status=existing.status,
                recipient_party_id=existing.recipient_party_id,
                channel=Channel(existing.channel),
                created=False,
            )
        if job.broker_id is None:
            raise UnprocessableError(c["broker_missing"], details={"code": "broker_missing"})
        broker = await self._lookup.party(job.broker_id)
        target = message_contact(await self._contacts.for_party(job.broker_id))
        if broker is None or broker.archived_at is not None or target is None:
            raise UnprocessableError(
                c["broker_contact_missing"], details={"code": "broker_contact_missing"}
            )
        contact, channel = target

        corrections: list[dict[str, Any]] = list(checklist.corrections)
        company = await self._company(shipment.entity_id)
        body = _body(
            contact.name,
            shipment.ref,
            version_no,
            corrections,
            data.note,
            company,
        )
        if len(body) > MAX_BODY:
            raise UnprocessableError(
                c["correction_note_too_long"], details={"code": "correction_note_too_long"}
            )
        outcome = await self._approvals.propose(
            ProposalCreate(
                automation=AutomationKey.DOCUMENT_CHECK,
                action_type=ActionType.REQUEST_AMENDMENT,
                summary=_summary(shipment.ref, version_no),
                subject_type=SUBJECT,
                subject_id=shipment.id,
                channel=channel,
                recipient_party_id=broker.id,
                recipient_contact_ids=[contact.id],
                payload={
                    "subject": _summary(shipment.ref, version_no),
                    "body": body,
                    "attachments": [str(checklist.document_id)],
                },
                reasoning=Reasoning(
                    trigger=c["correction_note_trigger"].format(
                        version=version_no, count=len(corrections)
                    ),
                    reasoning=c["correction_note_reasoning"],
                    if_approved=c["correction_note_if_approved"].format(
                        broker=broker.legal_name, channel=channel.value
                    ),
                ),
                dedupe_key=dedupe_key,
                inbound_excerpts=_excerpts(corrections),
            )
        )
        await self._record(
            shipment.id,
            shipment.ref,
            checklist.id,
            version_no,
            len(corrections),
            outcome.approval.id,
        )
        return CorrectionNoteRead(
            approval_id=outcome.approval.id,
            route=outcome.route,
            route_reason=outcome.route_reason,
            status=outcome.approval.status.value,
            recipient_party_id=broker.id,
            channel=channel,
            created=True,
        )

    async def _company(self, entity_id: uuid.UUID | None) -> str:
        """The sign-off: the shipment's legal entity (ADR 0130), else the workspace name."""
        entity = await self._entities.get_live(entity_id) if entity_id is not None else None
        if entity is not None:
            return entity.legal_name
        tenant = await self._tenants.get(self._ctx.tenant_id)
        return tenant.name if tenant else ""

    async def _record(
        self,
        shipment_id: uuid.UUID,
        ref: str,
        checklist_id: uuid.UUID,
        version_no: int,
        count: int,
        approval_id: uuid.UUID,
    ) -> None:
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=shipment_id,
            summary=copy.CUSTOMS["correction_note_audit"].format(ref=ref, version=version_no)[:500],
        )
        await self._events.append(
            self._ctx,
            type="customs_checklist.correction_drafted",
            subject_type=SUBJECT,
            subject_id=shipment_id,
            payload={
                "ref": ref,
                "checklist_id": str(checklist_id),
                "version_no": version_no,
                "approval_id": str(approval_id),
                "corrections": count,
            },
        )


def _summary(ref: str, version_no: int) -> str:
    return copy.CUSTOMS["correction_note_summary"].format(version=version_no, ref=ref)[:300]


def _body(
    name: str,
    ref: str,
    version_no: int,
    corrections: list[dict[str, Any]],
    closing: str | None,
    company: str,
) -> str:
    c = copy.CUSTOMS
    lines = [
        c["correction_note_greeting"].format(name=name),
        "",
        c["correction_note_intro"].format(version=version_no, ref=ref),
        "",
    ]
    for n, item in enumerate(corrections, start=1):
        line = c["correction_note_line"].format(
            n=n,
            field=item.get("field", ""),
            found=item.get("found") or c["correction_note_blank"],
            expected=item.get("expected") or c["correction_note_see_note"],
        )
        if item.get("note"):
            line += f" {item['note']}"
        lines.append(line)
    if closing:
        lines += ["", closing]
    lines += ["", c["correction_note_signoff"], company]
    return "\n".join(lines)


def _excerpts(corrections: list[dict[str, Any]]) -> list[str]:
    found = [str(item["found"])[:MAX_EXCERPT_CHARS] for item in corrections if item.get("found")]
    return found[:MAX_EXCERPTS]
