"""Builders for the claims API tests (ADR 0378): a buyer, a shipment, an FX rate and claims.
All data is synthetic."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

import httpx
from sqlalchemy import select

from app.db.session import tenant_session
from app.models.claim import ClaimEvent
from app.models.outbox import Timer
from app.models.task import Task
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import ctx
from tests.integration.payments.support import API, FX, if_match, ok, party, post, shipment

CLAIMS = f"{API}/claims"


async def buyer(client: httpx.AsyncClient, ws: Workspace, name: str = "Nordhafen Handel") -> str:
    return await party(client, ws, name, ["customer"], country="DE")


async def usd_inr(client: httpx.AsyncClient, ws: Workspace, rate: str = "84.12") -> None:
    """A USD/INR rate a few days before the frozen today (2026-12-01)."""
    body = {"base": "USD", "quote": "INR", "rate_date": "2026-11-28", "rate": rate}
    await post(client, FX, body, ws.headers())


async def a_shipment(client: httpx.AsyncClient, ws: Workspace, customer_id: str) -> dict[str, Any]:
    return await shipment(client, ws, customer_id, None)


def body(**kw: Any) -> dict[str, Any]:
    """The ticket's example: a received quality claim from a buyer, USD 4,800."""
    return {
        "kind": "quality",
        "direction": "received",
        "title": "Moisture above spec, lot B-2611-01",
        "counterparty": {"name": "Nordhafen Handel GmbH", "role": "buyer"},
        "claimed": {"amount": "4800.00", "currency": "USD"},
        "discovered_on": "2026-11-25",
        "notified_on": "2026-11-26",
        **kw,
    }


def filed(**kw: Any) -> dict[str, Any]:
    """A transit-damage claim we file with a carrier."""
    return body(
        kind="transit_damage",
        direction="filed",
        title="Crushed cartons on arrival",
        counterparty={"name": "Synthetic Ocean Lines", "role": "carrier", "country": "SG"},
        **kw,
    )


async def create(
    client: httpx.AsyncClient,
    ws: Workspace,
    headers: dict[str, str] | None = None,
    code: int = 201,
    **kw: Any,
) -> dict[str, Any]:
    return ok(await client.post(CLAIMS, json=body(**kw), headers=headers or ws.headers()), code)


async def move(
    client: httpx.AsyncClient,
    ws: Workspace,
    claim: dict[str, Any],
    to: str,
    reason: str | None = None,
    headers: dict[str, str] | None = None,
    version: int | None = None,
) -> httpx.Response:
    payload: dict[str, Any] = {"to": to}
    if reason is not None:
        payload["reason"] = reason
    return await client.post(
        f"{CLAIMS}/{claim['id']}/transitions",
        json=payload,
        headers=if_match(headers or ws.headers(), version or claim["version"]),
    )


async def walk(
    client: httpx.AsyncClient, ws: Workspace, claim: dict[str, Any], steps: Sequence[str]
) -> dict[str, Any]:
    for to in steps:
        claim = ok(await move(client, ws, claim, to))
    return claim


async def patch(
    client: httpx.AsyncClient,
    ws: Workspace,
    claim: dict[str, Any],
    changes: dict[str, Any],
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    return await client.patch(
        f"{CLAIMS}/{claim['id']}",
        json=changes,
        headers=if_match(headers or ws.headers(), claim["version"]),
    )


def code(r: httpx.Response) -> str:
    return str(r.json()["details"]["code"])


async def timers(ws: Workspace, claim_id: str) -> list[Timer]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        rows = await s.execute(
            select(Timer)
            .where(Timer.subject_id == uuid.UUID(claim_id))
            .order_by(Timer.due_at, Timer.id)
        )
        return list(rows.scalars().all())


async def tasks(ws: Workspace, claim_id: str) -> list[Task]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        rows = await s.execute(
            select(Task).where(Task.record_id == uuid.UUID(claim_id)).order_by(Task.created_at)
        )
        return list(rows.scalars().all())


async def timeline(ws: Workspace, claim_id: str) -> list[ClaimEvent]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        rows = await s.execute(
            select(ClaimEvent)
            .where(ClaimEvent.claim_id == uuid.UUID(claim_id))
            .order_by(ClaimEvent.at, ClaimEvent.id)
        )
        return list(rows.scalars().all())
