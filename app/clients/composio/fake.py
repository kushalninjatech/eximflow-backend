"""In-memory Composio for tests and credential-free local runs (refused outside dev/test)."""

from __future__ import annotations

import hashlib
from collections import deque
from dataclasses import dataclass, field

from pydantic import JsonValue

from app.clients.composio.base import (
    AccountState,
    ComposioRejectedError,
    ConnectionLink,
    RemoteFile,
    StagedFile,
    ToolResult,
    toolkit_of,
)
from app.core.ids import new_id


@dataclass
class FakeCall:
    slug: str
    account_id: str
    arguments: dict[str, JsonValue]


@dataclass
class FakeStaged:
    tool_slug: str
    toolkit: str
    file: StagedFile
    content: bytes


@dataclass
class FakeComposioClient:
    accounts: dict[str, AccountState] = field(default_factory=dict)
    users: dict[str, str] = field(default_factory=dict)  # account id -> user id
    triggers: dict[str, tuple[str, str]] = field(default_factory=dict)  # id -> (slug, account)
    executed: list[FakeCall] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    # Scripted tool results per slug; default is a success with an id.
    results: dict[str, deque[ToolResult | Exception]] = field(default_factory=dict)
    # Files uploaded with `stage_file`, and failures to raise from the next uploads.
    staged: list[FakeStaged] = field(default_factory=list)
    stage_failures: deque[Exception] = field(default_factory=deque)
    # Files tools "return" (s3url -> bytes) for `download_file`, and every url fetched.
    remote_files: dict[str, bytes | Exception] = field(default_factory=dict)
    downloads: list[str] = field(default_factory=list)

    async def create_connect_link(
        self, *, user_id: str, auth_config_id: str, callback_url: str | None
    ) -> ConnectionLink:
        account_id = f"ca_{new_id().hex[:16]}"
        self.accounts[account_id] = AccountState(
            account_id=account_id, status="INITIATED", toolkit=auth_config_id
        )
        self.users[account_id] = user_id
        return ConnectionLink(
            account_id=account_id,
            redirect_url=f"https://connect.composio.example/link/{account_id}",
            status="INITIATED",
        )

    def activate(self, account_id: str) -> None:
        """Test helper: the person finished signing in."""
        state = self.accounts[account_id]
        self.accounts[account_id] = state.model_copy(update={"status": "ACTIVE"})

    async def get_account(self, account_id: str) -> AccountState:
        try:
            return self.accounts[account_id]
        except KeyError:
            raise ComposioRejectedError("unknown connected account") from None

    async def delete_account(self, account_id: str) -> None:
        self.deleted.append(account_id)
        self.accounts.pop(account_id, None)

    async def create_trigger(
        self, *, slug: str, account_id: str, config: dict[str, JsonValue]
    ) -> str:
        if account_id not in self.accounts:
            raise ComposioRejectedError("unknown connected account")
        trigger_id = f"ti_{new_id().hex[:12]}"
        self.triggers[trigger_id] = (slug, account_id)
        return trigger_id

    def push(self, slug: str, *results: ToolResult | Exception) -> None:
        self.results.setdefault(slug, deque()).extend(results)

    async def execute(
        self, slug: str, *, account_id: str, arguments: dict[str, JsonValue]
    ) -> ToolResult:
        self.executed.append(FakeCall(slug, account_id, dict(arguments)))
        queue = self.results.get(slug)
        if queue:
            item = queue.popleft()
            if isinstance(item, Exception):
                raise item
            return item
        return ToolResult(successful=True, data={"id": f"msg_{len(self.executed)}"})

    async def stage_file(
        self, *, tool_slug: str, filename: str, mimetype: str, content: bytes
    ) -> StagedFile:
        toolkit = toolkit_of(tool_slug)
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

    def serve(self, url: str, content: bytes | Exception) -> RemoteFile:
        """Test helper: a file a tool result points at."""
        self.remote_files[url] = content
        return RemoteFile(s3url=url)

    async def download_file(self, file: RemoteFile, *, max_bytes: int) -> bytes:
        self.downloads.append(file.s3url)
        content = self.remote_files.get(file.s3url)
        if content is None:
            raise ComposioRejectedError("download 404")
        if isinstance(content, Exception):
            raise content
        if len(content) > max_bytes:
            raise ComposioRejectedError("file too large")
        return content
