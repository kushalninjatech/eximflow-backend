"""List exports of price lists and the new product columns (record framework exports, ADR 0076;
ADRs 0082-0083)."""

from __future__ import annotations

import csv
import io
import uuid
from datetime import timedelta

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_object_storage, get_queue
from app.clients.queue.fake import FakeTaskQueue
from app.clients.storage.fake import FakeStorage
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.repositories.export import export_scope
from app.services.export_service import ExportJobs, ExportSettings
from tests.integration.conftest import Workspace
from tests.integration.products.support import API, line, ok, price_list, product, save_lines

pytestmark = pytest.mark.asyncio
SETTINGS = ExportSettings(
    max_rows=5000, ttl=timedelta(days=7), signed_url_ttl=timedelta(minutes=15), batch_size=100
)


@pytest.fixture
def storage() -> FakeStorage:
    return FakeStorage()


@pytest.fixture
def app(app: FastAPI, storage: FakeStorage) -> FastAPI:
    app.dependency_overrides[get_queue] = lambda: FakeTaskQueue()
    app.dependency_overrides[get_object_storage] = lambda: storage
    return app


async def _csv(ws: Workspace, storage: FakeStorage, export_id: str) -> list[list[str]]:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    assert (
        await ExportJobs(export_scope(ws.sessions), storage, SETTINGS).run(
            ctx, uuid.UUID(export_id)
        )
        == "ready"
    )
    data = (await storage.get(ctx, f"exports/{export_id}.csv")).decode("utf-8-sig")
    return list(csv.reader(io.StringIO(data)))


async def test_export_price_lists_with_status_filter(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    p = await product(client, ws)
    active = await price_list(client, ws, name="Active list")
    await save_lines(client, ws, active, [line(p["id"])], activate=True)
    await price_list(client, ws, name="Draft list")
    job = await ok(
        await client.post(
            f"{API}/exports",
            json={
                "resource": "price_lists",
                "filters": {"status": ["active"]},
                "columns": ["ref", "name", "status", "currency", "valid_from", "countries"],
            },
            headers=ws.headers(),
        ),
        202,
    )
    assert job["resource_label"] == "Price lists"
    rows = await _csv(ws, storage, job["id"])
    assert rows[0] == ["Number", "Name", "Status", "Currency", "Valid from", "Countries"]
    assert rows[1][:4] == [active["ref"], "Active list", "active", "USD"]
    assert len(rows) == 2
    viewer = await ws.add_member(Role.VIEWER)
    r = await client.post(f"{API}/exports", json={"resource": "price_lists"}, headers=viewer)
    assert r.status_code == 202, r.text


async def test_export_products_with_new_columns(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage
) -> None:
    await product(client, ws, cas_number="67-64-1", grade="Tech", customs_description="Acetone")
    job = await ok(
        await client.post(
            f"{API}/exports",
            json={
                "resource": "products",
                "columns": ["sku", "cas_number", "grade", "customs_description"],
            },
            headers=ws.headers(),
        ),
        202,
    )
    rows = await _csv(ws, storage, job["id"])
    assert rows[0] == ["SKU", "CAS number", "Grade", "Customs description"]
    assert rows[1][1:] == ["67-64-1", "Tech", "Acetone"]
