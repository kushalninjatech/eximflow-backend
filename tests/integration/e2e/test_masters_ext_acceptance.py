"""P1-W1 masters-ext acceptance (docs/plans/P1-masters-ext.md), by hand with AI switched off, over
HTTP against the real database:

two legal entities in different countries (India, Dubai) with their own numbering and a
warehouse → an inter-company sale by India that is a purchase by Dubai, counted once in the group
summary → a duplicate buyer merged into the real one (its order, contacts and verified bank
account move; the account must be verified again) → a KYC file about to expire raises a reminder
task and a notification → an order over the buyer's credit limit waits for a credit approval and
is confirmed once a second person approves it. No model is called on the way.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app.api.deps import get_object_storage, get_queue, get_upload_scanner
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.fake import FakeScanner
from app.clients.storage.fake import FakeStorage
from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.services.timer_dispatch_service import TimerDispatchService
from tests.integration.conftest import Workspace
from tests.integration.orders_support import line
from tests.synthetic_documents import pdf

API = "/api/v1"
SO = f"{API}/orders/sales-orders"
NOW = datetime(2026, 12, 2, 5, 0, tzinfo=UTC)


@pytest.fixture
def app(app: FastAPI) -> FastAPI:
    queue, storage = FakeTaskQueue(), FakeStorage()
    app.dependency_overrides[get_queue] = lambda: queue
    app.dependency_overrides[get_object_storage] = lambda: storage
    app.dependency_overrides[get_upload_scanner] = FakeScanner
    return app


async def call(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    headers: dict[str, str],
    body: dict[str, Any] | None = None,
    code: int = 200,
    **params: Any,
) -> dict[str, Any]:
    r = await client.request(method, url, json=body, headers=headers, params=params or None)
    assert r.status_code == code, f"{method} {url}: {r.text}"
    data: dict[str, Any] = r.json()
    return data


def etag(headers: dict[str, str], version: int) -> dict[str, str]:
    return {**headers, "If-Match": f'W/"{version}"'}


async def test_masters_ext_by_hand_with_ai_off(client: httpx.AsyncClient, ws: Workspace) -> None:
    owner = ws.headers()
    await call(client, "PUT", f"{API}/ai/features/all", owner, {"enabled": False})
    seller = await ws.add_member(Role.SALES, name="Sales Synthetic")
    finance = await ws.add_member(Role.FINANCE, name="Finance Synthetic")
    tag = uuid.uuid4().hex[:6]

    # ---- 1. Two entities in different countries, each with its own numbering and a warehouse.
    entities = await call(client, "GET", f"{API}/entities", owner)
    india = entities["items"][0]
    assert (india["code"], india["country"], india["base_currency"]) == ("IN", "IN", "INR")
    india_party = await call(
        client,
        "POST",
        f"{API}/parties",
        owner,
        {"legal_name": f"Synthetic Exports Pvt Ltd {tag}", "roles": ["supplier"], "country": "IN"},
        201,
    )
    await call(
        client,
        "PATCH",
        f"{API}/entities/{india['id']}",
        etag(owner, india["version"]),
        {"party_id": india_party["id"]},
    )
    dubai = await call(
        client,
        "POST",
        f"{API}/entities",
        owner,
        {
            "code": "DXB",
            "legal_name": f"Synthetic Trading FZE {tag}",
            "country": "AE",
            "base_currency": "AED",
            "timezone": "Asia/Dubai",
        },
        201,
    )
    assert dubai["pack"] == "AE"
    await call(
        client,
        "PUT",
        f"{API}/entities/{dubai['id']}/numbering-series/purchase_order",
        owner,
        {"template": "DXB-PO-{seq:4}"},
    )
    jebel_ali = await call(
        client,
        "POST",
        f"{API}/locations",
        owner,
        {
            "code": "DXB-JA",
            "name": "Jebel Ali warehouse",
            "kind": "warehouse",
            "line1": "Plot S1, Jebel Ali Free Zone",
            "city": "Dubai",
            "country": "AE",
            "entity_id": dubai["id"],
        },
        201,
    )
    assert jebel_ali["timezone"] == "Asia/Dubai"

    # ---- 2. India sells to Dubai; Dubai's purchase mirrors it; the group counts it once.
    product = await call(
        client,
        "POST",
        f"{API}/products",
        owner,
        {
            "sku": f"ACE-{tag}",
            "name": "Acetone (synthetic)",
            "category": "chemicals",
            "unit": "KGM",
        },
        201,
    )
    sale = await call(
        client,
        "POST",
        SO,
        seller,
        {
            "customer_id": dubai["party_id"],
            "currency": "USD",
            "incoterm": "FOB",
            "incoterm_place": "Nhava Sheva",
            "lines": [line(product["id"], "2000", "1.5000")],
        },
        201,
    )
    assert sale["entity_id"] == india["id"]
    confirmed = await call(
        client, "POST", f"{SO}/{sale['id']}/transitions", seller, {"to": "confirmed"}
    )
    assert confirmed["status"] == "confirmed"  # inter-company: no credit check
    purchase = await call(
        client,
        "POST",
        f"{SO}/{sale['id']}/intercompany-purchase-order",
        seller,
        {"notes": "Back-to-back for the Dubai stock"},
        201,
    )
    assert purchase["entity_id"] == dubai["id"]
    assert purchase["ref"] == "DXB-PO-0001"
    assert purchase["supplier_id"] == india_party["id"]
    assert purchase["total_amount"] == sale["total_amount"]
    await call(
        client,
        "PATCH",
        f"{API}/orders/purchase-orders/{purchase['id']}",
        etag(seller, purchase["version"]),
        {"ship_to_location_id": jebel_ali["id"]},
    )
    await call(
        client,
        "POST",
        f"{API}/fx-rates",
        finance,
        {
            "base": "USD",
            "quote": "INR",
            "rate": "84.0000",
            "rate_date": clock.now().date().isoformat(),
        },
        201,
    )
    summary = await call(client, "GET", f"{API}/entities/group-summary", finance)
    consolidated = {c["measure"]: c["amount"] for c in summary["consolidated"]}
    assert consolidated["open_sales_orders"] == "0.0000"
    assert consolidated["open_purchase_orders"] == "0.0000"
    by_code = {e["code"]: e for e in summary["entities"]}
    assert by_code["IN"]["open_sales_orders"][0]["intercompany"] == "3000.0000"
    assert by_code["DXB"]["open_purchase_orders"][0]["intercompany"] == "3000.0000"

    # ---- 3. A duplicate buyer is merged into the real one.
    buyer = await call(
        client,
        "POST",
        f"{API}/parties",
        owner,
        {"legal_name": f"Nordhafen Handel GmbH {tag}", "roles": ["customer"], "country": "DE"},
        201,
    )
    duplicate = await call(
        client,
        "POST",
        f"{API}/parties",
        owner,
        {"legal_name": f"Nordhafen Handel {tag}", "roles": ["customer"], "country": "DE"},
        201,
    )
    await call(
        client,
        "POST",
        f"{API}/parties/{duplicate['id']}/contacts",
        owner,
        {"name": "Jonas Synthetic", "email": f"jonas-{tag}@example.test", "is_primary": True},
        201,
    )
    account = await call(
        client,
        "POST",
        f"{API}/parties/{duplicate['id']}/bank-accounts",
        finance,
        {
            "label": "EUR main",
            "currency": "EUR",
            "country": "DE",
            "account_holder": "Nordhafen Handel GmbH",
            "bank_name": "Synthetic Bank AG",
            "iban": "DE89370400440532013000",
            "swift_bic": "COBADEFFXXX",
        },
        201,
    )
    await call(
        client,
        "POST",
        f"{API}/parties/{duplicate['id']}/bank-accounts/{account['id']}/verify",
        owner,
        {"method": "call_back", "note": "Called the number on the letterhead"},
    )
    early = await call(
        client,
        "POST",
        SO,
        seller,
        {
            "customer_id": duplicate["id"],
            "currency": "USD",
            "incoterm": "CIF",
            "incoterm_place": "Hamburg",
            "lines": [line(product["id"], "500", "1.0000")],
        },
        201,
    )
    preview = await call(
        client,
        "GET",
        f"{API}/parties/{duplicate['id']}/merge-preview",
        owner,
        into_party_id=buyer["id"],
    )
    assert preview["blockers"] == ["bank_reverification_required"]
    merged = await call(
        client,
        "POST",
        f"{API}/parties/{duplicate['id']}/merge",
        owner,
        {"into_party_id": buyer["id"], "reverify_bank_accounts": True},
    )
    moved = {m["table"]: m["count"] for m in merged["moves"]}
    assert moved["sales_orders"] == 1
    assert moved["contacts"] == 1
    early = await call(client, "GET", f"{SO}/{early['id']}", owner)
    assert early["customer_id"] == buyer["id"]
    accounts = await call(client, "GET", f"{API}/parties/{buyer['id']}/bank-accounts", finance)
    assert [a["verification_status"] for a in accounts] == ["unverified"]
    lookup = await call(client, "GET", f"{API}/lookup", owner, ref=duplicate["legal_name"])
    assert [m["subject_id"] for m in lookup["matches"]] == [buyer["id"]]

    # ---- 4. A KYC file about to expire raises a reminder (task + notification).
    upload = await client.post(
        f"{API}/files",
        files={"file": ("licence.pdf", pdf([["TRADE LICENCE", "synthetic"]]), "application/pdf")},
        data={"subject_type": "party", "subject_id": buyer["id"]},
        headers=owner,
    )
    assert upload.status_code == 201, upload.text
    with clock.frozen_at(NOW):
        kyc = await call(
            client,
            "POST",
            f"{API}/parties/{buyer['id']}/kyc-documents",
            seller,
            {
                "kind": "trade_licence",
                "number": f"HRB-{tag}",
                "expires_on": "2026-12-09",
                "document_id": upload.json()["document_id"],
            },
            201,
        )
    assert kyc["status"] == "expiring"
    # Read at the same frozen time: on the real clock a file expiring on 9 Dec is expired.
    with clock.frozen_at(NOW):
        status = await call(client, "GET", f"{API}/parties/{buyer['id']}/kyc-documents", owner)
    assert status["kyc_status"] == "expiring"
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    due = datetime(2026, 12, 2, 9, 5, tzinfo=UTC)  # the 7-days-before reminder, 09:00 UTC
    with clock.frozen_at(due):
        report = await TimerDispatchService(ws.sessions).fire_due(ctx, now=due)
    assert report.fired >= 1
    tasks = await call(
        client, "GET", f"{API}/tasks", owner, subject_type="party", subject_id=buyer["id"]
    )
    assert any("Trade licence expires on 09 Dec 2026" in t["title"] for t in tasks["items"])
    bell = await call(client, "GET", f"{API}/notifications", seller)
    assert any(n["kind"] == "expiry_reminder" for n in bell["items"])

    # ---- 5. An order over the credit limit waits for a credit approval, then passes.
    await call(
        client,
        "POST",
        f"{API}/parties/{buyer['id']}/credit-limits",
        finance,
        {"source": "internal", "amount": "1000", "currency": "USD"},
        201,
    )
    big = await call(
        client,
        "POST",
        SO,
        seller,
        {
            "customer_id": buyer["id"],
            "currency": "USD",
            "incoterm": "CIF",
            "incoterm_place": "Hamburg",
            "lines": [line(product["id"], "800", "1.0000")],
        },
        201,
    )
    # The merged buyer's earlier order (500 USD) fits the 1,000 USD limit and confirms.
    first = await call(
        client, "POST", f"{SO}/{early['id']}/transitions", owner, {"to": "confirmed"}
    )
    assert first["status"] == "confirmed"
    # 500 + 800 = 1,300 USD: over the limit, so it waits.
    held = await client.post(
        f"{SO}/{big['id']}/transitions", json={"to": "confirmed"}, headers=seller
    )
    assert held.status_code == 202, held.text
    assert held.json()["status"] == "draft"
    hold = held.json()["credit_hold"]
    assert (hold["status"], hold["reason"]) == ("pending", "over_limit")
    exposure = await call(client, "GET", f"{API}/parties/{buyer['id']}/exposure", finance)
    assert exposure["status"] == "within_limit"  # the held order isn't counted until confirmed
    assert exposure["total"] == "42000.0000"
    over = await call(client, "GET", f"{SO}/{big['id']}", finance)
    assert over["credit_hold"]["over_by"] == "25200.0000"
    refused = await client.post(
        f"{SO}/{big['id']}/credit-approval", json={"decision": "approve"}, headers=seller
    )
    assert refused.status_code == 403
    assert refused.json()["details"]["code"] == "credit_self"
    limits = await client.get(f"{API}/settings/approval-limits", headers=owner)
    await call(
        client,
        "PUT",
        f"{API}/settings/approval-limits",
        {**owner, "If-Match": limits.headers["ETag"]},
        {
            "margin_floor_pct": None,
            "role_limits": [{"role": "finance", "amount": "50000", "currency": "USD"}],
        },
    )
    approved = await call(
        client,
        "POST",
        f"{SO}/{big['id']}/credit-approval",
        finance,
        {"decision": "approve", "note": "Buyer's bank guarantee on file"},
    )
    assert approved["status"] == "confirmed"
    assert approved["credit_hold"]["status"] == "approved"

    # No model was called on the way.
    async with tenant_session(ctx, ws.sessions) as s:
        runs = (await s.execute(text("SELECT count(*) FROM ai_runs"))).scalar_one()
    assert runs == 0
