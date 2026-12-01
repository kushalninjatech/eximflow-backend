"""Fixtures for workspace export and deletion (ADR 0068): fake storage/queue/scanner, fake vectors,
and a seeding helper that fills many tables in one workspace."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_object_storage, get_queue, get_upload_scanner
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.fake import FakeScanner
from app.clients.storage.fake import FakeStorage
from app.clients.vectors.fake import FakeVectorStore
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.db.vectors import VectorCollection, VectorRecord, VectorRepository
from app.repositories.data_rights import TenantPurgeRepository, data_rights_scope
from app.services.data_rights_service import DataRightsJobs, DataRightsSettings
from tests.integration.conftest import Workspace
from tests.integration.documents.conftest import extract, item, render
from tests.integration.links_support import new_purchase_order, new_sales_order, new_shipment
from tests.synthetic_documents import pdf

SETTINGS = DataRightsSettings(
    delete_grace=timedelta(days=14),
    export_ttl=timedelta(days=7),
    download_url_ttl=timedelta(minutes=15),
)


@pytest.fixture
def queue() -> FakeTaskQueue:
    return FakeTaskQueue()


@pytest.fixture
def storage() -> FakeStorage:
    return FakeStorage()


@pytest.fixture
def vectors() -> VectorRepository:
    return VectorRepository(FakeVectorStore())


@pytest.fixture
def app(app: FastAPI, queue: FakeTaskQueue, storage: FakeStorage) -> FastAPI:
    app.dependency_overrides[get_queue] = lambda: queue
    app.dependency_overrides[get_object_storage] = lambda: storage
    app.dependency_overrides[get_upload_scanner] = FakeScanner
    return app


def ctx_of(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


def jobs_for(ws: Workspace, storage: FakeStorage, vectors: VectorRepository) -> DataRightsJobs:
    return DataRightsJobs(data_rights_scope(ws.sessions), storage, vectors, SETTINGS)


async def counts(ws: Workspace) -> dict[str, int]:
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        return await TenantPurgeRepository(s).count_rows(ctx_of(ws))


async def _upload(
    client: httpx.AsyncClient, ws: Workspace, code: str, shipment: uuid.UUID, text: str
) -> dict[str, Any]:
    r = await client.post(
        "/api/v1/documents",
        files={"file": (f"{code}.pdf", pdf([(text, code)]), "application/pdf")},
        data={"document_type_code": code, "shipment_id": str(shipment)},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    return body


async def seed(
    client: httpx.AsyncClient, ws: Workspace, vectors: VectorRepository, storage: FakeStorage
) -> dict[str, Any]:
    """Parties, products, a shipment (tasks, timers, required documents), a sales and a purchase
    order, two documents (one statutory), a bank-detail field and vector points."""
    for starter in ("/api/v1/rule-packs/install-starter", "/api/v1/check-rules/install-starter"):
        r = await client.post(starter, headers=ws.headers())  # published rule packs (frozen)
        assert r.status_code == 200, r.text
    shipment = await new_shipment(client, ws)
    await new_sales_order(client, ws)
    await new_purchase_order(client, ws)
    invoice = await _upload(client, ws, "CI", shipment, f"Commercial invoice {ws.org}")
    msds = await _upload(client, ws, "MSDS", shipment, f"Safety data sheet {ws.org}")
    await render(ws, storage, invoice["id"])
    await extract(ws, invoice["id"], [item("payment.beneficiary_account", "DE00 1234 5678 9012")])
    ctx = ctx_of(ws)
    await vectors.upsert(
        ctx,
        VectorCollection.PRODUCTS,
        [VectorRecord(id=uuid.uuid4(), dense=[0.1, 0.2, 0.3, 0.4], payload={}) for _ in range(3)],
    )
    return {"shipment": shipment, "invoice": invoice, "msds": msds}
