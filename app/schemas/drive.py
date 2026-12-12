"""Cloud drives (ADR 0418): connect a drive, browse it, save a shipment's final documents to it,
and import a file from it as a document."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.clients.drives.base import DriveProvider
from app.core.subjects import SubjectType
from app.models.drive import DriveConnectionStatus, DriveUploadStatus
from app.schemas.common import StrictModel
from app.schemas.document import DocumentUploadMeta

# A provider's file or folder id (Drive ids are ~33-44 characters; leave room for others).
DriveItemId = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255, pattern=r"^\S+$")
]


class DriveConnect(StrictModel):
    provider: DriveProvider


class DriveConnectStart(BaseModel):
    """Send the person to `redirect_url`; the connection turns active once they finish."""

    connection_id: uuid.UUID
    provider: DriveProvider
    status: DriveConnectionStatus
    redirect_url: str | None


class DriveConnectionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    provider: DriveProvider
    status: DriveConnectionStatus
    root_folder_id: str | None
    root_folder_name: str | None
    version: int
    created_at: datetime
    updated_at: datetime


class DriveProviderStatus(BaseModel):
    provider: DriveProvider
    label: str
    # Whether this cell has Composio set up for the provider (an auth config id).
    available: bool
    connection: DriveConnectionRead | None


class DrivesRead(BaseModel):
    """Only providers whose drive steps were verified are listed (ADR 0418)."""

    providers: list[DriveProviderStatus]


class DriveConnectionUpdate(StrictModel):
    """The folder every shipment folder goes under (`<root>/<year>/<shipment ref>/`)."""

    root_folder_id: DriveItemId
    # Shown on the Integrations screen; the browse result gives it.
    root_folder_name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] | (
        None
    ) = None


class DriveFolderRead(BaseModel):
    id: str
    name: str


class DriveFileRead(BaseModel):
    id: str
    name: str
    size: int | None
    mime: str | None
    modified_at: datetime | None


class DriveBrowseRead(BaseModel):
    folder_id: str | None
    folders: list[DriveFolderRead]
    files: list[DriveFileRead]
    next_page_token: str | None


class ShipmentDriveSyncStart(StrictModel):
    connection_id: uuid.UUID
    # Also propose each new final version of the shipment's documents for upload.
    keep_in_sync: bool = False


class DriveSyncOutcome(StrEnum):
    PENDING_APPROVAL = "pending_approval"  # a person approves the upload in Approvals
    SCHEDULED = "scheduled"  # the workspace's policy allowed it; it runs after the undo window
    UP_TO_DATE = "up_to_date"  # every final document is already on the drive


class DriveUploadRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    document_id: uuid.UUID
    document_version: int
    drive_file_id: str | None
    status: DriveUploadStatus
    error: str | None
    created_at: datetime


class ShipmentDriveSyncUpdate(StrictModel):
    """Change only the keep-in-sync flag; nothing is proposed or uploaded."""

    keep_in_sync: bool


class ShipmentDriveSyncRead(BaseModel):
    id: uuid.UUID
    shipment_id: uuid.UUID
    connection_id: uuid.UUID
    provider: DriveProvider
    folder_id: str | None
    keep_in_sync: bool
    last_synced_at: datetime | None
    uploads: list[DriveUploadRead]
    # Saves waiting for a person in Approvals.
    pending_approval_ids: list[uuid.UUID]
    version: int
    # False when the sync's connection is archived (disconnected or replaced).
    connection_live: bool


class ShipmentDriveSyncStarted(BaseModel):
    status: DriveSyncOutcome
    approval_id: uuid.UUID | None
    # Document versions this save covers.
    document_ids: list[uuid.UUID]
    sync: ShipmentDriveSyncRead


class ShipmentDriveSyncsRead(BaseModel):
    syncs: list[ShipmentDriveSyncRead]


class DriveImport(DocumentUploadMeta):
    """A file picked on the drive, stored as a normal upload (`POST /documents` fields)."""

    connection_id: uuid.UUID
    file_id: DriveItemId
    # The name the drive showed (only used as the stored file name).
    file_name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)] | None = (
        None
    )
    # Attach to any record, as `POST /documents` does.
    subject_type: SubjectType | None = None
    subject_id: uuid.UUID | None = None

    def meta(self) -> DocumentUploadMeta:
        return DocumentUploadMeta.model_validate(
            self.model_dump(include=set(DocumentUploadMeta.model_fields))
        )
