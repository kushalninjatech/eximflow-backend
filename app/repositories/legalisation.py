"""Data access for legalisation jobs, their documents and steps (ADR 0361). Tenant-scoped by RLS; a
shipment of another workspace (or of an entity the member can't work in) is not found, so its jobs
are never listed."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Collection
from dataclasses import dataclass

from sqlalchemy import delete, select

from app.models.document import Document
from app.models.legalisation import LegalisationJob, LegalisationJobDocument, LegalisationStepRow
from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class LinkedDocument:
    job_id: uuid.UUID
    document_id: uuid.UUID
    document_type_code: str
    doc_number: str | None


class LegalisationRepository(BaseRepository[LegalisationJob]):
    model = LegalisationJob

    async def get_for_shipment(
        self, shipment_id: uuid.UUID, job_id: uuid.UUID, *, lock: bool = False
    ) -> LegalisationJob | None:
        stmt = select(LegalisationJob).where(
            LegalisationJob.id == job_id,
            LegalisationJob.shipment_id == shipment_id,
            LegalisationJob.archived_at.is_(None),
        )
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def live_for_shipment(self, shipment_id: uuid.UUID) -> builtins.list[LegalisationJob]:
        stmt = (
            select(LegalisationJob)
            .where(
                LegalisationJob.shipment_id == shipment_id, LegalisationJob.archived_at.is_(None)
            )
            .order_by(LegalisationJob.created_at, LegalisationJob.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    # ---------------------------------------------------------------- steps

    async def steps_for(
        self, job_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[LegalisationStepRow]]:
        out: dict[uuid.UUID, builtins.list[LegalisationStepRow]] = {j: [] for j in job_ids}
        if not out:
            return out
        stmt = (
            select(LegalisationStepRow)
            .where(LegalisationStepRow.job_id.in_(list(out)))
            .order_by(LegalisationStepRow.job_id, LegalisationStepRow.position)
            .execution_options(populate_existing=True)
        )
        for row in (await self.db.execute(stmt)).scalars():
            out[row.job_id].append(row)
        return out

    async def add_steps(self, steps: Collection[LegalisationStepRow]) -> None:
        self.db.add_all(list(steps))
        await self.db.flush()

    async def delete_steps(self, job_id: uuid.UUID) -> None:
        await self.db.execute(
            delete(LegalisationStepRow).where(LegalisationStepRow.job_id == job_id)
        )
        await self.db.flush()

    # ---------------------------------------------------------------- documents

    async def linked_documents(
        self, job_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[LinkedDocument]]:
        out: dict[uuid.UUID, builtins.list[LinkedDocument]] = {j: [] for j in job_ids}
        if not out:
            return out
        stmt = (
            select(
                LegalisationJobDocument.job_id,
                Document.id,
                Document.document_type_code,
                Document.doc_number,
            )
            .join(Document, Document.id == LegalisationJobDocument.document_id)
            .where(LegalisationJobDocument.job_id.in_(list(out)))
            .order_by(Document.document_type_code, Document.created_at, Document.id)
        )
        for job_id, doc_id, code, number in (await self.db.execute(stmt)).all():
            out[job_id].append(LinkedDocument(job_id, doc_id, code, number))
        return out

    async def documents_of_shipment(
        self, shipment_id: uuid.UUID, document_ids: Collection[uuid.UUID]
    ) -> builtins.list[Document]:
        """The live documents among `document_ids` that belong to the shipment."""
        stmt = select(Document).where(
            Document.id.in_(list(document_ids)),
            Document.shipment_id == shipment_id,
            Document.archived_at.is_(None),
        )
        return list((await self.db.execute(stmt)).scalars())

    async def replace_documents(
        self, tenant_id: uuid.UUID, job_id: uuid.UUID, document_ids: Collection[uuid.UUID]
    ) -> None:
        await self.db.execute(
            delete(LegalisationJobDocument).where(LegalisationJobDocument.job_id == job_id)
        )
        self.db.add_all(
            [
                LegalisationJobDocument(tenant_id=tenant_id, job_id=job_id, document_id=d)
                for d in document_ids
            ]
        )
        await self.db.flush()
