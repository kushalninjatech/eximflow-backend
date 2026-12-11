"""Data access for document sets (ADR 0357). Tenant-scoped by RLS. Every read joins the set's
shipment, so a member limited to some legal entities (ADR 0130) sees only the sets of shipments
they may see (the ORM's entity filter applies to the joined shipment)."""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.compose_constants import reissuable
from app.models.compose import GeneratedDocument
from app.models.document import Document
from app.models.document_set import DocumentSet, DocumentSetItem
from app.models.letter_of_credit import LetterOfCredit
from app.models.party import Party
from app.models.shipment import Shipment
from app.repositories.base import BaseRepository
from app.repositories.cost_documents import CostDocumentRepository


@dataclass(frozen=True)
class ItemRow:
    item: DocumentSetItem
    document: Document


class DocumentSetRepository(BaseRepository[DocumentSet]):
    model = DocumentSet

    async def get_one(self, set_id: uuid.UUID, *, lock: bool = False) -> DocumentSet | None:
        stmt = (
            select(DocumentSet)
            .join(Shipment, Shipment.id == DocumentSet.shipment_id)
            .where(DocumentSet.id == set_id)
        )
        if lock:
            stmt = stmt.with_for_update(of=DocumentSet)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self, *, shipment_id: uuid.UUID | None, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[DocumentSet], str | None]:
        stmt = (
            select(DocumentSet)
            .join(Shipment, Shipment.id == DocumentSet.shipment_id)
            .where(DocumentSet.archived_at.is_(None))
        )
        if shipment_id is not None:
            stmt = stmt.where(DocumentSet.shipment_id == shipment_id)
        return await self.page(
            stmt,
            sort=[DocumentSet.created_at, DocumentSet.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    # ---------------------------------------------------------------- items

    async def items(self, set_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, builtins.list[ItemRow]]:
        """Each set's items with their documents, in position order (one query)."""
        out: dict[uuid.UUID, builtins.list[ItemRow]] = defaultdict(list)
        if not set_ids:
            return out
        stmt = (
            select(DocumentSetItem, Document)
            .join(Document, Document.id == DocumentSetItem.document_id)
            .where(DocumentSetItem.set_id.in_(set_ids))
            .order_by(DocumentSetItem.set_id, DocumentSetItem.position)
        )
        for item, document in (await self.db.execute(stmt)).all():
            out[item.set_id].append(ItemRow(item, document))
        return out

    async def replace_items(self, set_id: uuid.UUID, rows: Sequence[DocumentSetItem]) -> None:
        """Make the set's items exactly `rows` (positions are the caller's, 1..n). The old rows
        go first in their own statement, so a document or a position can be reused."""
        await self.db.execute(delete(DocumentSetItem).where(DocumentSetItem.set_id == set_id))
        self.db.add_all(rows)
        await self.db.flush()

    # ---------------------------------------------------------------- lookups

    async def documents(self, document_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Document]:
        if not document_ids:
            return {}
        stmt = select(Document).where(Document.id.in_(document_ids))
        return {d.id: d for d in (await self.db.execute(stmt)).scalars()}

    async def cost_bearing(self, document_ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
        """The ids among `document_ids` that show supplier costs (ADR 0025)."""
        return await CostDocumentRepository(self.db).cost_bearing(document_ids)

    async def live_shipment(self, shipment_id: uuid.UUID) -> Shipment | None:
        stmt = select(Shipment).where(Shipment.id == shipment_id, Shipment.archived_at.is_(None))
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def shipment_refs(self, shipment_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not shipment_ids:
            return {}
        stmt = select(Shipment.id, Shipment.ref).where(Shipment.id.in_(shipment_ids))
        return {sid: ref for sid, ref in (await self.db.execute(stmt)).all()}

    async def party_names(self, party_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not party_ids:
            return {}
        stmt = select(Party.id, Party.display_name, Party.legal_name).where(Party.id.in_(party_ids))
        return {pid: display or legal for pid, display, legal in (await self.db.execute(stmt))}

    async def live_party(self, party_id: uuid.UUID) -> Party | None:
        stmt = select(Party).where(
            Party.id == party_id, Party.archived_at.is_(None), Party.is_active.is_(True)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def lc(self, lc_id: uuid.UUID) -> LetterOfCredit | None:
        stmt = select(LetterOfCredit).where(LetterOfCredit.id == lc_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def staleness_flags(  # --- #681 reissue
        self, document_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, tuple[bool, builtins.list[str]]]:
        return await staleness_flags(self.db, document_ids)


# --- #681 reissue (ADR 0711)
async def staleness_flags(
    db: AsyncSession, document_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, tuple[bool, builtins.list[str]]]:
    """`(out_of_date, changed_fields)` of the generated documents among these documents.
    `out_of_date` is true only for what a reissue acts on (`reissuable`, #1045): drafts and
    superseded versions are never out of date and carry no changed fields."""
    if not document_ids:
        return {}
    stmt = (
        select(
            GeneratedDocument.document_id,
            GeneratedDocument.out_of_date,
            GeneratedDocument.changed_fields,
            GeneratedDocument.status,
            Document.is_current,
        )
        .join(Document, Document.id == GeneratedDocument.document_id)
        .where(GeneratedDocument.document_id.in_(document_ids))
    )
    out: dict[uuid.UUID, tuple[bool, builtins.list[str]]] = {}
    for doc_id, flag, fields, status, current in (await db.execute(stmt)).all():
        stale = reissuable(out_of_date=bool(flag), status=status, is_current=bool(current))
        # Changed fields only alongside the flag: never shown for a draft or a superseded version.
        out[doc_id] = (stale, list(fields) if stale else [])
    return out


# --- end #681 reissue
