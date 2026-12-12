"""In-memory drive for tests and credential-free local runs (refused outside dev/test).

A tree of folders and files per connected account. It behaves like the real port: names are
matched exactly, uploads are never idempotent (the caller finds before uploading again), and
scripted failures can be queued per step.
"""

from __future__ import annotations

import hashlib
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.clients.composio.base import ComposioRejectedError, StagedFile
from app.clients.composio.fake import FakeComposioClient, FakeStaged
from app.clients.drives.base import (
    DriveFile,
    DriveFileTooLargeError,
    DriveFolder,
    DriveListing,
    DriveProvider,
    DriveRejectedError,
)
from app.clients.drives.composio import drive_toolkit_of

ROOT = "root"


@dataclass
class FakeNode:
    id: str
    name: str
    parent: str
    folder: bool
    content: bytes = b""
    mime: str | None = None


@dataclass
class FakeDrive:
    provider_value: DriveProvider = DriveProvider.GOOGLE_DRIVE
    nodes: dict[str, dict[str, FakeNode]] = field(default_factory=dict)  # account -> id -> node
    # Failures to raise from the next call of a step ("upload", "create_folder", "list", ...).
    failures: dict[str, deque[Exception]] = field(default_factory=dict)
    uploads: list[tuple[str, str, str]] = field(default_factory=list)  # (account, folder, name)
    upload_limit: int | None = None
    page_size: int = 100
    _seq: int = 0

    @property
    def provider(self) -> DriveProvider:
        return self.provider_value

    # ---------------------------------------------------------------- test helpers

    def fail(self, step: str, *errors: Exception) -> None:
        self.failures.setdefault(step, deque()).extend(errors)

    def _maybe_fail(self, step: str) -> None:
        queue = self.failures.get(step)
        if queue:
            raise queue.popleft()

    def _tree(self, account_id: str) -> dict[str, FakeNode]:
        return self.nodes.setdefault(account_id, {})

    def _new_id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}_{self._seq:04d}"

    def add_folder(self, account_id: str, name: str, parent: str | None = None) -> str:
        node = FakeNode(self._new_id("fld"), name, parent or ROOT, folder=True)
        self._tree(account_id)[node.id] = node
        return node.id

    def add_file(
        self,
        account_id: str,
        name: str,
        content: bytes,
        *,
        parent: str | None = None,
        mime: str = "application/pdf",
    ) -> str:
        node = FakeNode(self._new_id("fil"), name, parent or ROOT, False, content, mime)
        self._tree(account_id)[node.id] = node
        return node.id

    def path_of(self, account_id: str, node_id: str) -> str:
        tree = self._tree(account_id)
        parts: list[str] = []
        current = node_id
        while current != ROOT:
            node = tree[current]
            parts.append(node.name)
            current = node.parent
        return "/" + "/".join(reversed(parts))

    def files_under(self, account_id: str) -> dict[str, bytes]:
        """Every file's path and bytes (test helper)."""
        return {
            self.path_of(account_id, n.id): n.content
            for n in self._tree(account_id).values()
            if not n.folder
        }

    # ---------------------------------------------------------------- the port

    def _children(self, account_id: str, parent: str | None) -> list[FakeNode]:
        tree = self._tree(account_id)
        key = parent or ROOT
        if key != ROOT and key not in tree:
            raise DriveRejectedError("folder not found")
        return [n for n in tree.values() if n.parent == key]

    async def list_folder(
        self, account_id: str, folder_id: str | None, *, page_token: str | None = None
    ) -> DriveListing:
        self._maybe_fail("list")
        children = self._children(account_id, folder_id)
        start = int(page_token) if page_token else 0
        page = children[start : start + self.page_size]
        more = start + self.page_size < len(children)
        return DriveListing(
            folders=[DriveFolder(n.id, n.name) for n in page if n.folder],
            files=[
                DriveFile(
                    n.id,
                    n.name,
                    size=len(n.content),
                    mime=n.mime,
                    modified_at=datetime(2026, 12, 1, tzinfo=UTC),
                )
                for n in page
                if not n.folder
            ],
            next_page_token=str(start + self.page_size) if more else None,
        )

    async def find_folder(self, account_id: str, parent_id: str | None, name: str) -> str | None:
        self._maybe_fail("find")
        found = [n.id for n in self._children(account_id, parent_id) if n.folder and n.name == name]
        return found[0] if found else None

    async def create_folder(self, account_id: str, parent_id: str | None, name: str) -> str:
        self._maybe_fail("create_folder")
        self._children(account_id, parent_id)  # the parent must exist
        return self.add_folder(account_id, name, parent_id)

    async def find_file(self, account_id: str, folder_id: str, name: str) -> str | None:
        self._maybe_fail("find")
        found = [
            n.id for n in self._children(account_id, folder_id) if not n.folder and n.name == name
        ]
        return found[0] if found else None

    async def upload_file(
        self, account_id: str, folder_id: str, *, name: str, mime: str, content: bytes
    ) -> str:
        if self.upload_limit is not None and len(content) > self.upload_limit:
            raise DriveFileTooLargeError("upload: file too large")
        self._maybe_fail("upload")
        self._children(account_id, folder_id)
        self.uploads.append((account_id, folder_id, name))
        file_id = self.add_file(account_id, name, content, parent=folder_id, mime=mime)
        self._maybe_fail("after_upload")  # the file landed, but the answer was lost
        return file_id

    async def download_file(self, account_id: str, file_id: str, *, max_bytes: int) -> bytes:
        self._maybe_fail("download")
        node = self._tree(account_id).get(file_id)
        if node is None or node.folder:
            raise DriveRejectedError("file not found")
        if len(node.content) > max_bytes:
            raise DriveFileTooLargeError("download: file too large")
        return node.content


@dataclass
class FakeDriveComposioClient(FakeComposioClient):
    """The in-memory Composio as the drive steps see it: like `DriveComposioClient`, a file is
    staged only for a drive toolkit's tool (the shared fake knows the messaging toolkits only)."""

    async def stage_file(
        self, *, tool_slug: str, filename: str, mimetype: str, content: bytes
    ) -> StagedFile:
        toolkit = drive_toolkit_of(tool_slug)
        if toolkit is None:
            raise ComposioRejectedError(f"no pinned toolkit version for {tool_slug}")
        if "/" not in mimetype:
            raise ComposioRejectedError("mimetype must contain '/'")
        if self.stage_failures:
            raise self.stage_failures.popleft()
        digest = hashlib.md5(content, usedforsecurity=False).hexdigest()
        staged = StagedFile(
            name=filename,
            mimetype=mimetype,
            s3key=f"projects/fake/requests/{toolkit}/{tool_slug}/{digest}-{len(self.staged)}",
        )
        self.staged.append(FakeStaged(tool_slug, toolkit, staged, content))
        return staged
