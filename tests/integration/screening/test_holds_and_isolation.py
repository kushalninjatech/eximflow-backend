"""Holds on documents and invoices (ADR 0235 §3), and tenant isolation of screening results.
Every name is an invented look-alike."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.screening import Screening, ScreeningMatch
from app.services.screening.ingestion import ScreeningListIngestion
from tests.integration.compose.support import generate, world
from tests.integration.conftest import Workspace
from tests.integration.payments.support import invoice, sales_order
from tests.integration.screening.conftest import API, load, new_party, ok

pytestmark = pytest.mark.integration

HELD_NAME = "Zorvanthe Petrotrade Limited"


def if_match(headers: dict[str, str], version: int) -> dict[str, str]:
    return {**headers, "If-Match": f'W/"{version}"'}


async def rename(client: httpx.AsyncClient, ws: Workspace, party_id: str, name: str) -> None:
    party = ok(await client.get(f"{API}/parties/{party_id}", headers=ws.headers()))
    r = await client.patch(
        f"{API}/parties/{party_id}",
        json={"legal_name": name},
        headers=if_match(ws.headers(), party["version"]),
    )
    ok(r)


async def pending_match(client: httpx.AsyncClient, ws: Workspace, party_id: str) -> Any:
    page = ok(await client.get(f"{API}/parties/{party_id}/screenings", headers=ws.headers()))
    detail = ok(
        await client.get(f"{API}/screenings/{page['items'][0]['id']}", headers=ws.headers())
    )
    [match] = [m for m in detail["matches"] if m["status"] == "pending"]
    return match


async def clear(client: httpx.AsyncClient, ws: Workspace, match: dict[str, Any]) -> None:
    r = await client.post(
        f"{API}/screening-matches/{match['id']}/decide",
        json={"decision": "cleared", "reason": "Checked the registry: a different company."},
        headers=if_match(ws.headers(), match["version"]),
    )
    ok(r)


async def test_a_held_shipment_party_holds_document_finalisation_both_ways(
    client: httpx.AsyncClient, ws: Workspace, ingestion: ScreeningListIngestion
) -> None:
    w = await world(client, ws)
    await load(ingestion)
    # The shipment's notify party turns out to be (named like) a listed company.
    await rename(client, ws, w.notify, HELD_NAME)
    match = await pending_match(client, ws, w.notify)

    gen = await generate(client, ws, "PL", shipment_id=w.shipment["id"])
    by_hand = await client.post(
        f"{API}/documents/{gen['document_id']}/finalize", headers=ws.headers()
    )
    assert by_hand.status_code == 409, by_hand.text
    assert by_hand.json()["details"]["code"] == "screening_unresolved"
    assert by_hand.json()["details"]["parties"][0]["party_id"] == w.notify
    # Through Approvals: the guard refuses the same way, the approval stays pending.
    approve = await client.post(
        f"{API}/approvals/{gen['approval_id']}/approve", json={}, headers=ws.headers()
    )
    assert approve.status_code == 409
    assert approve.json()["details"]["code"] == "screening_unresolved"
    approval = ok(await client.get(f"{API}/approvals/{gen['approval_id']}", headers=ws.headers()))
    assert approval["status"] == "pending"

    await clear(client, ws, match)
    done = ok(
        await client.post(f"{API}/documents/{gen['document_id']}/finalize", headers=ws.headers())
    )
    assert done["document"]["locked_at"] is not None


async def test_a_held_customer_holds_invoice_finalisation(
    client: httpx.AsyncClient, ws: Workspace, ingestion: ScreeningListIngestion
) -> None:
    customer = await new_party(client, ws, f"Rhein Synthetic Handel {uuid.uuid4().hex[:6]}")
    so = await sales_order(client, ws, customer["id"])
    draft = await invoice(client, ws, so["id"], draft=True)
    await load(ingestion)
    await rename(client, ws, customer["id"], HELD_NAME)
    r = await client.post(
        f"{API}/invoices/{draft['id']}/finalize",
        json={},
        headers=if_match(ws.headers(), draft["version"]),
    )
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == "screening_unresolved"
    await clear(client, ws, await pending_match(client, ws, customer["id"]))
    r = await client.post(
        f"{API}/invoices/{draft['id']}/finalize",
        json={},
        headers=if_match(ws.headers(), draft["version"]),
    )
    assert ok(r)["status"] == "open"


async def test_screening_results_are_isolated_per_workspace(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    ingestion: ScreeningListIngestion,
) -> None:
    await load(ingestion)
    party = await new_party(client, ws, HELD_NAME)
    match = await pending_match(client, ws, party["id"])

    # Over the API, the other workspace sees nothing and can decide nothing.
    assert ok(await client.get(f"{API}/screenings", headers=other_ws.headers()))["items"] == []
    assert (
        await client.get(f"{API}/screenings/{match['screening_id']}", headers=other_ws.headers())
    ).status_code == 404
    assert (
        await client.get(f"{API}/parties/{party['id']}/screenings", headers=other_ws.headers())
    ).status_code == 404
    r = await client.post(
        f"{API}/screening-matches/{match['id']}/decide",
        json={"decision": "cleared", "reason": "Not ours to decide, should be 404."},
        headers=if_match(other_ws.headers(), match["version"]),
    )
    assert r.status_code == 404

    # In the database, RLS hides both tables and refuses writes into another tenant.
    other = TenantContext(tenant_id=other_ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(other, other_ws.sessions) as s:
        for model in (Screening, ScreeningMatch):
            assert (await s.execute(select(func.count()).select_from(model))).scalar_one() == 0
        result = await s.execute(
            text("UPDATE screening_matches SET status = 'cleared' WHERE id = :id"),
            {"id": match["id"]},
        )
        assert result.rowcount == 0  # type: ignore[attr-defined]
    mine = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(mine, ws.sessions) as s:
        assert (await s.execute(select(func.count()).select_from(ScreeningMatch))).scalar_one() == 1
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(other, other_ws.sessions) as s:
            await s.execute(
                text(
                    "INSERT INTO screenings (id, tenant_id, party_id, trigger, screened_names,"
                    " name_key, lists, versions_key, status, match_count, pending_count,"
                    " is_latest, screened_at) VALUES (:id, :t, :p, 'manual', ARRAY['x'], 'k',"
                    " '[]', 'v', 'clear', 0, 0, false, now())"
                ),
                {"id": str(uuid.uuid4()), "t": str(ws.tenant_id), "p": party["id"]},
            )


async def test_list_tables_are_global_reference_data(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, ingestion: ScreeningListIngestion
) -> None:
    """Both workspaces screen against the same lists; neither can see the other's results."""
    await load(ingestion)
    for w in (ws, other_ws):
        lists = ok(await client.get(f"{API}/screening-lists", headers=w.headers()))
        fake = next(x for x in lists["lists"] if x["list_code"] == "fake")
        assert fake["current"]["version_label"] == "synthetic-1"
