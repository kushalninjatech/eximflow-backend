"""Builders for the Tally sync tests (ADR 0115-0118): bridge keys, the mapping, a bridge that
registers, leases and reports, and the timer that turns domain events into sync items. All data
is synthetic."""

from __future__ import annotations

from typing import Any

import httpx
from sqlalchemy import text

from app.core import clock
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.services.tally.hooks import register_tally_timers
from app.services.timer_dispatch_service import TimerDispatchService
from app.services.timer_handlers import TimerHandlerRegistry
from tests.integration.conftest import Workspace
from tests.integration.payments.support import API, ok

TALLY = f"{API}/integrations/tally"
MAPPINGS = f"{TALLY}/mappings"
SYNC_LOG = f"{TALLY}/sync-log"
KEYS = f"{TALLY}/bridge-keys"
BRIDGE = f"{API}/bridge/tally"
COMPANY = "Meridian Exports Synthetic Pvt Ltd"

MAPPING: dict[str, Any] = {
    "enabled": True,
    "company_name": COMPANY,
    "sales_ledger": "Export Sales",
    "credit_note_ledger": "Sales Returns",
    "debit_note_ledger": "Other Income",
    "bank_ledger": "HDFC Current A/c",
    "bank_charges_ledger": "Bank Charges",
    "forex_gain_loss_ledger": "Forex Gain/Loss",
    "round_off_ledger": "Round Off",
    "tax_ledger": "GST",
}


def ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


def bridge(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def new_key(
    client: httpx.AsyncClient, ws: Workspace, label: str = "Tally PC"
) -> dict[str, Any]:
    return ok(await client.post(KEYS, json={"label": label}, headers=ws.headers()), 201)


async def mappings(client: httpx.AsyncClient, ws: Workspace) -> tuple[dict[str, Any], str]:
    r = await client.get(MAPPINGS, headers=ws.headers())
    return ok(r), r.headers["ETag"]


async def set_mapping(
    client: httpx.AsyncClient, ws: Workspace, code: int = 200, **overrides: Any
) -> dict[str, Any]:
    current, etag = await mappings(client, ws)
    body = {
        k: v
        for k, v in current.items()
        if k
        not in {"version", "tax_label", "base_currency", "masters_synced_at", "tally", "updated_at"}
    }
    body.update(MAPPING)
    body.update(overrides)
    r = await client.put(MAPPINGS, json=body, headers={**ws.headers(), "If-Match": etag})
    return ok(r, code)


async def register(
    client: httpx.AsyncClient,
    token: str,
    *,
    machine: str = "SYNTH-TALLY-PC",
    companies: list[str] | None = None,
    code: int = 200,
) -> dict[str, Any]:
    body = {
        "machine_name": machine,
        "bridge_version": "0.1.0",
        "tally_version": "TallyPrime 7.2",
        "companies": [COMPANY] if companies is None else companies,
    }
    r = await client.post(f"{BRIDGE}/register", json=body, headers=bridge(token))
    return ok(r, code)


async def lease(client: httpx.AsyncClient, token: str, limit: int | None = None) -> dict[str, Any]:
    params = {"limit": limit} if limit else None
    return ok(await client.get(f"{BRIDGE}/jobs", params=params, headers=bridge(token)))


async def report(
    client: httpx.AsyncClient,
    token: str,
    job_id: str,
    items: list[dict[str, Any]],
    code: int = 200,
) -> dict[str, Any]:
    r = await client.post(
        f"{BRIDGE}/jobs/{job_id}/result", json={"items": items}, headers=bridge(token)
    )
    return ok(r, code)


def created(item_id: str, tally_id: str = "101") -> dict[str, Any]:
    return {"id": item_id, "outcome": "created", "tally_id": tally_id, "counters": {"created": 1}}


async def reconcile(ws: Workspace) -> int:
    """Run the `tally.reconcile` timers the domain events scheduled (the worker's job)."""
    registry = TimerHandlerRegistry()
    register_tally_timers(registry)
    report = await TimerDispatchService(ws.sessions, registry).fire_due(ctx(ws), now=clock.now())
    return report.fired


async def sync_log(client: httpx.AsyncClient, ws: Workspace, **params: Any) -> list[dict[str, Any]]:
    data = ok(await client.get(SYNC_LOG, params=params or None, headers=ws.headers()))
    items: list[dict[str, Any]] = data["items"]
    return items


async def scalar(ws: Workspace, sql: str, **params: Any) -> Any:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        return (await s.execute(text(sql), params)).scalar_one()


async def execute(ws: Workspace, sql: str, **params: Any) -> None:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(text(sql), params)


async def ready(client: httpx.AsyncClient, ws: Workspace, **mapping: Any) -> str:
    """Sync on, a key, a registered bridge; the masters export it asked for is answered."""
    await set_mapping(client, ws, **mapping)
    token = str((await new_key(client, ws))["token"])
    await register(client, token)
    leased = await lease(client, token)
    for job in leased["jobs"]:
        items = [
            {
                "id": i["id"],
                "outcome": "exported",
                "masters": {"ledger": [], "group": [], "voucher_type": [], "stock_item": []},
            }
            for i in job["items"]
            if i["op"] == "masters.export"
        ]
        if items:
            await report(client, token, job["id"], items)
    return token
