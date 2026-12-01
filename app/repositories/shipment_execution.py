"""Data access for shipment execution (C2): roll-overs, milestone revisions, VGM declarations, the
packing list and its packages, transport documents. Tenant-scoped through RLS; only the shipment
coordinator writes these tables (ADR 0002)."""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Sequence

from sqlalchemy import delete, func, select

from app.core.execution_constants import TransportDocumentStatus
from app.models.document import Document
from app.models.shipment import Container
from app.models.shipment_execution import (
    BookingRollover,
    MilestoneRevision,
    PackingList,
    PackingListPackage,
    TransportDocument,
    VgmDeclaration,
)
from app.repositories.base import BaseRepository


class BookingRolloverRepository(BaseRepository[BookingRollover]):
    model = BookingRollover

    async def for_bookings(
        self, booking_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[BookingRollover]]:
        """Each booking's roll-overs, newest first (one query)."""
        if not booking_ids:
            return {}
        stmt = (
            select(BookingRollover)
            .where(BookingRollover.booking_id.in_(list(booking_ids)))
            .order_by(BookingRollover.rolled_at.desc(), BookingRollover.id.desc())
        )
        out: dict[uuid.UUID, builtins.list[BookingRollover]] = defaultdict(list)
        for row in (await self.db.execute(stmt)).scalars():
            out[row.booking_id].append(row)
        return out

    async def count_for_shipment(self, shipment_id: uuid.UUID) -> int:
        stmt = select(func.count(BookingRollover.id)).where(
            BookingRollover.shipment_id == shipment_id
        )
        return int((await self.db.execute(stmt)).scalar_one())


class MilestoneRevisionRepository(BaseRepository[MilestoneRevision]):
    model = MilestoneRevision

    async def for_milestones(
        self, milestone_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[MilestoneRevision]]:
        if not milestone_ids:
            return {}
        stmt = (
            select(MilestoneRevision)
            .where(MilestoneRevision.milestone_id.in_(list(milestone_ids)))
            .order_by(MilestoneRevision.revised_at.desc(), MilestoneRevision.id.desc())
        )
        out: dict[uuid.UUID, builtins.list[MilestoneRevision]] = defaultdict(list)
        for row in (await self.db.execute(stmt)).scalars():
            out[row.milestone_id].append(row)
        return out


class VgmDeclarationRepository(BaseRepository[VgmDeclaration]):
    model = VgmDeclaration

    async def current_for(self, container_id: uuid.UUID) -> VgmDeclaration | None:
        stmt = select(VgmDeclaration).where(
            VgmDeclaration.container_id == container_id, VgmDeclaration.is_current.is_(True)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def current_for_containers(
        self, container_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, VgmDeclaration]:
        if not container_ids:
            return {}
        stmt = select(VgmDeclaration).where(
            VgmDeclaration.container_id.in_(list(container_ids)),
            VgmDeclaration.is_current.is_(True),
        )
        return {v.container_id: v for v in (await self.db.execute(stmt)).scalars()}

    async def any_for_shipment(self, shipment_id: uuid.UUID) -> bool:
        stmt = select(VgmDeclaration.id).where(VgmDeclaration.shipment_id == shipment_id)
        return (await self.db.execute(stmt.limit(1))).first() is not None

    async def coverage(
        self, shipment_id: uuid.UUID
    ) -> builtins.list[tuple[uuid.UUID | None, str | None]] | None:
        """Per live container: its current VGM document (id, status), `(None, None)` without one.
        None when VGM isn't declared per container on this shipment (ADR 0091)."""
        if not await self.any_for_shipment(shipment_id):
            return None
        stmt = (
            select(Container.id, Document.id, Document.status)
            .outerjoin(
                VgmDeclaration,
                (VgmDeclaration.container_id == Container.id) & VgmDeclaration.is_current,
            )
            .outerjoin(Document, Document.id == VgmDeclaration.document_id)
            .where(Container.shipment_id == shipment_id, Container.archived_at.is_(None))
            .order_by(Container.created_at, Container.id)
        )
        return [(row[1], row[2]) for row in (await self.db.execute(stmt)).all()]


class PackingListRepository(BaseRepository[PackingList]):
    model = PackingList

    async def for_shipment(self, shipment_id: uuid.UUID) -> PackingList | None:
        stmt = select(PackingList).where(PackingList.shipment_id == shipment_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def statuses(self, shipment_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not shipment_ids:
            return {}
        stmt = select(PackingList.shipment_id, PackingList.status).where(
            PackingList.shipment_id.in_(list(shipment_ids))
        )
        return {row[0]: row[1] for row in (await self.db.execute(stmt)).all()}


class PackingListPackageRepository(BaseRepository[PackingListPackage]):
    model = PackingListPackage

    async def for_list(self, packing_list_id: uuid.UUID) -> builtins.list[PackingListPackage]:
        stmt = (
            select(PackingListPackage)
            .where(PackingListPackage.packing_list_id == packing_list_id)
            .order_by(PackingListPackage.seq, PackingListPackage.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def replace(self, packing_list_id: uuid.UUID, rows: Sequence[PackingListPackage]) -> None:
        await self.db.execute(
            delete(PackingListPackage).where(PackingListPackage.packing_list_id == packing_list_id)
        )
        self.db.add_all(list(rows))
        await self.db.flush()

    async def count_for_container(self, container_id: uuid.UUID) -> int:
        stmt = select(func.count(PackingListPackage.id)).where(
            PackingListPackage.container_id == container_id
        )
        return int((await self.db.execute(stmt)).scalar_one())

    async def exists_for_line(self, line_id: uuid.UUID) -> bool:
        stmt = select(PackingListPackage.id).where(PackingListPackage.shipment_line_id == line_id)
        return (await self.db.execute(stmt.limit(1))).first() is not None


class TransportDocumentRepository(BaseRepository[TransportDocument]):
    model = TransportDocument

    async def for_shipment(self, shipment_id: uuid.UUID) -> builtins.list[TransportDocument]:
        stmt = (
            select(TransportDocument)
            .where(TransportDocument.shipment_id == shipment_id)
            .order_by(TransportDocument.draft_received_at, TransportDocument.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def get_for_shipment(
        self, shipment_id: uuid.UUID, transport_document_id: uuid.UUID
    ) -> TransportDocument | None:
        stmt = select(TransportDocument).where(
            TransportDocument.id == transport_document_id,
            TransportDocument.shipment_id == shipment_id,
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def number_taken(
        self,
        shipment_id: uuid.UUID,
        document_type_code: str,
        number: str,
        *,
        except_id: uuid.UUID | None,
    ) -> bool:
        stmt = select(TransportDocument.id).where(
            TransportDocument.shipment_id == shipment_id,
            TransportDocument.document_type_code == document_type_code,
            func.upper(TransportDocument.number) == number.upper(),
        )
        if except_id is not None:
            stmt = stmt.where(TransportDocument.id != except_id)
        return (await self.db.execute(stmt.limit(1))).first() is not None

    async def any_released(self, shipment_id: uuid.UUID) -> bool:
        stmt = select(TransportDocument.id).where(
            TransportDocument.shipment_id == shipment_id,
            TransportDocument.status == TransportDocumentStatus.RELEASED.value,
        )
        return (await self.db.execute(stmt.limit(1))).first() is not None

    async def document_on_shipment(self, shipment_id: uuid.UUID, document_id: uuid.UUID) -> bool:
        stmt = select(Document.id).where(
            Document.id == document_id, Document.shipment_id == shipment_id
        )
        return (await self.db.execute(stmt)).first() is not None
