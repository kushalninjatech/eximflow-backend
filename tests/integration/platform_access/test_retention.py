"""Retention (ADR 0146-0147): the audit of key use and finished webhook deliveries (with their
attempts) are purged past their retention, across workspaces; queued deliveries never are."""

from __future__ import annotations

from datetime import timedelta

import httpx

from app.core import clock
from app.services.maintenance_service import MaintenanceService, MaintenanceSettings
from tests.integration.conftest import Workspace
from tests.integration.platform_access.support import API, bearer, create_key, new_shipment, ok
from tests.integration.platform_access.test_rls import _count
from tests.integration.platform_access.test_webhooks import Receiver, dispatcher, hold, subscribe


async def test_old_logs_are_purged_and_queued_deliveries_kept(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    for w in (ws, other_ws):
        key = await create_key(client, w, ["shipments:read"])
        await ok(await client.get(f"{API}/shipments", headers=bearer(key["token"])))
    sub = await subscribe(client, ws, ["shipment.track_changed"])
    shipment = await new_shipment(client, ws)
    await hold(client, ws, shipment["id"])
    await dispatcher(ws, Receiver()).dispatch_tenant(ws.tenant_id)  # one delivered
    await ok(
        await client.post(f"{API}/webhook-subscriptions/{sub['id']}/test", headers=ws.headers()),
        202,
    )  # one still queued
    assert await _count(ws, "webhook_deliveries") == 2
    service = MaintenanceService(
        ws.sessions,
        MaintenanceSettings(
            api_key_log_retention=timedelta(days=90),
            webhook_delivery_retention=timedelta(days=30),
        ),
    )
    # Nothing is old yet.
    report = await service.purge(now=clock.now())
    assert (report.api_key_requests, report.webhook_deliveries) == (0, 0)
    later = await service.purge(now=clock.now() + timedelta(days=91))
    assert later.api_key_requests >= 2
    assert later.webhook_deliveries >= 1
    for w in (ws, other_ws):
        assert await _count(w, "api_key_requests") == 0
    assert await _count(ws, "webhook_deliveries") == 1  # the queued test event stays
    assert await _count(ws, "webhook_delivery_attempts") == 0
