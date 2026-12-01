"""No N+1 queries on list endpoints (M12): the number of SQL statements a list request runs must not
grow with the number of rows it returns. Each endpoint is measured with a few rows and again with
many more; the counts must be equal."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import event, insert
from sqlalchemy.ext.asyncio import AsyncEngine

from app.clients.storage.fake import FakeStorage
from app.core import clock
from app.core.constants import ActorType
from app.core.integration_constants import (
    IntegrationProvider,
    LinkStatus,
    MessageDirection,
    ThreadChannel,
)
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.message import Message, MessageThread
from tests.integration.conftest import Workspace
from tests.integration.links_support import new_purchase_order, new_sales_order, new_shipment

P = "/api/v1"


@contextmanager
def counting(engine: AsyncEngine) -> Iterator[list[str]]:
    statements: list[str] = []

    def record(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)


async def _threads(ws: Workspace, n: int, shipment: uuid.UUID) -> None:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    now = clock.now()
    async with tenant_session(ctx, ws.sessions) as s:
        for _ in range(n):
            thread_id = uuid.uuid4()
            await s.execute(
                insert(MessageThread).values(
                    id=thread_id,
                    tenant_id=ws.tenant_id,
                    channel=ThreadChannel.EMAIL.value,
                    provider=IntegrationProvider.GMAIL.value,
                    subject="Synthetic thread",
                    shipment_id=shipment,
                    link_status=LinkStatus.LINKED.value,
                    last_message_at=now,
                )
            )
            await s.execute(
                insert(Message).values(
                    tenant_id=ws.tenant_id,
                    thread_id=thread_id,
                    channel=ThreadChannel.EMAIL.value,
                    provider=IntegrationProvider.GMAIL.value,
                    direction=MessageDirection.INBOUND.value,
                    provider_message_id=f"m-{uuid.uuid4().hex}",
                    sent_at=now,
                )
            )


Seeder = Callable[[httpx.AsyncClient, Workspace, int], Awaitable[None]]


async def _shipments(client: httpx.AsyncClient, ws: Workspace, n: int) -> None:
    for _ in range(n):
        await new_shipment(client, ws)


async def _parties(client: httpx.AsyncClient, ws: Workspace, n: int) -> None:
    for i in range(n):
        r = await client.post(
            f"{P}/parties",
            json={
                "legal_name": f"Synthetic Party {uuid.uuid4().hex[:6]} {i}",
                "roles": ["customer"],
                "country": "DE",
            },
            headers=ws.headers(),
        )
        assert r.status_code == 201, r.text


async def _products(client: httpx.AsyncClient, ws: Workspace, n: int) -> None:
    for _ in range(n):
        r = await client.post(
            f"{P}/products",
            json={"sku": f"SKU-{uuid.uuid4().hex[:8]}", "name": "Synthetic goods", "unit": "KGM"},
            headers=ws.headers(),
        )
        assert r.status_code == 201, r.text


async def _sales_orders(client: httpx.AsyncClient, ws: Workspace, n: int) -> None:
    for _ in range(n):
        await new_sales_order(client, ws)


async def _purchase_orders(client: httpx.AsyncClient, ws: Workspace, n: int) -> None:
    for _ in range(n):
        await new_purchase_order(client, ws)


async def _inbox(client: httpx.AsyncClient, ws: Workspace, n: int) -> None:
    await _threads(ws, n, await new_shipment(client, ws))


async def _documents(client: httpx.AsyncClient, ws: Workspace, n: int) -> None:
    from tests.synthetic_documents import pdf

    shipment = await new_shipment(client, ws)
    for i in range(n):
        r = await client.post(
            f"{P}/documents",
            files={"file": (f"d{i}.pdf", pdf([(f"Invoice {uuid.uuid4()}",)]), "application/pdf")},
            data={"document_type_code": "CI", "shipment_id": str(shipment)},
            headers=ws.headers(),
        )
        assert r.status_code == 201, r.text


_FROM = (clock.now() - timedelta(days=30)).date().isoformat()
_TO = (clock.now() + timedelta(days=120)).date().isoformat()

CASES: list[tuple[str, Seeder]] = [
    (f"{P}/shipments?limit=100", _shipments),
    (f"{P}/shipments?limit=100&group_by=phase", _shipments),
    (f"{P}/shipments?limit=100&group_by=money&ops=planning", _shipments),
    (f"{P}/parties?limit=100", _parties),
    (f"{P}/products?limit=100", _products),
    (f"{P}/orders/sales-orders?limit=100", _sales_orders),
    (f"{P}/inbox/threads?limit=100", _inbox),
    (f"{P}/documents?limit=100", _documents),
    (f"{P}/activity?limit=100", _parties),
    (f"{P}/audit?limit=100", _parties),
    (f"{P}/shipments/timeline?from={_FROM}&to={_TO}", _shipments),
    (f"{P}/shipments/map", _shipments),
    (f"{P}/orders/purchase-orders?limit=100", _purchase_orders),
]


@pytest.fixture
def app(app: Any) -> Any:
    from app.api.deps import get_object_storage, get_queue, get_upload_scanner
    from app.clients.queue.fake import FakeTaskQueue
    from app.clients.scanning.fake import FakeScanner

    storage, queue, scanner = FakeStorage(), FakeTaskQueue(), FakeScanner()
    app.dependency_overrides[get_object_storage] = lambda: storage
    app.dependency_overrides[get_queue] = lambda: queue
    app.dependency_overrides[get_upload_scanner] = lambda: scanner
    return app


@pytest.mark.parametrize(("url", "seed"), CASES, ids=[c[0].split("?")[0] for c in CASES])
async def test_list_queries_do_not_grow_with_rows(
    client: httpx.AsyncClient, ws: Workspace, api_engine: AsyncEngine, url: str, seed: Seeder
) -> None:
    await seed(client, ws, 2)
    with counting(api_engine) as few:
        r = await client.get(url, headers=ws.headers())
    assert r.status_code == 200, r.text
    await seed(client, ws, 10)
    with counting(api_engine) as many:
        r = await client.get(url, headers=ws.headers())
    assert r.status_code == 200, r.text
    assert len(many) == len(few), "\n".join(many)
