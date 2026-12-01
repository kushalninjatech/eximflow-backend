"""Transport documents of a shipment (SHP-14, ADR 0090): bills of lading, air waybills and
consignment notes from draft to release. Every write is a shipment proposal; the status is a fact
the documents track reads (the requirement's status, `released`)."""

from __future__ import annotations

import builtins
import uuid

from app.core import copy
from app.core.exceptions import NotFoundError
from app.models.shipment_execution import TransportDocument
from app.repositories.shipment import ShipmentRepositories
from app.schemas.shipment_execution import (
    TransportDocumentCreate,
    TransportDocumentIssue,
    TransportDocumentRead,
    TransportDocumentRelease,
    TransportDocumentUpdate,
)
from app.services.shipments.coordinator import ApplyResult, ShipmentCoordinator
from app.services.shipments.proposals import (
    ShipmentProposal,
    TransportDocumentDraftApproved,
    TransportDocumentIssued,
    TransportDocumentRecorded,
    TransportDocumentReleased,
    TransportDocumentUpdated,
)

type Versioned[T] = tuple[T, int]


def read(row: TransportDocument) -> TransportDocumentRead:
    out = TransportDocumentRead.model_validate(row)
    return out.model_copy(
        update={
            "document_type_name": copy.DOCUMENT_TYPES.get(
                row.document_type_code, row.document_type_code
            ),
            "status_label": copy.TRANSPORT_DOCUMENT_STATUS_LABELS[row.status],
        }
    )


class TransportDocumentService:
    def __init__(self, repos: ShipmentRepositories, coordinator: ShipmentCoordinator) -> None:
        self._r = repos
        self._coordinator = coordinator

    async def list(self, shipment_id: uuid.UUID) -> builtins.list[TransportDocumentRead]:
        await self._shipment(shipment_id)
        return [read(r) for r in await self._r.transport_documents.for_shipment(shipment_id)]

    async def get(
        self, shipment_id: uuid.UUID, transport_document_id: uuid.UUID
    ) -> TransportDocumentRead:
        await self._shipment(shipment_id)
        row = await self._r.transport_documents.get_for_shipment(shipment_id, transport_document_id)
        if row is None:
            raise NotFoundError(copy.EXECUTION["transport_document_not_found"])
        return read(row)

    async def record(
        self, shipment_id: uuid.UUID, data: TransportDocumentCreate, *, expected_version: int | None
    ) -> Versioned[TransportDocumentRead]:
        return await self._write(
            shipment_id, TransportDocumentRecorded(document=data), expected_version
        )

    async def update(
        self,
        shipment_id: uuid.UUID,
        transport_document_id: uuid.UUID,
        data: TransportDocumentUpdate,
        *,
        expected_version: int | None,
    ) -> Versioned[TransportDocumentRead]:
        return await self._write(
            shipment_id,
            TransportDocumentUpdated(transport_document_id=transport_document_id, changes=data),
            expected_version,
        )

    async def approve_draft(
        self,
        shipment_id: uuid.UUID,
        transport_document_id: uuid.UUID,
        *,
        expected_version: int | None,
    ) -> Versioned[TransportDocumentRead]:
        return await self._write(
            shipment_id,
            TransportDocumentDraftApproved(transport_document_id=transport_document_id),
            expected_version,
        )

    async def issue(
        self,
        shipment_id: uuid.UUID,
        transport_document_id: uuid.UUID,
        data: TransportDocumentIssue,
        *,
        expected_version: int | None,
    ) -> Versioned[TransportDocumentRead]:
        return await self._write(
            shipment_id,
            TransportDocumentIssued(transport_document_id=transport_document_id, issue=data),
            expected_version,
        )

    async def release(
        self,
        shipment_id: uuid.UUID,
        transport_document_id: uuid.UUID,
        data: TransportDocumentRelease,
        *,
        expected_version: int | None,
    ) -> Versioned[TransportDocumentRead]:
        return await self._write(
            shipment_id,
            TransportDocumentReleased(transport_document_id=transport_document_id, release=data),
            expected_version,
        )

    async def _write(
        self, shipment_id: uuid.UUID, proposal: ShipmentProposal, expected_version: int | None
    ) -> Versioned[TransportDocumentRead]:
        result: ApplyResult = await self._coordinator.apply(
            shipment_id, proposal, expected_version=expected_version
        )
        assert result.subject_id is not None
        row = await self._r.transport_documents.get_for_shipment(shipment_id, result.subject_id)
        assert row is not None
        return read(row), result.shipment.version

    async def _shipment(self, shipment_id: uuid.UUID) -> None:
        if await self._r.shipments.get_live(shipment_id) is None:
            raise NotFoundError(copy.SHIPMENT["not_found"])
