"""Google Drive through Composio's `googledrive` toolkit (ADR 0418, ADR 0108).

Verified against the toolkit page on docs.composio.dev (version `20261125_00`, read 2026-12-06):

- `GOOGLEDRIVE_FIND_FILE(q, folder_id, fields, pageSize, pageToken)`: `folder_id` adds
  `'<id>' in parents` to the query; `q` takes Drive query syntax (`trashed = false`).
- `GOOGLEDRIVE_CREATE_FOLDER(name, parent_id)`: `parent_id` is an id (or an exact name, which we
  never pass: a name can match several folders).
- `GOOGLEDRIVE_UPLOAD_FILE(file_to_upload, folder_to_upload_to)`: at most 5 MB; an invalid or
  missing folder id silently falls back to the drive's top level, so we only pass ids we created
  or listed.
- `GOOGLEDRIVE_DOWNLOAD_FILE(fileId, mime_type)`: the file comes back in `downloaded_file_content`
  (a file object, fetched through the port's size-capped download).

Every call goes through `ComposioClient.execute`, which pins the toolkit version (ADR 0108). The
drive steps run on their own SDK client (`DriveComposioClient`), which resolves a slug's toolkit
against the drive toolkits only; the shared messaging client's `toolkit_of` is left as it is, so a
`GOOGLEDRIVE_*` slug is never one of its toolkits.
TODO(verify): where each tool puts its result inside `data` (file id, `files[]`,
`nextPageToken`); we read the first match within three levels, as for Gmail attachments.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime

from pydantic import JsonValue

from app.clients.composio.base import (
    ComposioClient,
    ComposioRejectedError,
    ComposioUnavailableError,
    ToolResult,
    file_mimetype,
    find_remote_file,
)
from app.clients.composio.composio import ComposioSDKClient
from app.clients.drives.base import (
    DriveFile,
    DriveFileTooLargeError,
    DriveFolder,
    DriveListing,
    DriveProvider,
    DriveRejectedError,
    DriveUnavailableError,
)

TOOLKIT = "googledrive"
# The toolkit version these tools were read at; `COMPOSIO_TOOLKIT_VERSIONS` may override it.
TOOLKIT_VERSION = "20261125_00"
# Toolkits the drive port runs (ADR 0418); OneDrive and Dropbox join once verified.
DRIVE_TOOLKITS: frozenset[str] = frozenset({TOOLKIT})
FOLDER_MIME = "application/vnd.google-apps.folder"
PAGE_SIZE = 100
LIST_FIELDS = "nextPageToken,files(id,name,mimeType,size,modifiedTime)"


class Tools:
    FIND_FILE = "GOOGLEDRIVE_FIND_FILE"
    CREATE_FOLDER = "GOOGLEDRIVE_CREATE_FOLDER"
    UPLOAD_FILE = "GOOGLEDRIVE_UPLOAD_FILE"
    DOWNLOAD_FILE = "GOOGLEDRIVE_DOWNLOAD_FILE"


def quote(value: str) -> str:
    """A string literal for Drive's query language (backslash and single quote escaped)."""
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _find(data: Mapping[str, JsonValue], key: str, depth: int = 3) -> JsonValue | None:
    if key in data:
        return data[key]
    if depth <= 0:
        return None
    for value in data.values():
        if isinstance(value, dict):
            found = _find(value, key, depth - 1)
            if found is not None:
                return found
    return None


def result_id(data: Mapping[str, JsonValue]) -> str | None:
    value = _find(data, "id")
    return value if isinstance(value, str) and value else None


def _int(value: JsonValue | None) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _time(value: JsonValue | None) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_listing(data: Mapping[str, JsonValue]) -> DriveListing:
    raw = _find(data, "files")
    items: Sequence[JsonValue] = raw if isinstance(raw, list) else []
    folders: list[DriveFolder] = []
    files: list[DriveFile] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        file_id, name = item.get("id"), item.get("name")
        if not isinstance(file_id, str) or not isinstance(name, str):
            continue
        mime = item.get("mimeType")
        if mime == FOLDER_MIME:
            folders.append(DriveFolder(id=file_id, name=name))
            continue
        files.append(
            DriveFile(
                id=file_id,
                name=name,
                size=_int(item.get("size")),
                mime=mime if isinstance(mime, str) else None,
                modified_at=_time(item.get("modifiedTime")),
            )
        )
    token = _find(data, "nextPageToken")
    return DriveListing(
        folders=folders,
        files=files,
        next_page_token=token if isinstance(token, str) and token else None,
    )


def drive_toolkit_of(slug: str) -> str | None:
    """The drive toolkit a tool slug belongs to (`GOOGLEDRIVE_FIND_FILE` -> `googledrive`), if any."""
    prefix = slug.split("_", 1)[0].lower()
    return prefix if prefix in DRIVE_TOOLKITS else None


class DriveComposioClient(ComposioSDKClient):
    """The Composio SDK client for the drive steps: a slug is pinned only when it belongs to a
    drive toolkit and that toolkit has a pinned version (ADR 0108: never "latest"). Anything else,
    messaging slugs included, is refused before any request."""

    def _pin(self, slug: str) -> tuple[str, str]:
        toolkit = drive_toolkit_of(slug)
        version = self._versions.get(toolkit) if toolkit else None
        if toolkit is None or version is None:
            raise ComposioRejectedError(f"no pinned toolkit version for {slug}")
        return toolkit, version


class ComposioGoogleDrive:
    def __init__(self, composio: ComposioClient) -> None:
        self._composio = composio

    @property
    def provider(self) -> DriveProvider:
        return DriveProvider.GOOGLE_DRIVE

    async def _run(
        self, slug: str, account_id: str, arguments: dict[str, JsonValue], *, reads: bool
    ) -> ToolResult:
        try:
            result = await self._composio.execute(slug, account_id=account_id, arguments=arguments)
        except ComposioUnavailableError as exc:
            # A read that failed sent nothing anywhere; a write may have reached the drive.
            raise DriveUnavailableError(
                f"{slug}: unavailable", not_sent=reads or exc.not_sent
            ) from exc
        except ComposioRejectedError as exc:
            raise DriveRejectedError(f"{slug}: rejected") from exc
        if not result.successful:
            raise DriveRejectedError(f"{slug}: refused")
        return result

    async def list_folder(
        self, account_id: str, folder_id: str | None, *, page_token: str | None = None
    ) -> DriveListing:
        arguments: dict[str, JsonValue] = {
            "q": "trashed = false",
            "fields": LIST_FIELDS,
            "pageSize": PAGE_SIZE,
            "folder_id": folder_id or "root",
        }
        if page_token:
            arguments["pageToken"] = page_token
        result = await self._run(Tools.FIND_FILE, account_id, arguments, reads=True)
        return parse_listing(result.data)

    async def _find_named(
        self, account_id: str, parent_id: str | None, name: str, *, folder: bool
    ) -> str | None:
        kind = f"mimeType = {quote(FOLDER_MIME)}" if folder else f"mimeType != {quote(FOLDER_MIME)}"
        arguments: dict[str, JsonValue] = {
            "q": f"name = {quote(name)} and {kind} and trashed = false",
            "fields": LIST_FIELDS,
            "pageSize": 10,
            "folder_id": parent_id or "root",
        }
        result = await self._run(Tools.FIND_FILE, account_id, arguments, reads=True)
        listing = parse_listing(result.data)
        matches = (
            [f.id for f in listing.folders if f.name == name]
            if folder
            else [f.id for f in listing.files if f.name == name]
        )
        return matches[0] if matches else None

    async def find_folder(self, account_id: str, parent_id: str | None, name: str) -> str | None:
        return await self._find_named(account_id, parent_id, name, folder=True)

    async def find_file(self, account_id: str, folder_id: str, name: str) -> str | None:
        return await self._find_named(account_id, folder_id, name, folder=False)

    async def create_folder(self, account_id: str, parent_id: str | None, name: str) -> str:
        arguments: dict[str, JsonValue] = {"name": name}
        if parent_id:
            arguments["parent_id"] = parent_id
        result = await self._run(Tools.CREATE_FOLDER, account_id, arguments, reads=False)
        folder_id = result_id(result.data)
        if folder_id is None:
            raise DriveRejectedError(f"{Tools.CREATE_FOLDER}: no folder id")
        return folder_id

    async def upload_file(
        self, account_id: str, folder_id: str, *, name: str, mime: str, content: bytes
    ) -> str:
        try:
            staged = await self._composio.stage_file(
                tool_slug=Tools.UPLOAD_FILE,
                filename=name,
                mimetype=file_mimetype(mime),
                content=content,
            )
        except ComposioUnavailableError as exc:
            raise DriveUnavailableError("stage file: unavailable", not_sent=True) from exc
        except ComposioRejectedError as exc:
            raise DriveRejectedError("stage file: rejected") from exc
        result = await self._run(
            Tools.UPLOAD_FILE,
            account_id,
            {"file_to_upload": staged.as_argument(), "folder_to_upload_to": folder_id},
            reads=False,
        )
        file_id = result_id(result.data)
        if file_id is None:
            raise DriveRejectedError(f"{Tools.UPLOAD_FILE}: no file id")
        return file_id

    async def download_file(self, account_id: str, file_id: str, *, max_bytes: int) -> bytes:
        result = await self._run(Tools.DOWNLOAD_FILE, account_id, {"fileId": file_id}, reads=True)
        remote = find_remote_file(result.data)
        if remote is None:
            raise DriveRejectedError(f"{Tools.DOWNLOAD_FILE}: no file in the result")
        try:
            return await self._composio.download_file(remote, max_bytes=max_bytes)
        except ComposioUnavailableError as exc:
            raise DriveUnavailableError("download: unavailable", not_sent=True) from exc
        except ComposioRejectedError as exc:
            if str(exc) == "file too large":
                raise DriveFileTooLargeError("download: file too large") from exc
            raise DriveRejectedError("download: rejected") from exc
