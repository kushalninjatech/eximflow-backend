"""Required documents of a shipment (ADR 0041) and the document facts their status comes from."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select

from app.models.document import Document
from app.models.product import Product
from app.models.shipment import ShipmentLine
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
