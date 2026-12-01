"""P1-W1 platform-access acceptance, AI off (ADR 0145-0147), as one flow over the API:

1. The owner creates the custom role "Sales without costs" and gives it to a salesperson, who
   then sees no cost, margin or supplier anywhere: quotations, sales and purchase orders, the
   purchase order board, cost sheets, supplier-cost documents, search and lookup, record history,
   export columns and the export file itself.
2. An API key with only `shipments:read` lists shipments and is refused writes.
3. A webhook subscriber receives a signed `shipment.track_changed`; a failing endpoint is retried
   with backoff and then turned off, with a notification to the owner.
"""

from __future__ import annotations

import csv
import io
import json
import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest

from app.clients.queue.fake import FakeTaskQueue
from app.clients.storage.s3 import S3Storage
from app.core import clock
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.core.webhook_delivery import verify_delivery
from app.repositories.export import export_scope
from app.services.export_service import ExportJobs, ExportSettings
from tests.integration.conftest import Workspace
from tests.integration.orders_support import PO, QT, SO, master
from tests.integration.platform_access.support import (
    API,
    HOOKS,
    SALES_NO_COSTS,
    bearer,
    create_key,
    create_role,
    customer,
    member_with_role,
    new_shipment,
    ok,
    problem,
    shipment_body,
)
from tests.integration.platform_access.test_webhooks import (
    URL,
    Receiver,
    deliveries,
    dispatcher,
    hold,
    make_due,
)
from tests.integration.sales.support import GENERATE, confirmed_order, thin_quotation

pytestmark = pytest.mark.asyncio

COST_KEYS = {"unit_cost", "cost_total", "margin_amount", "margin_pct", "supplier_id"}


def _no_costs(value: Any, where: str) -> None:
    """No cost, margin or supplier value anywhere in a JSON body."""
    if isinstance(value, dict):
        for k, v in value.items():
            if k in COST_KEYS or k == "supplier_name":
                assert v is None, f"{where}: {k}={v!r}"
            _no_costs(v, where)
    elif isinstance(value, list):
        for v in value:
            _no_costs(v, where)


async def test_platform_access_acceptance(
    client: httpx.AsyncClient,
    ws: Workspace,
    queue: FakeTaskQueue,
    s3: S3Storage,
) -> None:
    # ---- 1. "Sales without costs" sees no cost anywhere
    m = await master(client, ws)
    q = await thin_quotation(client, ws, m)
    so = await confirmed_order(client, ws, m)
    split = await ok(
        await client.post(f"{SO}/{so['id']}/purchase-orders", headers=ws.headers()), 201
    )
    po = split["purchase_orders"][0]
    supplier_po = await ok(
        await client.post(
            GENERATE,
            json={"type": "SUPPLIER_PO", "purchase_order_id": po["id"]},
            headers=ws.headers(),
        ),
        201,
    )
    permissions = [*SALES_NO_COSTS["permissions"], "audit:read"]
    role = await create_role(client, ws, {**SALES_NO_COSTS, "permissions": permissions})
    sales = await member_with_role(client, ws, role)

    for url in (
        f"{QT}/{q['id']}",
        QT,
        f"{QT}/{q['id']}/versions",
        f"{SO}/{so['id']}",
        SO,
        f"{PO}/{po['id']}",
        PO,
    ):
        body = await ok(await client.get(url, headers=sales))
        _no_costs(body, url)
    detail = await ok(await client.get(f"{PO}/{po['id']}", headers=sales))
    assert detail["total_amount"] is None
    assert detail["supplier_name"] is None
    by_stage = await ok(await client.get(PO, params={"group_by": "stage"}, headers=sales))
    assert all(g["totals"] == [] for g in by_stage["groups"])
    _no_costs(by_stage, "po board")
    problem(await client.get(PO, params={"group_by": "supplier"}, headers=sales), 403)
    problem(await client.get(f"{QT}/{q['id']}/cost-sheet", headers=sales), 403, "costs_hidden")
    problem(
        await client.post(
            f"{API}/costing/calculate",
            json={"currency": "USD", "incoterm": "FOB", "lines": []},
            headers=sales,
        ),
        403,
    )

    doc = supplier_po["document_id"]
    listed = await ok(await client.get(f"{API}/documents", headers=sales))
    assert doc not in {d["id"] for d in listed["items"]}
    problem(await client.get(f"{API}/documents/{doc}", headers=sales), 403, "costs_hidden")
    found = await ok(await client.get(f"{API}/search", params={"q": po["ref"]}, headers=sales))
    assert doc not in {h["subject_id"] for h in found["items"]}
    looked = await client.get(f"{API}/lookup", params={"ref": po["ref"]}, headers=sales)
    if looked.status_code == 200:
        assert doc not in {h["subject_id"] for h in looked.json()["matches"]}

    history = await ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "purchase_order", "subject_id": po["id"]},
            headers=sales,
        )
    )
    for entry in history["items"]:
        for key, change in entry["changes"].items():
            if key.rsplit(".", 1)[-1] in COST_KEYS | {"total_amount", "supplier_name"}:
                assert change == {"changed": True}, (key, change)

    resources = await ok(await client.get(f"{API}/exports/resources", headers=sales))
    offered = {c["key"] for r in resources for c in r["columns"]}
    assert not offered & COST_KEYS
    problem(
        await client.post(
            f"{API}/exports",
            json={"resource": "quotations", "columns": ["ref", "margin_pct"]},
            headers=sales,
        ),
        403,
        "costs_hidden",
    )
    job = await ok(
        await client.post(f"{API}/exports", json={"resource": "quotations"}, headers=sales), 202
    )
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    settings = ExportSettings(
        max_rows=5000,
        ttl=timedelta(days=1),
        signed_url_ttl=timedelta(minutes=5),
        batch_size=100,
    )
    jobs = ExportJobs(export_scope(ws.sessions), s3, settings)
    assert await jobs.run(ctx, uuid.UUID(job["id"])) == "ready"
    content = (await s3.get(ctx, f"exports/{job['id']}.csv")).decode("utf-8-sig")
    header = next(csv.reader(io.StringIO(content)))
    assert not {"Cost total", "Margin", "Margin %"} & set(header)
    assert "0.98" not in content

    # ---- 2. a read-only shipments key
    shipment = await new_shipment(client, ws)
    key = await create_key(client, ws, ["shipments:read"])
    auth = bearer(key["token"])
    listed_shipments = await ok(await client.get(f"{API}/shipments", headers=auth))
    assert shipment["id"] in {s["id"] for s in listed_shipments["items"]}
    problem(
        await client.post(
            f"{API}/shipments", json=shipment_body(await customer(client, ws)), headers=auth
        ),
        403,
        "api_key_scope_missing",
    )
    problem(
        await client.post(
            f"{API}/shipments/{shipment['id']}/transitions",
            json={"track": "shipment", "to": "on_hold", "reason": "x"},
            headers=auth,
        ),
        403,
    )

    # ---- 3. webhooks: a signed track change, then a failing endpoint turned off
    sub = await ok(
        await client.post(
            HOOKS,
            json={"url": URL, "event_types": ["shipment.track_changed"], "role": "operations"},
            headers=ws.headers(),
        ),
        201,
    )
    await hold(client, ws, shipment["id"])
    receiver = Receiver()
    await dispatcher(ws, receiver).dispatch_tenant(ws.tenant_id)
    [request] = receiver.requests
    verify_delivery(
        secret=sub["secret"], headers=dict(request.headers), body=request.content, now=clock.now()
    )
    event = json.loads(request.content)
    assert event["type"] == "shipment.track_changed"
    assert event["data"]["object"]["id"] == shipment["id"]

    failing = Receiver(500, 500, 500)
    run = dispatcher(ws, failing, disable_after=3)
    await ok(
        await client.post(
            f"{API}/shipments/{shipment['id']}/transitions",
            json={"track": "shipment", "to": "open", "reason": "Released"},
            headers=ws.headers(),
        )
    )
    await run.dispatch_tenant(ws.tenant_id)
    for _ in range(2):
        await make_due(ws)
        await run.dispatch_tenant(ws.tenant_id)
    assert len(failing.requests) == 3
    latest = (await deliveries(client, ws, sub["id"]))[0]
    assert latest["status"] == "failed"
    assert latest["attempts"] == 3
    off = await ok(await client.get(f"{HOOKS}/{sub['id']}", headers=ws.headers()))
    assert (off["status"], off["disabled_reason"]) == ("disabled", "failing")
    notes = await ok(await client.get(f"{API}/notifications", headers=ws.headers()))
    assert any(n["kind"] == "integration_failed" for n in notes["items"])
