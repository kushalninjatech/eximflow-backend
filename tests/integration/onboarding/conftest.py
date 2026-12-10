"""Fixtures for the onboarding import API and dispatcher (#682): fake storage, task queue and
scanner on the real test database, synthetic files, and helpers to run the queued tasks."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app.api.deps import get_object_storage, get_queue, get_upload_scanner
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.fake import MARKER, FakeScanner
from app.clients.storage.fake import FakeStorage
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from tests.integration.conftest import Workspace

API = "/api/v1/onboarding-imports"

PDF = b"%PDF-1.4\n% synthetic invoice INV-2025-118\n1 0 obj << >> endobj\ntrailer\n%%EOF\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
TIFF = b"II*\x00" + b"\x00" * 64
XLSX = b"PK\x03\x04" + b"synthetic workbook" * 4
CSV = b"name,country\nNorthwind Trading GmbH,DE\n"
TALLY = (
    b'<?xml version="1.0"?>\n<ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST>'
    b'</HEADER><BODY><DATA><TALLYMESSAGE><LEDGER NAME="Northwind"/></TALLYMESSAGE>'
    b"</DATA></BODY></ENVELOPE>\n"
)
OTHER_XML = b'<?xml version="1.0"?>\n<catalog><item>synthetic</item></catalog>\n'
DOCX = b"PK\x03\x04 synthetic word document"
INFECTED = b"%PDF-1.4\n" + MARKER + b"\n%%EOF\n"


@pytest.fixture
def queue() -> FakeTaskQueue:
    return FakeTaskQueue()


@pytest.fixture
def storage() -> FakeStorage:
    return FakeStorage()


@pytest.fixture
def scanner() -> FakeScanner:
    return FakeScanner()


@pytest.fixture
def app(app: FastAPI, queue: FakeTaskQueue, storage: FakeStorage, scanner: FakeScanner) -> FastAPI:
    app.dependency_overrides[get_queue] = lambda: queue
    app.dependency_overrides[get_object_storage] = lambda: storage
    app.dependency_overrides[get_upload_scanner] = lambda: scanner
    return app


def system_ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


def ok(r: httpx.Response, status: int = 200) -> Any:
    assert r.status_code == status, r.text
    return r.json()


def code(r: httpx.Response) -> str | None:
    details = r.json().get("details") or {}
    value = details.get("code")
    return str(value) if value is not None else None


async def new_batch(
    client: httpx.AsyncClient, ws: Workspace, name: str = "Last year's export files"
) -> dict[str, Any]:
    data: dict[str, Any] = ok(
        await client.post(API, json={"name": name}, headers=ws.headers()), 201
    )
    return data


async def upload(
    client: httpx.AsyncClient,
    ws: Workspace,
    batch_id: str,
    files: list[tuple[str, bytes]],
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    parts = [("files", (name, data, "application/octet-stream")) for name, data in files]
    return await client.post(
        f"{API}/{batch_id}/files", files=parts, headers=headers or ws.headers()
    )


async def rows(ws: Workspace, sql: str, **params: Any) -> list[Any]:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        return list((await s.execute(text(sql), params)).all())


async def events(ws: Workspace, batch_id: str | uuid.UUID, type_: str) -> list[dict[str, Any]]:
    found = await rows(
        ws,
        "SELECT payload FROM domain_events WHERE subject_id = :id AND type = :type",
        id=uuid.UUID(str(batch_id)),
        type=type_,
    )
    return [r[0] for r in found]
