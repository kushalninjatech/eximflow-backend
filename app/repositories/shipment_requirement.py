"""Required documents of a shipment (ADR 0041) and the document facts their status comes from."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select

from app.core.document_constants import DocumentStatus
from app.core.execution_constants import TransportDocumentStatus
from app.models.document import Document
from app.models.product import Product
from app.models.quality import ProductCertificate
from app.models.shipment import Shipment, ShipmentLine
from app.models.shipment_execution import TransportDocument
from app.models.shipment_requirement import ShipmentDocRequirement
from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class DocumentFact:
    """A current document of a shipment, as the requirement status needs it."""

    id: uuid.UUID
    document_type_code: str
    status: str
    created_at: datetime


@dataclass(frozen=True)
class RequirementFact:
    """Something else that counts as a document of a type for the checklist: a transport document
    (no document id when it was recorded without a file, ADR 0090), or the per-container VGM
    coverage (ADR 0091)."""

    id: uuid.UUID | None
    document_type_code: str
    status: str
    created_at: datetime


# A transport document's status as a document status (ADR 0090): under our review until the
# carrier issues it; issued and released count as approved.
TRANSPORT_AS_DOCUMENT: dict[str, str] = {
    TransportDocumentStatus.DRAFT.value: DocumentStatus.IN_REVIEW.value,
    TransportDocumentStatus.DRAFT_APPROVED.value: DocumentStatus.IN_REVIEW.value,
    TransportDocumentStatus.ISSUED.value: DocumentStatus.ISSUED.value,
    TransportDocumentStatus.RELEASED.value: DocumentStatus.ISSUED.value,
}


@dataclass(frozen=True)
class CargoFact:
    hs_code: str | None
    product_category: str | None
    product_is_dg: bool
    product_flags: tuple[str, ...]


class ShipmentDocRequirementRepository(BaseRepository[ShipmentDocRequirement]):
    model = ShipmentDocRequirement

    async def for_shipment(
        self, shipment_id: uuid.UUID, *, only_required: bool = False
    ) -> builtins.list[ShipmentDocRequirement]:
        stmt = select(ShipmentDocRequirement).where(
            ShipmentDocRequirement.shipment_id == shipment_id
        )
        if only_required:
            stmt = stmt.where(ShipmentDocRequirement.is_required.is_(True))
        return list((await self.db.execute(stmt.order_by(ShipmentDocRequirement.id))).scalars())

    async def count_for_shipment(self, shipment_id: uuid.UUID) -> int:
        stmt = select(func.count(ShipmentDocRequirement.id)).where(
            ShipmentDocRequirement.shipment_id == shipment_id
        )
        return int((await self.db.execute(stmt)).scalar_one())

    async def status_counts(self, shipment_ids: Sequence[uuid.UUID]) -> dict[str, int]:
        """Required documents of these shipments by status (Operations screen)."""
        if not shipment_ids:
            return {}
        stmt = (
            select(ShipmentDocRequirement.status, func.count(ShipmentDocRequirement.id))
            .where(
                ShipmentDocRequirement.shipment_id.in_(list(shipment_ids)),
                ShipmentDocRequirement.is_required.is_(True),
            )
            .group_by(ShipmentDocRequirement.status)
        )
        return {status: int(n) for status, n in (await self.db.execute(stmt)).all()}

    async def current_documents(self, shipment_id: uuid.UUID) -> builtins.list[DocumentFact]:
        stmt = (
            select(Document.id, Document.document_type_code, Document.status, Document.created_at)
            .where(Document.shipment_id == shipment_id, Document.is_current.is_(True))
            .order_by(Document.created_at, Document.id)
        )
        return [DocumentFact(*row) for row in (await self.db.execute(stmt)).all()]

    async def transport_facts(self, shipment_id: uuid.UUID) -> builtins.list[RequirementFact]:
        """The shipment's transport documents as document facts (ADR 0090): the issued copy or
        the draft when there is a file, else no document id."""
        facts: list[RequirementFact] = []
        transport = (
            select(
                TransportDocument.document_id,
                TransportDocument.draft_document_id,
                TransportDocument.document_type_code,
                TransportDocument.status,
                TransportDocument.updated_at,
            )
            .where(TransportDocument.shipment_id == shipment_id)
            .order_by(TransportDocument.draft_received_at, TransportDocument.id)
        )
        for issued, draft, code, status, at in (await self.db.execute(transport)).all():
            facts.append(RequirementFact(issued or draft, code, TRANSPORT_AS_DOCUMENT[status], at))
        return facts

    async def certificate_inputs(
        self, shipment_id: uuid.UUID
    ) -> tuple[str | None, builtins.list[uuid.UUID | None], builtins.list[ProductCertificate]]:
        """What product certificates can count for on the checklist (ADR 0134 §4): the
        destination, the product of each goods line (None for a line without one) and the live
        certificates of those products."""
        destination = (
            await self.db.execute(
                select(Shipment.destination_country).where(Shipment.id == shipment_id)
            )
        ).scalar_one_or_none()
        lines = builtins.list(
            (
                await self.db.execute(
                    select(ShipmentLine.product_id)
                    .where(ShipmentLine.shipment_id == shipment_id)
                    .order_by(ShipmentLine.line_no)
                )
            ).scalars()
        )
        products = {p for p in lines if p is not None}
        if not products:
            return destination, lines, []
        certificates = (
            await self.db.execute(
                select(ProductCertificate)
                .where(
                    ProductCertificate.product_id.in_(products),
                    ProductCertificate.archived_at.is_(None),
                )
                .order_by(ProductCertificate.created_at, ProductCertificate.id)
            )
        ).scalars()
        return destination, lines, builtins.list(certificates)

    async def cargo(self, shipment_id: uuid.UUID) -> builtins.list[CargoFact]:
        stmt = (
            select(ShipmentLine.hs_code, Product.category, Product.is_dg, Product.attributes)
            .outerjoin(Product, Product.id == ShipmentLine.product_id)
            .where(ShipmentLine.shipment_id == shipment_id)
            .order_by(ShipmentLine.line_no)
        )
        out: list[CargoFact] = []
        for hs, category, is_dg, attributes in (await self.db.execute(stmt)).all():
            flags = attributes.get("flags") if isinstance(attributes, dict) else None
            out.append(
                CargoFact(
                    hs_code=hs or None,
                    product_category=category,
                    product_is_dg=bool(is_dg),
                    product_flags=tuple(str(f) for f in flags) if isinstance(flags, list) else (),
                )
            )
        return out
