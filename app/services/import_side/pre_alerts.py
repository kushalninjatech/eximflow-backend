"""Supplier pre-alerts on import shipments (#86, BM-90, ADR 0283).

The importer records the supplier's pre-alert by hand. The row itself is a child record written
here (with its audit entry and event); the shipment's ETD/ETA and the follow-up tasks for missing
documents go through `ShipmentCoordinator.apply` (ADR 0002), as `ScheduleUpdated` and `TaskAdded`.
The newest non-archived pre-alert is the current one: only it moves the shipment's dates.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction, TradeDirection
from app.core.copy.pre_alerts import PRE_ALERT_EVENTS, PRE_ALERTS
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.tenancy import TenantContext
from app.models.import_side import ShipmentPreAlert
from app.models.shipment import Shipment
from app.repositories.document import DocumentTypeRepository
from app.repositories.import_side import ShipmentPreAlertRepository
from app.repositories.shipment import ShipmentRepositories
from app.schemas.import_side import PreAlertDocument, PreAlertRead
from app.schemas.pre_alerts import PreAlertCreated, PreAlertInput, PreAlertList, PreAlertUpdate
from app.schemas.shipment import TaskCreate
from app.services.shipments.coordinator import ShipmentCoordinator
from app.services.shipments.proposals import ScheduleUpdated, TaskAdded

SUBJECT = "shipment_pre_alert"
_EDITABLE = (
    "received_at",
    "from_party_id",
    "transport_doc_no",
    "etd",
    "eta",
    "vessel_or_flight",
    "notes",
)


def _lower_first(name: str) -> str:
    """ "Packing List" reads as "packing list" in a sentence; acronyms such as "CMR" keep theirs."""
    return " ".join(w if len(w) > 1 and w.isupper() else w.lower() for w in name.split(" "))


class PreAlertService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: ShipmentRepositories,
        pre_alerts: ShipmentPreAlertRepository,
        document_types: DocumentTypeRepository,
        coordinator: ShipmentCoordinator,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._rows = pre_alerts
        self._types = document_types
        self._coordinator = coordinator

    # ---------------------------------------------------------------- reads

    async def list_pre_alerts(self, shipment_id: uuid.UUID) -> PreAlertList:
        await self._shipment(shipment_id)
        rows = await self._rows.list_for_shipment(shipment_id)
        return PreAlertList(items=[PreAlertRead.model_validate(r) for r in rows])

    # ---------------------------------------------------------------- writes

    async def create(self, shipment_id: uuid.UUID, data: PreAlertInput) -> PreAlertCreated:
        shipment = await self._shipment(shipment_id)
        if shipment.trade_direction != TradeDirection.IMPORT:
            raise ConflictError(PRE_ALERTS["not_import"], details={"code": "pre_alert_not_import"})
        await self._check(data.documents, data.from_party_id)
        row = await self._rows.add(
            ShipmentPreAlert(
                tenant_id=self._ctx.tenant_id,
                shipment_id=shipment_id,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                documents=[d.model_dump(mode="json") for d in data.documents],
                **data.model_dump(exclude={"documents"}),
            )
        )
        await self._rows.flush()
        await self._apply_dates(shipment, row)
        tasks = await self._follow_up(shipment, row)
        await self._record(shipment, row, AuditAction.CREATE, "recorded")
        await self._rows.refresh(row)
        return PreAlertCreated.model_validate(
            {**PreAlertRead.model_validate(row).model_dump(), "tasks_created": tasks}
        )

    async def update(
        self, shipment_id: uuid.UUID, pre_alert_id: uuid.UUID, data: PreAlertUpdate
    ) -> PreAlertRead:
        shipment = await self._shipment(shipment_id)
        row = await self._pre_alert(shipment_id, pre_alert_id)
        sent = data.model_fields_set
        merged_etd = data.etd if "etd" in sent else row.etd
        merged_eta = data.eta if "eta" in sent else row.eta
        if merged_etd is not None and merged_eta is not None and merged_eta < merged_etd:
            raise UnprocessableError(PRE_ALERTS["dates"], details={"code": "pre_alert_dates"})
        if data.documents is not None or "from_party_id" in sent:
            await self._check(data.documents or [], data.from_party_id)
        changes: dict[str, Any] = {}
        for name in _EDITABLE:
            if name in sent and getattr(row, name) != getattr(data, name):
                changes[name] = {
                    "from": _json(getattr(row, name)),
                    "to": _json(getattr(data, name)),
                }
                setattr(row, name, getattr(data, name))
        if data.documents is not None:
            new_docs = [d.model_dump(mode="json") for d in data.documents]
            if new_docs != row.documents:
                changes["documents"] = {
                    "from": [d["document_type"] for d in row.documents],
                    "to": [d["document_type"] for d in new_docs],
                }
                row.documents = new_docs
        if changes:
            row.updated_by = self._ctx.actor_id
            await self._rows.flush()
            if changes.keys() & {"etd", "eta", "received_at"}:
                await self._apply_dates(shipment, row)
            await self._follow_up(shipment, row)
            await self._record(shipment, row, AuditAction.UPDATE, "updated", changes=changes)
        await self._rows.refresh(row)
        return PreAlertRead.model_validate(row)

    async def archive(self, shipment_id: uuid.UUID, pre_alert_id: uuid.UUID) -> None:
        shipment = await self._shipment(shipment_id)
        row = await self._pre_alert(shipment_id, pre_alert_id)
        row.archived_at = clock.now()
        row.updated_by = self._ctx.actor_id
        await self._rows.flush()
        await self._record(shipment, row, AuditAction.ARCHIVE, "archived")

    # ---------------------------------------------------------------- helpers

    async def _shipment(self, shipment_id: uuid.UUID) -> Shipment:
        shipment = await self._r.shipments.get_live(shipment_id)
        if shipment is None:
            raise NotFoundError(
                copy.SHIPMENT["not_found"], context={"shipment_id": str(shipment_id)}
            )
        return shipment

    async def _pre_alert(self, shipment_id: uuid.UUID, pre_alert_id: uuid.UUID) -> ShipmentPreAlert:
        row = await self._rows.get(pre_alert_id)
        if row is None or row.shipment_id != shipment_id or row.archived_at is not None:
            raise NotFoundError(
                PRE_ALERTS["not_found"], context={"pre_alert_id": str(pre_alert_id)}
            )
        return row

    async def _check(self, documents: list[PreAlertDocument], party_id: uuid.UUID | None) -> None:
        for doc in documents:
            known = await self._types.get_by_code(doc.document_type)
            if known is None or not known.is_active:
                raise UnprocessableError(
                    PRE_ALERTS["unknown_document_type"].format(code=doc.document_type),
                    details={"code": "unknown_document_type", "document_type": doc.document_type},
                )
        if party_id is not None and await self._r.parties.get_live(party_id) is None:
            raise UnprocessableError(
                PRE_ALERTS["unknown_supplier"], details={"code": "pre_alert_unknown_supplier"}
            )

    async def _apply_dates(self, shipment: Shipment, row: ShipmentPreAlert) -> None:
        """The current pre-alert's ETD/ETA become the shipment's, through the coordinator."""
        if row.etd is None and row.eta is None:
            return
        current = await self._rows.list_for_shipment(shipment.id)
        if not current or current[0].id != row.id:
            return
        etd = row.etd if row.etd is not None else shipment.etd
        eta = row.eta if row.eta is not None else shipment.eta
        if etd is not None and eta is not None and eta < etd:
            raise UnprocessableError(PRE_ALERTS["dates"], details={"code": "pre_alert_dates"})
        await self._coordinator.apply(shipment.id, ScheduleUpdated(etd=row.etd, eta=row.eta))

    async def _follow_up(self, shipment: Shipment, row: ShipmentPreAlert) -> list[uuid.UUID]:
        """One task per document the pre-alert announced but we don't have; none twice."""
        missing = [d["document_type"] for d in row.documents if not d.get("received")]
        if not missing:
            return []
        supplier = PRE_ALERTS["task_supplier"]
        if row.from_party_id is not None:
            party = await self._r.parties.get_live(row.from_party_id)
            if party is not None:
                supplier = party.display_name or party.legal_name
        created: list[uuid.UUID] = []
        for code in missing:
            doc_type = await self._types.get_by_code(code)
            title = PRE_ALERTS["task_title"].format(
                document=_lower_first(doc_type.name if doc_type else code), supplier=supplier
            )
            result = await self._coordinator.apply(
                shipment.id,
                TaskAdded(
                    task=TaskCreate(title=title[:300]),
                    dedupe_key=f"pre_alert:{shipment.id}:{code}",
                ),
            )
            if result.changed and result.subject_id is not None:
                created.append(result.subject_id)
        return created

    async def _record(
        self,
        shipment: Shipment,
        row: ShipmentPreAlert,
        action: AuditAction,
        what: str,
        *,
        changes: dict[str, Any] | None = None,
    ) -> None:
        await self._r.audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=row.id,
            summary=PRE_ALERTS[f"summary_{what}"].format(ref=shipment.ref),
            changes=changes,
        )
        event = f"shipment.pre_alert.{what}"
        await self._r.events.append(
            self._ctx,
            type=event,
            subject_type=SUBJECT,
            subject_id=row.id,
            payload={
                "label": PRE_ALERT_EVENTS[event],
                "ref": shipment.ref,
                "shipment_id": str(shipment.id),
                "documents": len(row.documents),
            },
        )


def _json(value: object) -> object:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    return value
