"""Certificates of origin per shipment (ADR 0359): the only layer that reads and writes them."""

from __future__ import annotations

import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document
from app.models.origin_certificate import (
    OriginCertificate,
    OriginCertificateLine,
    OriginCertificateStatus,
)
from app.models.party import Party
from app.models.product import Product
from app.models.shipment import Shipment, ShipmentLine
from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class CertificateLineView:
    """A certificate line with the shipment line facts it prints (number, goods, HS code)."""

    certificate_id: uuid.UUID
    shipment_line_id: uuid.UUID
    line_no: int
    description: str
    hs_code: str | None
    origin_country: str
    origin_criterion: str | None


class OriginCertificateRepository(BaseRepository[OriginCertificate]):
    model = OriginCertificate

    async def for_shipment(self, shipment_id: uuid.UUID) -> list[OriginCertificate]:
        """The shipment's live certificates, oldest first."""
        stmt = (
            select(OriginCertificate)
            .where(
                OriginCertificate.shipment_id == shipment_id,
                OriginCertificate.archived_at.is_(None),
            )
            .order_by(OriginCertificate.created_at, OriginCertificate.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def get_for_shipment(
        self, shipment_id: uuid.UUID, certificate_id: uuid.UUID, *, lock: bool = False
    ) -> OriginCertificate | None:
        stmt = select(OriginCertificate).where(
            OriginCertificate.id == certificate_id,
            OriginCertificate.shipment_id == shipment_id,
            OriginCertificate.archived_at.is_(None),
        )
        if lock:
            # Reload as locked so the version is current, not a stale identity-map copy.
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def issued_for_shipment(self, shipment_id: uuid.UUID) -> list[OriginCertificate]:
        stmt = select(OriginCertificate).where(
            OriginCertificate.shipment_id == shipment_id,
            OriginCertificate.status == OriginCertificateStatus.ISSUED.value,
            OriginCertificate.archived_at.is_(None),
        )
        return list((await self.db.execute(stmt)).scalars())

    async def latest_not_cancelled(self, shipment_id: uuid.UUID) -> OriginCertificate | None:
        """The certificate a data sheet prints: the newest one not cancelled."""
        stmt = (
            select(OriginCertificate)
            .where(
                OriginCertificate.shipment_id == shipment_id,
                OriginCertificate.status != OriginCertificateStatus.CANCELLED.value,
                OriginCertificate.archived_at.is_(None),
            )
            .order_by(OriginCertificate.created_at.desc(), OriginCertificate.id.desc())
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()


class OriginCertificateLineRepository(BaseRepository[OriginCertificateLine]):
    model = OriginCertificateLine

    async def views(self, certificate_ids: Collection[uuid.UUID]) -> list[CertificateLineView]:
        """The lines of these certificates with their shipment lines, in line order (one query)."""
        if not certificate_ids:
            return []
        stmt = (
            select(
                OriginCertificateLine.certificate_id,
                OriginCertificateLine.shipment_line_id,
                ShipmentLine.line_no,
                ShipmentLine.description,
                ShipmentLine.hs_code,
                OriginCertificateLine.origin_country,
                OriginCertificateLine.origin_criterion,
            )
            .join(ShipmentLine, ShipmentLine.id == OriginCertificateLine.shipment_line_id)
            .where(OriginCertificateLine.certificate_id.in_(list(certificate_ids)))
            .order_by(OriginCertificateLine.certificate_id, ShipmentLine.line_no)
        )
        return [CertificateLineView(*row) for row in (await self.db.execute(stmt)).all()]

    async def replace(
        self, certificate_id: uuid.UUID, lines: Sequence[OriginCertificateLine]
    ) -> None:
        """Set the certificate's lines to exactly `lines`."""
        await self.db.execute(
            delete(OriginCertificateLine).where(
                OriginCertificateLine.certificate_id == certificate_id
            )
        )
        self.db.add_all(list(lines))
        await self.db.flush()


class OriginCertificateLookups:
    """What a certificate refers to: its shipment and lines, products, parties and documents."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def shipment(self, shipment_id: uuid.UUID, *, live: bool = False) -> Shipment | None:
        """The shipment (visible to the caller's entities); `live` leaves archived ones out."""
        stmt = select(Shipment).where(Shipment.id == shipment_id)
        if live:
            stmt = stmt.where(Shipment.archived_at.is_(None))
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def shipment_lines(
        self, shipment_id: uuid.UUID, line_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, ShipmentLine]:
        """The given lines that belong to this shipment, by id."""
        if not line_ids:
            return {}
        stmt = select(ShipmentLine).where(
            ShipmentLine.shipment_id == shipment_id, ShipmentLine.id.in_(list(line_ids))
        )
        return {row.id: row for row in (await self.db.execute(stmt)).scalars()}

    async def product_origins(self, product_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, str]:
        """Each product's stated country of origin, where it has one."""
        if not product_ids:
            return {}
        stmt = select(Product.id, Product.origin_country).where(
            Product.id.in_(list(product_ids)), Product.origin_country.is_not(None)
        )
        return {pid: str(origin) for pid, origin in (await self.db.execute(stmt)).all()}

    async def party(self, party_id: uuid.UUID) -> Party | None:
        return await self.db.get(Party, party_id)

    async def party_names(self, party_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not party_ids:
            return {}
        stmt = select(Party.id, Party.legal_name).where(Party.id.in_(list(party_ids)))
        return {pid: name for pid, name in (await self.db.execute(stmt)).all()}

    async def document(self, document_id: uuid.UUID) -> Document | None:
        return await self.db.get(Document, document_id)
