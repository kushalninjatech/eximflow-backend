"""Fixtures for the record framework on the real test database: fake storage, task queue and
scanner; builders for synthetic records through the API."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app.api.deps import get_object_storage, get_queue, get_upload_scanner
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.fake import FakeScanner
from app.clients.storage.fake import FakeStorage
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from tests.integration.conftest import Workspace

API = "/api/v1"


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


def ctx_for(ws: Workspace, actor: uuid.UUID | None = None) -> TenantContext:
    return TenantContext(
        tenant_id=ws.tenant_id,
        actor_type=ActorType.HUMAN if actor else ActorType.SYSTEM,
        actor_id=actor,
    )


async def ok(r: httpx.Response, status: int = 200) -> dict[str, Any]:
    assert r.status_code == status, r.text
    data: dict[str, Any] = r.json()
    return data


async def party(
    client: httpx.AsyncClient, ws: Workspace, name: str | None = None, **kw: Any
) -> dict[str, Any]:
    body = {
        "legal_name": name or f"Synthetic Trading {uuid.uuid4().hex[:6]}",
        "roles": kw.pop("roles", ["customer"]),
        "country": kw.pop("country", "DE"),
        **kw,
    }
    return await ok(await client.post(f"{API}/parties", json=body, headers=ws.headers()), 201)


async def product(
    client: httpx.AsyncClient, ws: Workspace, sku: str | None = None
) -> dict[str, Any]:
    body = {
        "sku": sku or f"SKU-{uuid.uuid4().hex[:6]}",
        "name": "Synthetic resin",
        "category": "chemicals",
        "unit": "KGM",
    }
    return await ok(await client.post(f"{API}/products", json=body, headers=ws.headers()), 201)


async def shipment(
    client: httpx.AsyncClient, ws: Workspace, customer_id: str | None = None, **kw: Any
) -> dict[str, Any]:
    cid = customer_id or (await party(client, ws))["id"]
    body = {
        "customer_id": cid,
        "destination_country": "DE",
        "origin_country": "IN",
        "pol": "INNSA",
        "pod": "DEHAM",
        "incoterm": "CIF",
        "incoterm_place": "Hamburg",
        "payment_method": "lc_sight",
        **kw,
    }
    return await ok(await client.post(f"{API}/shipments", json=body, headers=ws.headers()), 201)


async def quotation(
    client: httpx.AsyncClient,
    ws: Workspace,
    customer_id: str,
    product_id: str | None = None,
) -> dict[str, Any]:
    body = {
        "customer_id": customer_id,
        "currency": "USD",
        "incoterm": "FOB",
        "incoterm_place": "Nhava Sheva",
        "lines": [
            {
                "product_id": product_id,
                "description": "Synthetic resin, 25 kg bags",
                "quantity": "1000",
                "unit": "KGM",
                "unit_price": "1.2500",
            }
        ],
    }
    return await ok(
        await client.post(f"{API}/orders/quotations", json=body, headers=ws.headers()), 201
    )


async def member_id(ws: Workspace, headers: dict[str, str]) -> uuid.UUID:
    """The user id behind a member's auth headers."""
    subject = headers["Authorization"].rsplit(":", 1)[1]
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        row = (
            await s.execute(
                text("SELECT user_id FROM auth_identities WHERE subject = :s"), {"s": subject}
            )
        ).scalar_one()
    return uuid.UUID(str(row))


async def rows(ws: Workspace, sql: str, **params: Any) -> Sequence[Any]:
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        return (await s.execute(text(sql), params)).all()
