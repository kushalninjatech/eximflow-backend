"""The customs broker's job on a shipment and the review of their checklist (ADR 0098; CUS-02/03).

The job is a singleton under the shipment: `get` answers an empty job (version 0) until the first
`put`, which sends `If-Match: W/"0"`. Checklist versions are documents; only the latest version is
decided, once. Everything is recorded on the shipment's history (`subject_type = shipment`), where
the panel lives. Nothing is sent to the broker from here (the composer does that, by a person).
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from decimal import Decimal
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction, PartyRole
from app.core.customs_constants import (
    CHECKLIST_DOCUMENT_TYPE,
    ChecklistDecision,
    ChecklistStatus,
    CustomsDeclarationStatus,
)
from app.core.diff import changes_between
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.http import ensure_version
from app.core.shipment_constants import TERMINAL_STATUSES
from app.core.tenancy import TenantContext
from app.models.customs import CustomsChecklist, CustomsJob, CustomsJobCharge
from app.packs.customs import declaration_type
from app.packs.registry import get_pack
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.customs import (
    CustomsChecklistRepository,
    CustomsDeclarationRepository,
    CustomsJobChargeRepository,
    CustomsJobRepository,
    CustomsLookupRepository,
    ShipmentFacts,
)
from app.schemas.customs import (
    ChargeRead,
    ChecklistDecisionIn,
    ChecklistRead,
    CustomsJobRead,
    CustomsJobUpdate,
    DeclarationSummary,
    DocumentSentRead,
    MoneyTotal,
)
from app.schemas.document import DocumentUploadMeta, UploadedFile
from app.services.document_service import DocumentService

SUBJECT = "shipment"


class CustomsJobService:
    def __init__(
        self,
        ctx: TenantContext,
        jobs: CustomsJobRepository,
        charges: CustomsJobChargeRepository,
        checklists: CustomsChecklistRepository,
        declarations: CustomsDeclarationRepository,
        lookup: CustomsLookupRepository,
        documents: DocumentService,
        audit: AuditRepository,
        events: EventRepository,
        *,
        costs_visible: bool = True,
    ) -> None:
        self._ctx = ctx
        # Broker charges are what we pay (ADR 0025): hidden by the caller's field policy (0145).
        self._costs_visible = costs_visible
        self._jobs = jobs
        self._charges = charges
        self._checklists = checklists
        self._declarations = declarations
        self._lookup = lookup
        self._documents = documents
        self._audit = audit
        self._events = events

    # ---------------------------------------------------------------- the job

    async def get(self, shipment_id: uuid.UUID) -> CustomsJobRead:
        shipment = await self._shipment(shipment_id)
        return await self._read(shipment, await self._jobs.for_shipment(shipment.id))

    async def put(
        self, shipment_id: uuid.UUID, data: CustomsJobUpdate, *, expected_version: int
    ) -> CustomsJobRead:
        shipment = await self._shipment(shipment_id, write=True)
        job = await self._jobs.for_shipment(shipment.id, lock=True)
        ensure_version(expected_version, job.version if job is not None else 0)
        await self._check_broker(data.broker_id)
        if data.charges and not self._costs_visible:
            raise PermissionDeniedError(
                copy.PLATFORM_ACCESS["cost_write_hidden"], details={"code": "costs_hidden"}
            )
        names = await self._lookup.documents([d.document_id for d in data.documents_sent])
        missing = [str(d.document_id) for d in data.documents_sent if d.document_id not in names]
        if missing:
            raise UnprocessableError(
                copy.CUSTOMS["document_not_found"],
                details={"code": "document_not_found", "document_ids": missing},
            )
        before = await self._snapshot(job) if job is not None else None
        sent = [d.model_dump(mode="json") for d in data.documents_sent]
        if job is None:
            job = await self._jobs.add(
                CustomsJob(
                    tenant_id=self._ctx.tenant_id,
                    shipment_id=shipment.id,
                    broker_id=data.broker_id,
                    broker_job_ref=data.broker_job_ref,
                    documents_sent=sent,
                    notes=data.notes,
                    created_by=self._ctx.actor_id,
                    updated_by=self._ctx.actor_id,
                )
            )
        else:
            job.broker_id = data.broker_id
            job.broker_job_ref = data.broker_job_ref
            job.documents_sent = sent
            job.notes = data.notes
            job.version += 1
            job.updated_by = self._ctx.actor_id
        if self._costs_visible:
            # Only a caller who sees the charges replaces them; for others they stay as they are.
            await self._replace_charges(job.id, data)
        await self._jobs.flush()
        await self._jobs.refresh(job)
        after = await self._snapshot(job)
        changes = changes_between(before or {}, after, fields=after.keys())
        created = before is None
        if created or changes:
            await self._log(
                shipment,
                AuditAction.CREATE if created else AuditAction.UPDATE,
                copy.CUSTOMS["job_saved"].format(ref=shipment.ref),
                "customs_job.updated",
                changes=changes or None,
                payload={"job_id": str(job.id), "created": created},
            )
        return await self._read(shipment, job)

    async def _replace_charges(self, job_id: uuid.UUID, data: CustomsJobUpdate) -> None:
        await self._charges.replace(
            job_id,
            [
                CustomsJobCharge(
                    tenant_id=self._ctx.tenant_id,
                    job_id=job_id,
                    position=n,
                    description=c.description,
                    currency=c.currency,
                    amount=c.amount,
                    tax_amount=c.tax_amount,
                    invoice_ref=c.invoice_ref,
                )
                for n, c in enumerate(data.charges, start=1)
            ],
        )

    # ---------------------------------------------------------------- checklists

    async def add_checklist(
        self,
        shipment_id: uuid.UUID,
        *,
        file: UploadedFile | None,
        document_id: uuid.UUID | None,
        note: str | None,
    ) -> ChecklistRead:
        """A new version of the broker's checklist: an uploaded file, or a document we hold."""
        if (file is None) == (document_id is None):
            raise UnprocessableError(
                copy.CUSTOMS["checklist_source"], details={"code": "checklist_source"}
            )
        shipment = await self._shipment(shipment_id, write=True)
        job = await self._ensure_job(shipment)
        if file is not None:
            stored = await self._documents.upload(
                DocumentUploadMeta(
                    document_type_code=CHECKLIST_DOCUMENT_TYPE, shipment_id=shipment.id
                ),
                file,
                renderable_only=True,
            )
            doc_id = stored.document.id
        else:
            assert document_id is not None
            if not await self._lookup.documents([document_id]):
                raise UnprocessableError(
                    copy.CUSTOMS["document_not_found"],
                    details={"code": "document_not_found", "document_ids": [str(document_id)]},
                )
            doc_id = document_id
        versions = await self._checklists.for_job(job.id)
        same = next((c for c in versions if c.document_id == doc_id), None)
        if same is not None:
            raise ConflictError(
                copy.CUSTOMS["checklist_duplicate"].format(version=same.version_no),
                details={"code": "checklist_duplicate", "version_no": same.version_no},
            )
        superseded: list[int] = []
        for previous in versions:
            if previous.status == ChecklistStatus.PENDING.value:
                previous.status = ChecklistStatus.SUPERSEDED.value
                previous.updated_by = self._ctx.actor_id
                superseded.append(previous.version_no)
        number = max((c.version_no for c in versions), default=0) + 1
        checklist = await self._checklists.add(
            CustomsChecklist(
                tenant_id=self._ctx.tenant_id,
                job_id=job.id,
                version_no=number,
                document_id=doc_id,
                note=note,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._log(
            shipment,
            AuditAction.CREATE,
            copy.CUSTOMS["checklist_added"].format(ref=shipment.ref, version=number),
            "customs_checklist.added",
            payload={
                "checklist_id": str(checklist.id),
                "version_no": number,
                "document_id": str(doc_id),
                "superseded": superseded,
            },
        )
        return await self._checklist_read(checklist)

    async def decide(
        self, shipment_id: uuid.UUID, version_no: int, data: ChecklistDecisionIn
    ) -> ChecklistRead:
        shipment = await self._shipment(shipment_id, write=True)
        job = await self._jobs.for_shipment(shipment.id, lock=True)
        checklist = (
            await self._checklists.by_version(job.id, version_no) if job is not None else None
        )
        if job is None or checklist is None:
            raise NotFoundError(copy.CUSTOMS["checklist_not_found"])
        if checklist.status in (ChecklistStatus.APPROVED.value, ChecklistStatus.RETURNED.value):
            raise ConflictError(
                copy.CUSTOMS["checklist_decided"],
                details={"code": "checklist_decided", "status": checklist.status},
            )
        latest = await self._checklists.latest(job.id)
        if latest is None or latest.id != checklist.id:
            raise ConflictError(
                copy.CUSTOMS["checklist_not_latest"],
                details={
                    "code": "checklist_not_latest",
                    "latest_version_no": latest.version_no if latest else None,
                },
            )
        approve = data.decision is ChecklistDecision.APPROVE
        if approve:
            # --- #647 a compared checklist waits for every blocking difference to be settled.
            open_ids = await self._checklists.open_blocking_findings(checklist.id)
            if open_ids:
                raise ConflictError(
                    copy.CUSTOMS["checklist_blocking_differences"].format(count=len(open_ids)),
                    details={
                        "code": "checklist_blocking_differences",
                        "count": len(open_ids),
                        "finding_ids": [str(i) for i in open_ids],
                    },
                )
        checklist.status = (ChecklistStatus.APPROVED if approve else ChecklistStatus.RETURNED).value
        checklist.corrections = [c.model_dump(mode="json") for c in data.corrections]
        checklist.decided_by = self._ctx.actor_id
        checklist.decided_at = clock.now()
        checklist.decision_note = data.note
        checklist.updated_by = self._ctx.actor_id
        await self._checklists.flush()
        template = "checklist_approved" if approve else "checklist_returned"
        await self._log(
            shipment,
            AuditAction.APPROVE if approve else AuditAction.REJECT,
            copy.CUSTOMS[template].format(
                ref=shipment.ref, version=version_no, count=len(data.corrections)
            ),
            f"customs_checklist.{'approved' if approve else 'returned'}",
            changes={"checklist.status": {"from": "pending", "to": checklist.status}},
            payload={
                "checklist_id": str(checklist.id),
                "version_no": version_no,
                "corrections": len(data.corrections),
            },
        )
        return await self._checklist_read(checklist)

    # ---------------------------------------------------------------- helpers

    async def _shipment(self, shipment_id: uuid.UUID, *, write: bool = False) -> ShipmentFacts:
        shipment = await self._lookup.shipment(shipment_id)
        if shipment is None:
            raise NotFoundError(
                copy.SHIPMENT["not_found"], context={"shipment_id": str(shipment_id)}
            )
        if write and shipment.status in {s.value for s in TERMINAL_STATUSES}:
            raise ConflictError(copy.SHIPMENT["closed"], details={"code": "shipment_closed"})
        return shipment

    async def _ensure_job(self, shipment: ShipmentFacts) -> CustomsJob:
        job = await self._jobs.for_shipment(shipment.id, lock=True)
        if job is not None:
            return job
        job = await self._jobs.add(
            CustomsJob(
                tenant_id=self._ctx.tenant_id,
                shipment_id=shipment.id,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._log(
            shipment,
            AuditAction.CREATE,
            copy.CUSTOMS["job_saved"].format(ref=shipment.ref),
            "customs_job.updated",
            payload={"job_id": str(job.id), "created": True},
        )
        return job

    async def _check_broker(self, broker_id: uuid.UUID | None) -> None:
        if broker_id is None:
            return
        party = await self._lookup.party(broker_id)
        if party is None or party.archived_at is not None:
            raise UnprocessableError(
                copy.CUSTOMS["broker_not_found"], details={"code": "broker_not_found"}
            )
        if PartyRole.CUSTOMS_BROKER.value not in party.roles:
            raise UnprocessableError(copy.CUSTOMS["broker_role"], details={"code": "broker_role"})

    async def _snapshot(self, job: CustomsJob) -> dict[str, Any]:
        charges = await self._charges.for_job(job.id)
        return {
            "broker_id": str(job.broker_id) if job.broker_id else None,
            "broker_job_ref": job.broker_job_ref,
            "documents_sent": list(job.documents_sent),
            "charges": [
                {
                    "description": c.description,
                    "currency": c.currency,
                    "amount": format(c.amount, "f"),
                    "tax_amount": format(c.tax_amount, "f") if c.tax_amount is not None else None,
                    "invoice_ref": c.invoice_ref,
                }
                for c in charges
            ],
            "notes": job.notes,
        }

    async def _read(self, shipment: ShipmentFacts, job: CustomsJob | None) -> CustomsJobRead:
        declarations = await self._declarations.for_shipment(shipment.id)
        summaries = [
            DeclarationSummary(
                id=d.id,
                type_code=d.type_code,
                type_name=_type_name(d.country, d.type_code),
                number=d.number,
                declaration_date=d.declaration_date,
                status=CustomsDeclarationStatus(d.status),
                cleared_on=d.cleared_on,
                exited_on=d.exited_on,
            )
            for d in declarations
        ]
        if job is None:
            return CustomsJobRead(
                id=None,
                shipment_id=shipment.id,
                exists=False,
                broker_id=None,
                broker_name=None,
                broker_job_ref=None,
                documents_sent=[],
                charges=[],
                charge_totals=[],
                notes=None,
                checklists=[],
                checklist_status=None,
                declarations=summaries,
                version=0,
                created_at=None,
                updated_at=None,
            )
        charges = await self._charges.for_job(job.id)
        checklists = await self._checklists.for_job(job.id)
        doc_ids = [uuid.UUID(str(d["document_id"])) for d in job.documents_sent]
        names = await self._lookup.documents([*doc_ids, *(c.document_id for c in checklists)])
        broker = await self._lookup.party_names([job.broker_id] if job.broker_id else [])
        totals: dict[str, list[Decimal]] = defaultdict(lambda: [Decimal(0), Decimal(0)])
        for c in charges:
            totals[c.currency][0] += c.amount
            totals[c.currency][1] += c.tax_amount or Decimal(0)
        reads = [_checklist(c, names.get(c.document_id)) for c in checklists]
        return CustomsJobRead(
            id=job.id,
            shipment_id=shipment.id,
            exists=True,
            broker_id=job.broker_id,
            broker_name=broker.get(job.broker_id) if job.broker_id else None,
            broker_job_ref=job.broker_job_ref,
            documents_sent=[
                DocumentSentRead(
                    document_id=doc_id,
                    file_name=names.get(doc_id),
                    sent_on=d["sent_on"],
                    via=d["via"],
                    note=d.get("note"),
                )
                for doc_id, d in zip(doc_ids, job.documents_sent, strict=True)
            ],
            charges=[ChargeRead.model_validate(c) for c in charges] if self._costs_visible else [],
            charge_totals=[
                MoneyTotal(currency=cur, amount=v[0], tax_amount=v[1])
                for cur, v in sorted(totals.items())
            ]
            if self._costs_visible
            else [],
            costs_visible=self._costs_visible,
            notes=job.notes,
            checklists=reads,
            checklist_status=reads[-1].status if reads else None,
            declarations=summaries,
            version=job.version,
            created_at=job.created_at,
            updated_at=job.updated_at,
        )

    async def _checklist_read(self, checklist: CustomsChecklist) -> ChecklistRead:
        await self._checklists.refresh(checklist)
        names = await self._lookup.documents([checklist.document_id])
        return _checklist(checklist, names.get(checklist.document_id))

    async def _log(
        self,
        shipment: ShipmentFacts,
        action: AuditAction,
        summary: str,
        event: str,
        *,
        changes: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        await self._audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=shipment.id,
            summary=summary[:500],
            changes=changes,
        )
        await self._events.append(
            self._ctx,
            type=event,
            subject_type=SUBJECT,
            subject_id=shipment.id,
            payload={"ref": shipment.ref, **(payload or {})},
        )


def _checklist(c: CustomsChecklist, file_name: str | None) -> ChecklistRead:
    read = ChecklistRead.model_validate(c)
    return read.model_copy(update={"file_name": file_name})


def _type_name(country: str, type_code: str) -> str:
    dtype = declaration_type(get_pack(country), type_code)
    return dtype.name if dtype is not None else type_code
