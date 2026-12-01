"""Fixtures for customs, LC and bank (C4) on the real test database: fake storage, queue and
scanner; synthetic shipments, parties and documents built through the API."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_object_storage, get_queue, get_upload_scanner
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.fake import FakeScanner
from app.clients.storage.fake import FakeStorage
from app.core import clock
from tests.integration.conftest import Workspace
from tests.integration.shipments.conftest import make_party, make_shipment, waive_all
from tests.synthetic_documents import pdf

API = "/api/v1"
TODAY = clock.now().date()
SB_DATE = TODAY - timedelta(days=3)
LUT_ARN = "AD2704260012345"

__all__ = ["make_party", "make_shipment", "waive_all"]


@pytest.fixture
def queue() -> FakeTaskQueue:
    return FakeTaskQueue()


@pytest.fixture
def storage() -> FakeStorage:
    return FakeStorage()


@pytest.fixture
def app(app: FastAPI, queue: FakeTaskQueue, storage: FakeStorage) -> FastAPI:
    app.dependency_overrides[get_queue] = lambda: queue
    app.dependency_overrides[get_object_storage] = lambda: storage
    app.dependency_overrides[get_upload_scanner] = lambda: FakeScanner()
    return app


def match(version: int) -> dict[str, str]:
    return {"If-Match": f'W/"{version}"'}


async def ok(r: httpx.Response, status: int = 200) -> dict[str, Any]:
    assert r.status_code == status, r.text
    data: dict[str, Any] = r.json()
    return data


def code(r: httpx.Response) -> str | None:
    details = r.json().get("details") or {}
    value = details.get("code")
    return str(value) if value is not None else None


async def broker(client: httpx.AsyncClient, ws: Workspace, name: str = "Synthetic CHA") -> str:
    return await make_party(client, ws, name=name, roles=["customs_broker"], country="IN")


async def upload(
    client: httpx.AsyncClient, ws: Workspace, shipment_id: str | None = None, text: str = ""
) -> dict[str, Any]:
    """A document stored through `/documents` (a file we already hold)."""
    data = {"shipment_id": shipment_id} if shipment_id else {}
    r = await client.post(
        f"{API}/documents",
        files={
            "file": ("doc.pdf", pdf([[text or f"synthetic {uuid.uuid4()}"]]), "application/pdf")
        },
        data=data,
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    return dict(r.json()["document"]) if "document" in r.json() else dict(r.json())


async def add_checklist(
    client: httpx.AsyncClient,
    ws: Workspace,
    shipment_id: str,
    text: str | None = None,
    *,
    headers: dict[str, str] | None = None,
    **form: str,
) -> httpx.Response:
    files = (
        {"file": ("checklist.pdf", pdf([[text]]), "application/pdf")} if text is not None else None
    )
    return await client.post(
        f"{API}/shipments/{shipment_id}/customs-job/checklists",
        files=files,
        data=form or None,
        headers=headers or ws.headers(),
    )


def sb_body(shipment_id: str, **overrides: Any) -> dict[str, Any]:
    """A valid Indian shipping bill (synthetic)."""
    body: dict[str, Any] = {
        "shipment_id": shipment_id,
        "type_code": "SHIPPING_BILL",
        "number": f"{uuid.uuid4().int % 10_000_000:07d}",
        "declaration_date": SB_DATE.isoformat(),
        "customs_office": "INNSA1",
        "currency": "USD",
        "value": "45000.50",
        "exchange_rate": "84.10",
        "data": {"sb_type": "drawback", "igst_status": "lut", "lut_arn": LUT_ARN},
        "lines": [
            {
                "description": "Synthetic resin, 25 kg bags",
                "tariff_code": "39073000",
                "quantity": "20000",
                "quantity_unit": "KGM",
                "value": "45000.50",
                "data": {"scheme_code": "19", "rodtep": True, "drawback_serial_no": "390701"},
            }
        ],
    }
    body.update(overrides)
    return body


async def declaration(
    client: httpx.AsyncClient, ws: Workspace, shipment_id: str, **overrides: Any
) -> dict[str, Any]:
    r = await client.post(
        f"{API}/customs-declarations", json=sb_body(shipment_id, **overrides), headers=ws.headers()
    )
    return await ok(r, 201)


async def event(
    client: httpx.AsyncClient,
    ws: Workspace,
    declaration_id: str,
    kind: str,
    on: date = SB_DATE,
    ref: str | None = None,
) -> httpx.Response:
    body: dict[str, Any] = {"kind": kind, "date": on.isoformat()}
    if ref is not None:
        body["ref"] = ref
    return await client.post(
        f"{API}/customs-declarations/{declaration_id}/events", json=body, headers=ws.headers()
    )


async def shipment_states(
    client: httpx.AsyncClient, ws: Workspace, shipment_id: str
) -> dict[str, str]:
    d = await ok(await client.get(f"{API}/shipments/{shipment_id}", headers=ws.headers()))
    return {k: str(v["state"]) for k, v in d["tracks"].items()}
