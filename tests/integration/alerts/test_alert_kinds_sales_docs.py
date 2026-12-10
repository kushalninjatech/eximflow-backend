"""Alerts feed kinds from sales and documents (#669, ADR 0700): quotations approved below the
margin floor and shipments about to leave with required documents not ready. Synthetic data."""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.shipment_requirement import ShipmentDocRequirement
from tests.integration.conftest import Workspace
from tests.integration.orders_support import QT, Master, create_quotation, line, master, transition
from tests.integration.payments.support import ok
from tests.integration.platform_access.support import (
    create_role,
    member_with_role,
    new_shipment,
)
from tests.integration.sales.support import set_limits, thin_quotation
from tests.integration.shipments.conftest import add_booking
from tests.integration.test_query_counts import counting

pytestmark = pytest.mark.integration

API = "/api/v1"
ALERTS = f"{API}/alerts"
NOW = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
LOW = "quotation_below_margin_floor"
DOCS = "documents_incomplete"
SALES = ["tenant:read", "master:read", "master:write", "trade:read", "trade:write"]


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


@pytest.fixture
async def m(client: httpx.AsyncClient, ws: Workspace) -> Master:
    return await master(client, ws)


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def _exec(ws: Workspace, sql: str, **params: Any) -> Sequence[Any]:
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        result = await s.execute(text(sql), params)
        return result.all() if result.returns_rows else []


async def feed(client: httpx.AsyncClient, headers: dict[str, str], **params: Any) -> dict[str, Any]:
    r = await client.get(ALERTS, params=params, headers=headers)
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def key(kind: str, subject_type: str, subject_id: str | uuid.UUID) -> str:
    return f"{kind}:{subject_type}:{subject_id}"


# ---------------------------------------------------------------- quotations


async def _approve(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    q: dict[str, Any],
    decision: str = "approved",
) -> dict[str, Any]:
    r = await client.post(
        f"{QT}/{q['id']}/margin-approval", json={"decision": decision}, headers=headers
    )
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


async def _approved_sent(
    client: httpx.AsyncClient, ws: Workspace, m: Master, days_ago: int = 0
) -> dict[str, Any]:
    """A below-floor quotation the owner approved `days_ago` days ago, then sent."""
    q = await thin_quotation(client, ws, m)
    await _approve(client, ws.headers(), q)
    r = await transition(client, ws, f"{QT}/{q['id']}", "sent")
    assert r.status_code == 200, r.text
    if days_ago:
        when = NOW - timedelta(days=days_ago)
        await _exec(
            ws, "UPDATE quotations SET margin_approval_at = :t WHERE id = :id", t=when, id=q["id"]
        )
    return q


async def test_ac1_low_margin_quotation_names_the_approver(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    await set_limits(client, ws, floor="10")
    owner = ws.headers()
    me = ok(await client.get(f"{API}/me", headers=owner))

    sent = await _approved_sent(client, ws, m, days_ago=3)
    accepted_q = await _approved_sent(client, ws, m)
    ok(
        await client.post(
            f"{QT}/{accepted_q['id']}/accept", json={"payment_method": "advance"}, headers=owner
        ),
        201,
    )
    old = await _approved_sent(client, ws, m, days_ago=40)
    # Requested by a seller and rejected by the owner: never approved.
    rejected = await thin_quotation(client, ws, m)
    seller = await ws.add_member(Role.SALES)
    ok(
        await client.post(
            f"{QT}/{rejected['id']}/margin-approval",
            json={"decision": "requested"},
            headers=seller,
        )
    )
    await _approve(client, owner, rejected, "rejected")
    # Above the floor: never needed an approval.
    fine = await create_quotation(
        client,
        ws,
        m.customer,
        [line(m.acetone, "1000", "1.5000", unit_cost="0.9800", supplier_id=m.supplier)],
    )

    page = await feed(client, owner, kind=LOW)
    by_key = {i["key"]: i for i in page["items"]}
    assert set(by_key) == {
        key(LOW, "quotation", sent["id"]),
        key(LOW, "quotation", accepted_q["id"]),
    }
    for absent in (old, rejected, fine):
        assert key(LOW, "quotation", absent["id"]) not in by_key

    info = by_key[key(LOW, "quotation", sent["id"])]
    assert info["severity"] == "info"
    assert info["subject"]["type"] == "quotation"
    assert info["subject"]["href"] == f"/sales/quotations/{sent['id']}"
    assert info["subject"]["ref"].endswith(" r1")
    assert len(info["amount"]["currency"]) == 3
    assert info["amount"]["amount"] is not None
    assert me["full_name"] in info["message"]
    assert "approved 2.0%" in info["message"]
    assert "quoted margin 2.0%" in info["message"]
    assert by_key[key(LOW, "quotation", accepted_q["id"])]["severity"] == "warning"


async def test_ac2_hidden_margin_hides_the_kind(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    await set_limits(client, ws, floor="10")
    q = await _approved_sent(client, ws, m, days_ago=1)
    blind = await member_with_role(
        client,
        ws,
        await create_role(
            client,
            ws,
            {
                "name": "Sales without margins",
                "permissions": SALES,
                "hidden_fields": [{"field_class": "margin"}],
            },
        ),
    )
    sighted = await ws.add_member(Role.SALES)
    k = key(LOW, "quotation", q["id"])
    assert [i["key"] for i in (await feed(client, ws.headers(), kind=LOW))["items"]] == [k]
    assert [i["key"] for i in (await feed(client, sighted, kind=LOW))["items"]] == [k]
    hidden = await feed(client, blind)
    assert all(i["kind"] != LOW for i in hidden["items"])
    assert (await feed(client, blind, kind=LOW))["items"] == []


# ---------------------------------------------------------------- documents


def _req(
    ws: Workspace, shipment_id: str, code: str, name: str, **kw: Any
) -> ShipmentDocRequirement:
    values: dict[str, Any] = {
        "provider": "us",
        "needed_by_stage": "docs",
        "level": "mandatory",
        "rules_source": "manual",
        "status": "missing",
        "is_required": True,
        **kw,
    }
    return ShipmentDocRequirement(
        tenant_id=ws.tenant_id,
        shipment_id=uuid.UUID(shipment_id),
        document_type_code=code,
        name=name,
        computed_at=NOW,
        **values,
    )


async def _shipment(
    client: httpx.AsyncClient,
    ws: Workspace,
    *,
    cutoff_in: int | None = None,
    etd_in: int | None = None,
    docs: Sequence[tuple[str, str, dict[str, Any]]] = (),
) -> dict[str, Any]:
    """An open shipment leaving per its booking's document cut-off (`cutoff_in` days) or its
    planned ETD (`etd_in` days), with exactly these required documents."""
    s = await new_shipment(client, ws)
    sid = str(s["id"])
    if cutoff_in is not None:
        await add_booking(
            client,
            ws,
            sid,
            etd=NOW + timedelta(days=cutoff_in + 8),
            doc_cutoff=(NOW + timedelta(days=cutoff_in)).isoformat(),
        )
    elif etd_in is not None:
        await _exec(
            ws,
            "UPDATE shipments SET etd = :t WHERE id = :id",
            t=NOW + timedelta(days=etd_in),
            id=sid,
        )
    await _exec(ws, "DELETE FROM shipment_doc_requirements WHERE shipment_id = :id", id=sid)
    async with tenant_session(_ctx(ws), ws.sessions) as session:
        for code, name, extra in docs:
            session.add(_req(ws, sid, code, name, **extra))
    return s


MISSING_TWO: list[tuple[str, str, dict[str, Any]]] = [
    ("COO", "Certificate of origin", {}),
    ("PL", "Packing list", {"needed_by_stage": "booking", "status": "received"}),
    ("INV", "Commercial invoice", {"status": "approved"}),
    ("INS", "Insurance certificate", {"level": "conditional"}),
    ("BL", "Bill of lading", {"needed_by_stage": "at_sea"}),
    ("FUMI", "Fumigation certificate", {"is_required": False}),
]


async def _limited_admin(
    client: httpx.AsyncClient, ws: Workspace, entity_id: str
) -> dict[str, str]:
    headers = await ws.add_member(Role.ADMIN)
    me = ok(await client.get(f"{API}/me", headers=headers))
    rows: Any = ok(await client.get(f"{API}/workspace/members", headers=ws.headers()))
    member = next(r for r in rows if r["user_id"] == me["user_id"])
    ok(
        await client.put(
            f"{API}/workspace/members/{member['membership_id']}/entities",
            json={"entity_ids": [entity_id]},
            headers=ws.headers(),
        )
    )
    return headers


async def test_ac3_documents_incomplete_before_departure(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    soon = await _shipment(client, ws, cutoff_in=2, docs=MISSING_TWO)
    later = await _shipment(client, ws, cutoff_in=5, docs=[("COO", "Certificate of origin", {})])
    far = await _shipment(client, ws, etd_in=20, docs=MISSING_TWO)
    done = await _shipment(
        client,
        ws,
        cutoff_in=3,
        docs=[
            ("COO", "Certificate of origin", {"status": "approved"}),
            ("PL", "Packing list", {"status": "waived", "waived_reason": "Not needed"}),
        ],
    )
    cancelled = await _shipment(client, ws, etd_in=1, docs=MISSING_TWO)
    await _exec(
        ws,
        "UPDATE shipments SET status = 'cancelled', cancel_reason = 'Synthetic' WHERE id = :id",
        id=cancelled["id"],
    )

    owner = ws.headers()
    page = await feed(client, owner, kind=DOCS)
    by_key = {i["key"]: i for i in page["items"]}
    assert set(by_key) == {
        key(DOCS, "shipment", soon["id"]),
        key(DOCS, "shipment", later["id"]),
    }
    item = by_key[key(DOCS, "shipment", soon["id"])]
    assert item["severity"] == "critical"
    assert item["days_left"] == 2
    assert item["due_on"] == (NOW + timedelta(days=2)).date().isoformat()
    assert item["subject"]["href"] == f"/shipments/{soon['id']}/documents"
    assert "2 documents not ready" in item["title"]
    assert item["message"] == "Certificate of origin, Packing list"
    assert item["amount"] is None
    assert by_key[key(DOCS, "shipment", later["id"])]["severity"] == "warning"
    for absent in (far, done, cancelled):
        assert key(DOCS, "shipment", absent["id"]) not in by_key

    # A member limited to another legal entity doesn't see it.
    entities = ok(await client.get(f"{API}/entities", headers=owner))["items"]
    default = next(e for e in entities if e["is_default"])["id"]
    other = ok(
        await client.post(
            f"{API}/entities",
            json={
                "code": "GUJ",
                "legal_name": f"Synthetic Gujarat Exports {uuid.uuid4().hex[:6]}",
                "country": "IN",
                "base_currency": "INR",
                "timezone": "Asia/Kolkata",
            },
            headers=owner,
        ),
        201,
    )["id"]
    in_default = await _limited_admin(client, ws, default)
    in_other = await _limited_admin(client, ws, other)
    assert len((await feed(client, in_default, kind=DOCS))["items"]) == 2
    assert (await feed(client, in_other, kind=DOCS))["items"] == []


async def test_ac3_shipment_etd_alone_still_alerts(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """No booking at all: the shipment's own ETD inside the window is the departure date."""
    s = await _shipment(client, ws, etd_in=4, docs=MISSING_TWO)
    items = (await feed(client, ws.headers(), kind=DOCS))["items"]
    assert [i["key"] for i in items] == [key(DOCS, "shipment", s["id"])]
    assert items[0]["severity"] == "warning"
    assert items[0]["days_left"] == 4


async def test_ac4_permissions_tenant_and_fixed_queries(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    m: Master,
    api_engine: AsyncEngine,
) -> None:
    await set_limits(client, ws, floor="10")
    shipment = await _shipment(client, ws, cutoff_in=2, docs=MISSING_TWO)
    await _approved_sent(client, ws, m, days_ago=1)
    k = key(DOCS, "shipment", shipment["id"])

    viewer = await ws.add_member(Role.VIEWER)
    denied = await client.post(f"{ALERTS}/{k}/snooze", json={"days": 1}, headers=viewer)
    assert denied.status_code == 403, denied.text
    theirs = await client.post(f"{ALERTS}/{k}/snooze", json={"days": 1}, headers=other_ws.headers())
    assert theirs.status_code == 404, theirs.text

    owner = ws.headers()
    with counting(api_engine) as few:
        one = await feed(client, owner)
    assert one["counts"]["total"] == 2
    for n in range(4):
        await _shipment(client, ws, cutoff_in=3 + n % 3, docs=MISSING_TWO)
        await _approved_sent(client, ws, m, days_ago=1)
    with counting(api_engine) as many:
        five = await feed(client, owner)
    assert five["counts"]["total"] == 10
    assert len(many) == len(few), (len(few), len(many))
