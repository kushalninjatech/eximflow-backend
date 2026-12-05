"""Cloud drive port (ADR 0004, ADR 0418): folders and files on a workspace's own drive.

Connections are Composio connected accounts (ADR 0108), created and revoked by the service through
`ComposioClient`; this port only runs the four drive steps on an account that is already
connected: list a folder, find or create a folder, upload a file, download a file. Vendor-free.

Providers: only Google Drive is verified (Composio `googledrive` toolkit, read 2026-12-06).
OneDrive and Dropbox are known values but have no adapter yet. TODO(verify): Composio's OneDrive
and Dropbox toolkits (create folder, upload, list, download) before they are offered.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Final, Protocol


class DriveProvider(StrEnum):
    GOOGLE_DRIVE = "google_drive"
    ONEDRIVE = "onedrive"
    DROPBOX = "dropbox"


# Providers a workspace may connect today: the ones whose drive steps were verified.
SUPPORTED_PROVIDERS: Final = frozenset({DriveProvider.GOOGLE_DRIVE})

# The largest file each provider's upload step takes (Composio's GOOGLEDRIVE_UPLOAD_FILE: 5 MB).
MAX_UPLOAD_BYTES: Final[dict[DriveProvider, int]] = {DriveProvider.GOOGLE_DRIVE: 5 * 1024 * 1024}


class DriveError(Exception):
    """Base error. Messages are safe to log: ids and codes, never file contents or tokens."""


class DriveUnavailableError(DriveError):
    """Transient (network, rate limit, 5xx): try again later. `not_sent` is True only when the
    request certainly did nothing at the provider."""

    def __init__(self, message: str = "", *, not_sent: bool = False) -> None:
        super().__init__(message)
        self.not_sent = not_sent


class DriveRejectedError(DriveError):
    """Permanent: unknown file or folder, revoked access, file too large. Retrying won't help."""


class DriveFileTooLargeError(DriveRejectedError):
    """The file is larger than the step allows (download cap, or the provider's upload limit)."""


@dataclass(frozen=True, slots=True)
class DriveFolder:
    id: str
    name: str


@dataclass(frozen=True, slots=True)
class DriveFile:
    id: str
    name: str
    size: int | None = None
    mime: str | None = None
    modified_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class DriveListing:
    folders: list[DriveFolder] = field(default_factory=list)
    files: list[DriveFile] = field(default_factory=list)
    next_page_token: str | None = None


class DriveClient(Protocol):
    """One provider's drive steps, on a connected account (`account_id` is Composio's)."""

    @property
    def provider(self) -> DriveProvider: ...

    async def list_folder(
        self, account_id: str, folder_id: str | None, *, page_token: str | None = None
    ) -> DriveListing:
        """The folders and files directly inside `folder_id` (None: the drive's top level)."""
        ...

    async def find_folder(self, account_id: str, parent_id: str | None, name: str) -> str | None:
        """The id of the folder called exactly `name` inside `parent_id`, if there is one."""
        ...

    async def create_folder(self, account_id: str, parent_id: str | None, name: str) -> str:
        """Create a folder (never a second one by the caller: find first) and return its id."""
        ...

    async def find_file(self, account_id: str, folder_id: str, name: str) -> str | None:
        """The id of the file called exactly `name` inside `folder_id`, if there is one."""
        ...

    async def upload_file(
        self, account_id: str, folder_id: str, *, name: str, mime: str, content: bytes
    ) -> str:
        """Upload a new file into `folder_id`; returns its id. Not idempotent at the provider:
        callers look for the file by name before uploading again after an unknown outcome."""
        ...

    async def download_file(self, account_id: str, file_id: str, *, max_bytes: int) -> bytes:
        """The file's bytes, at most `max_bytes` (larger is `DriveRejectedError`)."""
        ...


DriveClients = dict[DriveProvider, DriveClient]
