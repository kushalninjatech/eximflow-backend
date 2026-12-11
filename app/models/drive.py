"""Cloud drives (ADR 0418): a workspace's connected drive, the shipments it keeps a folder for,
and every document version uploaded there. Tenant data under forced RLS (migration 0535)."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.clients.drives.base import DriveProvider
from app.db.base import (
    ArchiveMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)


class DriveConnectionStatus(StrEnum):
    PENDING = "pending"  # sign-in link created, the person hasn't finished
    ACTIVE = "active"
    ERROR = "error"  # expired or revoked at the provider: reconnect
    DISCONNECTED = "disconnected"


class DriveUploadStatus(StrEnum):
    UPLOADING = "uploading"  # started; if the answer was lost, the next try looks for the file
    UPLOADED = "uploaded"
    FAILED = "failed"  # refused for good (too large, gone); `error` says why


class DriveConnection(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, VersionMixin, ArchiveMixin, Base
):
    """One connected drive. Holds Composio's connected-account id, never OAuth tokens."""

    __tablename__ = "drive_connections"
    __table_args__ = (
        enum_check("provider", DriveProvider),
        enum_check("status", DriveConnectionStatus),
        # One live connection per workspace and provider.
        Index(
            "uq_drive_connections_live_provider",
            "tenant_id",
            "provider",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        UniqueConstraint("composio_connection_id"),
    )

    provider: Mapped[str] = mapped_column(String(16))
    composio_connection_id: Mapped[str] = mapped_column(String(255))
    root_folder_id: Mapped[str | None] = mapped_column(String(255), default=None)
    root_folder_name: Mapped[str | None] = mapped_column(Text, default=None)
    status: Mapped[str] = mapped_column(String(16), default=DriveConnectionStatus.PENDING)


class ShipmentDriveSync(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, VersionMixin, Base):
    """A shipment saved to a drive: its folder there and whether new final versions follow."""

    __tablename__ = "shipment_drive_syncs"
    __table_args__ = (UniqueConstraint("shipment_id", "connection_id"),)

    shipment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shipments.id", ondelete="RESTRICT"), index=True
    )
    connection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("drive_connections.id", ondelete="RESTRICT"), index=True
    )
    # `<root>/<year>/<shipment ref>/`, created on the first upload (nothing leaves before).
    folder_id: Mapped[str | None] = mapped_column(String(255), default=None)
    # Keep in sync: each new final version is proposed for upload.
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    last_synced_at: Mapped[datetime | None] = mapped_column(default=None)


class DriveUpload(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """One document version uploaded (or being uploaded) to one shipment's drive folder.
    Unique per (sync, document version): a version is uploaded once."""

    __tablename__ = "drive_uploads"
    __table_args__ = (
        UniqueConstraint("sync_id", "document_id"),
        enum_check("status", DriveUploadStatus),
    )

    sync_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shipment_drive_syncs.id", ondelete="RESTRICT"), index=True
    )
    # A document row is one version (ADR 0030).
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"), index=True
    )
    document_version: Mapped[int] = mapped_column(Integer)
    drive_file_id: Mapped[str | None] = mapped_column(String(255), default=None)
    status: Mapped[str] = mapped_column(String(16), default=DriveUploadStatus.UPLOADING)
    error: Mapped[str | None] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
