"""Which documents show what we pay suppliers (ADR 0025, ADR 0089 amendment 1).

A document is cost-bearing when it is a supplier purchase order we generated (`SUPPLIER_PO`), when
it belongs to a purchase order (its `purchase_order_id`), or when any version of it is attached to
a purchase order or a supplier bill (ADR 0141) through a file link. Roles that may not see costs never get such a document from
a list, a search or a read; the services decide, this module only answers the question in SQL.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import ColumnElement, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.compose_constants import COST_DOC_TYPES
from app.core.subjects import SubjectType
from app.models.document import Document
from app.models.file_link import FileLink

COST_DOCUMENT_TYPES: tuple[str, ...] = tuple(sorted(t.value for t in COST_DOC_TYPES))
# Records whose attached files show what we pay suppliers.
COST_SUBJECTS: tuple[str, ...] = (
    SubjectType.PURCHASE_ORDER.value,
    SubjectType.VENDOR_BILL.value,
)


def cost_bearing() -> ColumnElement[bool]:
    """True for a `Document` row that shows supplier costs (correlates with `Document`)."""
    version = aliased(Document)
    linked = (
        exists()
        .where(
            FileLink.document_id == version.id,
            version.lineage_id == Document.lineage_id,
            FileLink.subject_type.in_(COST_SUBJECTS),
            FileLink.archived_at.is_(None),
        )
        .correlate(Document)
    )
    return or_(
        Document.document_type_code.in_(COST_DOCUMENT_TYPES),
        Document.purchase_order_id.is_not(None),
        linked,
    )


class CostDocumentRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def cost_bearing(self, document_ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
        """The ids among `document_ids` that are cost-bearing."""
        wanted = list(set(document_ids))
        if not wanted:
            return set()
        stmt = select(Document.id).where(Document.id.in_(wanted), cost_bearing())
        return set((await self.db.execute(stmt)).scalars())

    async def is_cost_bearing(self, document_id: uuid.UUID) -> bool:
        return document_id in await self.cost_bearing([document_id])
