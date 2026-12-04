"""Origin worksheet fixtures: the API sees the synthetic test agreement (never offered in
production), and documents can be uploaded with fake storage, queue and scanner."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import (
    get_object_storage,
    get_origin_agreements,
    get_queue,
    get_upload_scanner,
)
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.fake import FakeScanner
from app.clients.storage.fake import FakeStorage
from app.rules.origin.loader import load_agreements
from tests.integration.conftest import Workspace

API = "/api/v1"
SYNTHETIC = load_agreements(include_test=True)


@pytest.fixture
def app(app: FastAPI) -> FastAPI:
    app.dependency_overrides[get_origin_agreements] = lambda: SYNTHETIC
    queue, storage, scanner = FakeTaskQueue(), FakeStorage(), FakeScanner()
    app.dependency_overrides[get_queue] = lambda: queue
    app.dependency_overrides[get_object_storage] = lambda: storage
    app.dependency_overrides[get_upload_scanner] = lambda: scanner
    return app


def ok(r: httpx.Response, code: int = 200) -> dict[str, Any]:
    assert r.status_code == code, r.text
    data: dict[str, Any] = r.json()
    return data


def if_match(headers: dict[str, str], version: int) -> dict[str, str]:
    return {**headers, "If-Match": f'W/"{version}"'}


def error_code(r: httpx.Response) -> str:
    return str(r.json()["details"]["code"])


async def make_product(
    client: httpx.AsyncClient, ws: Workspace, *, hs_code: str | None = "29051100"
) -> str:
    tag = uuid.uuid4().hex[:6]
    body: dict[str, Any] = {
        "sku": f"MEOH-{tag}",
        "name": "Methanol (synthetic)",
        "category": "chemicals",
        "unit": "KGM",
    }
    if hs_code is not None:
        body.update(hs_code=hs_code, hs_country="IN")
    return str(ok(await client.post(f"{API}/products", json=body, headers=ws.headers()), 201)["id"])


async def make_party(client: httpx.AsyncClient, ws: Workspace) -> str:
    body = {
        "legal_name": f"Synthetic Feedstock Supplier {uuid.uuid4().hex[:6]}",
        "roles": ["supplier"],
        "country": "AE",
    }
    return str(ok(await client.post(f"{API}/parties", json=body, headers=ws.headers()), 201)["id"])
