"""Fixtures for cloud drives (ADR 0418) on the real test database: a fake Composio (connections),
an in-memory Google Drive, and fake storage, queue and scanner for documents."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import (
    get_composio_client,
    get_drive_clients,
    get_object_storage,
    get_queue,
    get_upload_scanner,
)
from app.clients.composio.fake import FakeComposioClient
from app.clients.drives.base import DriveProvider
from app.clients.drives.fake import FakeDrive
from app.clients.messaging.fake import FakeMessagingSender
from app.clients.queue.fake import FakeTaskQueue
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.clients.scanning.fake import FakeScanner
from app.clients.storage.fake import FakeStorage
from app.core.config import get_settings
from app.services.delivery_service import DocumentAttachments
from app.services.drive_service import SAVE_KIND, DriveSaveSender
from app.services.outbox_dispatcher import DispatchReport, DispatchSettings, OutboxDispatcher
from tests.integration.conftest import Workspace
from tests.synthetic_documents import pdf

API = "/api/v1"
DRIVES = f"{API}/integrations/drives"


@dataclass
class Rig:
    composio: FakeComposioClient
    drive: FakeDrive
    storage: FakeStorage
    scanner: FakeScanner


@pytest.fixture
def rig(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> Rig:
    monkeypatch.setattr(get_settings(), "composio_auth_configs", {"google_drive": "ac_gdrive"})
    r = Rig(FakeComposioClient(), FakeDrive(), FakeStorage(), FakeScanner())
    app.dependency_overrides[get_composio_client] = lambda: r.composio
    app.dependency_overrides[get_drive_clients] = lambda: {DriveProvider.GOOGLE_DRIVE: r.drive}
    app.dependency_overrides[get_object_storage] = lambda: r.storage
    app.dependency_overrides[get_upload_scanner] = lambda: r.scanner
    queue = FakeTaskQueue()
    app.dependency_overrides[get_queue] = lambda: queue
    return r


async def ok(r: httpx.Response, code: int = 200) -> Any:
    assert r.status_code == code, r.text
    return r.json() if r.content else None


def problem_code(r: httpx.Response, status: int) -> str:
    assert r.status_code == status, r.text
    details = r.json().get("details") or {}
    return str(details.get("code"))


async def connect(client: httpx.AsyncClient, ws: Workspace, rig: Rig) -> dict[str, Any]:
    """A connected Google Drive with an `EximFlow` root folder; returns the connection."""
    start = await ok(
        await client.post(DRIVES, json={"provider": "google_drive"}, headers=ws.headers()), 201
    )
    rig.composio.activate(account_of(rig, start["connection_id"], ws))
    root = rig.drive.add_folder(account_of(rig, start["connection_id"], ws), "EximFlow")
    listed = await ok(await client.get(DRIVES, headers=ws.headers()))
    connection = listed["providers"][0]["connection"]
    r = await client.patch(
        f"{DRIVES}/{connection['id']}",
        json={"root_folder_id": root, "root_folder_name": "EximFlow"},
        headers={**ws.headers(), "If-Match": f'W/"{connection["version"]}"'},
    )
    return dict(await ok(r))


def account_of(rig: Rig, connection_id: str, ws: Workspace) -> str:
    """Composio's account id for the connection (the fake records which tenant made it)."""
    accounts = [a for a, user in rig.composio.users.items() if user == str(ws.tenant_id)]
    assert accounts, connection_id
    return accounts[-1]


async def upload(
    client: httpx.AsyncClient,
    ws: Workspace,
    *,
    shipment_id: str,
    code: str,
    number: str,
    replaces: str | None = None,
    text: str = "page",
) -> dict[str, Any]:
    data = {"shipment_id": shipment_id, "document_type_code": code, "doc_number": number}
    if replaces:
        data = {"replaces_document_id": replaces, "doc_number": number}
    r = await client.post(
        f"{API}/documents",
        files={
            "file": (f"{code.lower()}.pdf", pdf([[f"{code} {number} {text}"]]), "application/pdf")
        },
        data=data,
        headers=ws.headers(),
    )
    return dict(await ok(r, 201))


async def finalize(client: httpx.AsyncClient, ws: Workspace, document_id: str) -> None:
    await ok(await client.post(f"{API}/documents/{document_id}/finalize", headers=ws.headers()))


def dispatcher(ws: Workspace, rig: Rig) -> OutboxDispatcher:
    sender = DriveSaveSender(
        ws.sessions,
        {DriveProvider.GOOGLE_DRIVE: rig.drive},
        DocumentAttachments(ws.sessions, rig.storage),
    )
    return OutboxDispatcher.on_sessions(
        ws.sessions,
        FakeMessagingSender(),
        MemoryRateLimiter(),
        # Retries are due at once, so a test can dispatch twice in a row.
        settings=DispatchSettings(backoff_base_s=0, backoff_cap_s=0),
        rand=lambda: 0.0,
        actions={SAVE_KIND: sender},
    )


async def dispatch(ws: Workspace, rig: Rig) -> DispatchReport:
    return await dispatcher(ws, rig).dispatch_tenant(ws.tenant_id)
