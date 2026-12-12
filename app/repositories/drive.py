"""Cloud drives (ADR 0418): connections, shipment syncs and uploads (tenant-scoped by RLS)."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document
from app.models.drive import DriveConnection, DriveUpload, ShipmentDriveSync
from app.models.shipment import Shipment
from app.repositories.base import BaseRepository


class DriveConnectionRepository(BaseRepository[DriveConnection]):
    model = DriveConnection

    async def live(self) -> Sequence[DriveConnection]:
        stmt = (
            select(DriveConnection)
            .where(DriveConnection.archived_at.is_(None))
            .order_by(DriveConnection.created_at, DriveConnection.id)
        )
        return (await self.db.execute(stmt)).scalars().all()

    async def live_for_provider(
        self, provider: str, *, lock: bool = False
    ) -> DriveConnection | None:
        stmt = select(DriveConnection).where(
            DriveConnection.provider == provider, DriveConnection.archived_at.is_(None)
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def by_ids(self, ids: Sequence[uuid.UUID]) -> Sequence[DriveConnection]:
        """Live and archived connections alike (a sync keeps pointing at an archived one)."""
        if not ids:
            return []
        stmt = select(DriveConnection).where(DriveConnection.id.in_(ids))
        return (await self.db.execute(stmt)).scalars().all()

    async def get_live(
        self, connection_id: uuid.UUID, *, lock: bool = False
    ) -> DriveConnection | None:
        stmt = select(DriveConnection).where(
            DriveConnection.id == connection_id, DriveConnection.archived_at.is_(None)
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()


class ShipmentDriveSyncRepository(BaseRepository[ShipmentDriveSync]):
    model = ShipmentDriveSync

    async def for_shipment(self, shipment_id: uuid.UUID) -> Sequence[ShipmentDriveSync]:
        stmt = (
            select(ShipmentDriveSync)
            .where(ShipmentDriveSync.shipment_id == shipment_id)
            .order_by(ShipmentDriveSync.created_at, ShipmentDriveSync.id)
        )
        return (await self.db.execute(stmt)).scalars().all()

    async def get_pair(
        self, shipment_id: uuid.UUID, connection_id: uuid.UUID, *, lock: bool = False
    ) -> ShipmentDriveSync | None:
        stmt = select(ShipmentDriveSync).where(
            ShipmentDriveSync.shipment_id == shipment_id,
            ShipmentDriveSync.connection_id == connection_id,
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def get_for_shipment(
        self, sync_id: uuid.UUID, shipment_id: uuid.UUID, *, lock: bool = False
    ) -> ShipmentDriveSync | None:
        stmt = select(ShipmentDriveSync).where(
            ShipmentDriveSync.id == sync_id, ShipmentDriveSync.shipment_id == shipment_id
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def add_once(self, row: ShipmentDriveSync) -> ShipmentDriveSync:
        """Insert unless the pair exists (two people saving at once); returns the stored row."""
        stmt = (
            insert(ShipmentDriveSync)
            .values(
                id=row.id,
                tenant_id=row.tenant_id,
                shipment_id=row.shipment_id,
                connection_id=row.connection_id,
                enabled=row.enabled,
            )
            .on_conflict_do_nothing(index_elements=["shipment_id", "connection_id"])
        )
        await self.db.execute(stmt)
        stored = await self.get_pair(row.shipment_id, row.connection_id, lock=True)
        assert stored is not None
        return stored

    async def enabled_for_shipment(self, shipment_id: uuid.UUID) -> Sequence[ShipmentDriveSync]:
        stmt = select(ShipmentDriveSync).where(
            ShipmentDriveSync.shipment_id == shipment_id, ShipmentDriveSync.enabled.is_(True)
        )
        return (await self.db.execute(stmt)).scalars().all()


class DriveUploadRepository(BaseRepository[DriveUpload]):
    model = DriveUpload

    async def for_syncs(self, sync_ids: Sequence[uuid.UUID]) -> Sequence[DriveUpload]:
        if not sync_ids:
            return []
        stmt = (
            select(DriveUpload)
            .where(DriveUpload.sync_id.in_(sync_ids))
            .order_by(DriveUpload.created_at, DriveUpload.id)
        )
        return (await self.db.execute(stmt)).scalars().all()

    async def get_pair(
        self, sync_id: uuid.UUID, document_id: uuid.UUID, *, lock: bool = False
    ) -> DriveUpload | None:
        stmt = select(DriveUpload).where(
            DriveUpload.sync_id == sync_id, DriveUpload.document_id == document_id
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def claim(self, row: DriveUpload) -> DriveUpload:
        """The upload row for (sync, document), created `uploading` unless one exists; locked."""
        stmt = (
            insert(DriveUpload)
            .values(
                id=row.id,
                tenant_id=row.tenant_id,
                sync_id=row.sync_id,
                document_id=row.document_id,
                document_version=row.document_version,
                status=row.status,
            )
            .on_conflict_do_nothing(index_elements=["sync_id", "document_id"])
        )
        await self.db.execute(stmt)
        stored = await self.get_pair(row.sync_id, row.document_id, lock=True)
        assert stored is not None
        return stored


@dataclass(frozen=True, slots=True)
class FinalDocument:
    id: uuid.UUID
    version: int
    document_type_code: str
    doc_number: str | None
    mime_type: str
    size_bytes: int


class DriveLookups:
    """Reads from other modules' tables the drive service needs (shipment ref, final documents)."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def shipment(self, shipment_id: uuid.UUID) -> Shipment | None:
        return await self.db.get(Shipment, shipment_id)

    async def document(self, document_id: uuid.UUID) -> Document | None:
        return await self.db.get(Document, document_id)

    async def final_documents(self, shipment_id: uuid.UUID) -> builtins.list[FinalDocument]:
        """The latest finalised, live version of each of the shipment's documents (a lineage
        whose newest version is still a draft gives its last final one)."""
        stmt = (
            select(Document)
            .where(
                Document.shipment_id == shipment_id,
                Document.locked_at.is_not(None),
                Document.archived_at.is_(None),
            )
            .order_by(Document.lineage_id, Document.version)
        )
        latest: dict[uuid.UUID, Document] = {}
        for d in (await self.db.execute(stmt)).scalars().all():
            latest[d.lineage_id] = d  # ordered by version: the last one wins
        return [
            FinalDocument(
                d.id, d.version, d.document_type_code, d.doc_number, d.mime_type, d.size_bytes
            )
            for d in latest.values()
        ]


@dataclass(frozen=True)
class DriveRepositories:
    connections: DriveConnectionRepository
    syncs: ShipmentDriveSyncRepository
    uploads: DriveUploadRepository
    lookups: DriveLookups

    @classmethod
    def on(cls, session: AsyncSession) -> DriveRepositories:
        return cls(
            DriveConnectionRepository(session),
            ShipmentDriveSyncRepository(session),
            DriveUploadRepository(session),
            DriveLookups(session),
        )
