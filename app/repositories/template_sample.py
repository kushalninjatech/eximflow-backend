"""Template-from-a-sample runs (#662): the run rows and the sample document's facts."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select

from app.models.compose import DocumentTemplate
from app.models.document import Document, DocumentPage
from app.models.template_sample import TemplateSampleRun
from app.repositories.base import BaseRepository


@dataclass(frozen=True, slots=True)
class SampleDocument:
    id: uuid.UUID
    filename: str
    mime_type: str
    storage_key: str
    render_status: str
    page_count: int | None


class TemplateSampleRunRepository(BaseRepository[TemplateSampleRun]):
    model = TemplateSampleRun

    async def document(self, document_id: uuid.UUID) -> SampleDocument | None:
        """The sample (RLS keeps it to the tenant); archived documents are not offered."""
        stmt = select(Document).where(Document.id == document_id, Document.archived_at.is_(None))
        doc = (await self.db.execute(stmt)).scalar_one_or_none()
        if doc is None:
            return None
        return SampleDocument(
            doc.id,
            doc.original_filename,
            doc.mime_type,
            doc.storage_key,
            doc.render_status,
            doc.page_count,
        )

    async def page_keys(self, document_id: uuid.UUID) -> list[tuple[int, str]]:
        """(page number, image key) of every rendered page, in order."""
        stmt = (
            select(DocumentPage.page_number, DocumentPage.image_key)
            .where(DocumentPage.document_id == document_id)
            .order_by(DocumentPage.page_number)
        )
        return [(int(n), str(k)) for n, k in (await self.db.execute(stmt)).all()]

    async def template(self, template_id: uuid.UUID) -> DocumentTemplate | None:
        return await self.db.get(DocumentTemplate, template_id)
