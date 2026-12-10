"""The letter of authority to the customs broker (CB_AUTH) and the letters to the AD bank
(AD_LETTER), India's pack letters, as generated documents (#680, ADR 0710, screens DOC-03 /
DOC-04). Synthetic data."""

from __future__ import annotations

import html as html_lib
import re
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core import clock
from app.core.constants import ActorType, Role
from app.db.session import tenant_session
from app.models.customs import CustomsDeclaration
from app.models.payments import InwardRemittance, RemittanceAllocation
from app.packs.compose_forms import pack_document
from app.services.timer_dispatch_service import TimerDispatchService
from tests.access_support import IEC, IN_ACCOUNT, IN_SWIFT
from tests.integration.compose.support import (
    GEN,
    GENERATED,
    TEMPLATES,
    World,
    generate,
    get,
    party,
    world,
)
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.documents.conftest import ctx_for

API = "/api/v1"
DOCS = f"{API}/documents"
AD_CODE = "01234567890123"
PURPOSES = ["bill_submission", "irm_realisation", "edpms_closure"]


async def html_of(client: httpx.AsyncClient, ws: Workspace, gen: dict[str, Any]) -> str:
    r = await client.get(f"{GENERATED}/{gen['id']}/html", headers=ws.headers())
    assert r.status_code == 200, r.text
    return html_lib.unescape(r.text)


def row(html: str, label: str) -> str:
    return str(next(r for r in re.findall(r"<tr>.*?</tr>", html, re.S) if label in r))


async def shipping_bill(ws: Workspace, shipment_id: str, *, number: str | None) -> None:
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        s.add(
            CustomsDeclaration(
                tenant_id=ws.tenant_id,
                shipment_id=uuid.UUID(shipment_id),
                country="IN",
                type_code="SB",
                trade_direction="export",
                status="filed" if number else "draft",
                status_since=datetime(2026, 12, 3, tzinfo=UTC),
                number=number,
                declaration_date=date(2026, 12, 3) if number else None,
                customs_office="INNSA1",
                base_currency="INR",
            )
        )


async def broker_on(client: httpx.AsyncClient, ws: Workspace, shipment_id: str) -> str:
    tag = uuid.uuid4().hex[:6]
    broker = await party(
        client,
        ws,
        f"Synthetic Customs Brokers Pvt Ltd {tag}",
        ["customs_broker"],
        "IN",
        address={"line1": "12 Dock Road", "city": "Navi Mumbai", "postal_code": "400707"},
    )
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE shipments SET cha_id = :p WHERE id = :s"),
            {"p": uuid.UUID(broker), "s": uuid.UUID(shipment_id)},
        )
    return f"Synthetic Customs Brokers Pvt Ltd {tag}"


async def remittance(
    ws: Workspace,
    shipment_id: str,
    reference: str,
    amount: str,
    *,
    currency: str = "USD",
    on: date = date(2026, 11, 30),
    reversed_: bool = False,
) -> None:
    """An inward remittance with one allocation to the shipment's shipping bill."""
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        irm = InwardRemittance(
            tenant_id=ws.tenant_id,
            pack_code="IN",
            reference=reference,
            remittance_date=on,
            currency=currency,
            amount=Decimal(amount),
            allocated_amount=Decimal(0) if reversed_ else Decimal(amount),
            status="unallocated" if reversed_ else "allocated",
        )
        s.add(irm)
        await s.flush()
        s.add(
            RemittanceAllocation(
                tenant_id=ws.tenant_id,
                remittance_id=irm.id,
                shipment_id=uuid.UUID(shipment_id),
                declaration_ref="1234567",
                declaration_date=date(2026, 12, 3),
                port_code="INNSA1",
                amount=Decimal(amount),
                reversed_at=datetime(2026, 12, 5, tzinfo=UTC) if reversed_ else None,
                reversal_reason="Mapped to the wrong bill" if reversed_ else None,
            )
        )


async def india_world(client: httpx.AsyncClient, ws: Workspace) -> World:
    """An Indian exporter with its IEC, a USD account with an AD code and a shipment invoiced."""
    r = await client.post(
        f"{API}/registrations", json={"type_code": "IEC", "number": IEC}, headers=ws.headers()
    )
    assert r.status_code == 201, r.text
    account = await client.post(
        f"{API}/bank-accounts",
        json={
            "label": "USD EEFC",
            "kind": "eefc",
            "currency": "USD",
            "country": "IN",
            "account_holder": "Synthetic Exports Pvt Ltd",
            "bank_name": "Synthetic Bank Ltd",
            "bank_address": "Fort Branch, Mumbai 400001",
            "account_number": IN_ACCOUNT,
            "swift_bic": IN_SWIFT,
            "ad_code": AD_CODE,
        },
        headers=ws.headers(),
    )
    assert account.status_code == 201, account.text
    w = await world(client, ws)
    await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    return w


async def ci_number(client: httpx.AsyncClient, ws: Workspace, sid: str) -> str:
    """The number of the shipment's commercial invoice (drafted by `india_world`)."""
    listed = (await get(client, ws, f"{GENERATED}?shipment_id={sid}&type=CI"))["items"]
    return str(listed[0]["doc_number"])


async def generated(client: httpx.AsyncClient, ws: Workspace, sid: str) -> list[dict[str, Any]]:
    page = await get(client, ws, f"{GENERATED}?shipment_id={sid}&type=AD_LETTER")
    items: list[dict[str, Any]] = page["items"]
    return items


# ------------------------------------------------------------------ AC2 broker authority


async def test_cb_auth_for_the_shipments_broker(client: httpx.AsyncClient, ws: Workspace) -> None:
    form = pack_document("IN", "CB_AUTH")
    assert form is not None
    w = await india_world(client, ws)
    sid = w.shipment["id"]
    broker = await broker_on(client, ws, sid)
    gen = await generate(client, ws, "CB_AUTH", shipment_id=sid)
    assert gen["document_type_code"] == "CB_AUTH"
    assert gen["document_type_name"] == "Letter of authority to the customs broker"
    assert gen["status"] == "proposed"
    assert re.fullmatch(r"CBA/[^/]+/0001", gen["doc_number"]), gen["doc_number"]
    html = await html_of(client, ws, gen)
    assert form.title in html
    assert f"<h3>To</h3><div>{broker}</div><div>12 Dock Road</div>" in html  # addressed to it
    assert broker in row(html, "Customs broker (name and address)")
    assert IEC in row(html, "Importer-Exporter Code (IEC)")
    assert w.shipment["ref"] in row(html, "Shipment reference")
    assert await ci_number(client, ws, sid) in row(html, "Invoice No. & Date")
    assert "INNSA" in row(html, "Port of export")
    assert "this shipment only" in html
    data = (await get(client, ws, f"{DOCS}/{gen['document_id']}/data"))["data"]
    pack_form = data["master"]["pack_form"]
    assert pack_form["purpose"] is None
    assert pack_form["verified"] is False
    licence = next(r for r in pack_form["rows"] if r["key"] == "broker.licence")
    assert licence["value"] is None  # no licence id in party data: blank, for the person


async def test_cb_auth_without_broker_is_409(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await india_world(client, ws)
    before = (await get(client, ws, GENERATED))["items"]
    for url in (GEN, f"{GEN}/preview"):
        r = await client.post(
            url, json={"type": "CB_AUTH", "shipment_id": w.shipment["id"]}, headers=ws.headers()
        )
        assert r.status_code == 409, r.text
        assert r.json()["details"] == {"code": "customs_broker_required"}
    assert (await get(client, ws, GENERATED))["items"] == before


# ------------------------------------------------------------------ AC3 purposes


@pytest.mark.parametrize("purpose", PURPOSES)
async def test_ad_letter_per_purpose(
    client: httpx.AsyncClient, ws: Workspace, purpose: str
) -> None:
    form = pack_document("IN", "AD_LETTER", purpose)
    assert form is not None
    w = await india_world(client, ws)
    sid = w.shipment["id"]
    await shipping_bill(ws, sid, number="7654321")
    await remittance(ws, sid, "IRM0012345678", "12500.00")
    await remittance(ws, sid, "IRM0099999999", "3000.00", currency="EUR", on=date(2026, 12, 2))
    await remittance(ws, sid, "IRM0REVERSED01", "999.00", reversed_=True)
    gen = await generate(client, ws, "AD_LETTER", shipment_id=sid, purpose=purpose)
    assert gen["document_type_name"] == "Letter to the AD bank"
    assert re.fullmatch(r"ADL/[^/]+/0001", gen["doc_number"]), gen["doc_number"]
    html = await html_of(client, ws, gen)
    assert form.title in html
    assert "<h3>To</h3><div>Synthetic Bank Ltd</div><div>Fort Branch, Mumbai 400001</div>" in html
    assert "Synthetic Bank Ltd" in row(html, "AD bank (name and branch address)")
    assert AD_CODE in row(html, "AD code")
    assert "7654321" in row(html, "Shipping bill number")
    assert "2026-12-03" in row(html, "Shipping bill date")
    assert "INNSA1" in row(html, "Port code")
    assert await ci_number(client, ws, sid) in row(html, "Invoice number")
    assert "USD" in row(html, "Invoice currency")
    for line in (form.declaration or "").splitlines():
        assert line in html
    data = (await get(client, ws, f"{DOCS}/{gen['document_id']}/data"))["data"]
    assert data["master"]["pack_form"]["purpose"] == purpose
    items = data["master"]["pack_form"]["items"]
    if purpose == "irm_realisation":
        # Every active allocation, in the remittance's own currency; the reversed one left out.
        assert [(i["reference"], i["currency"], i["amount"]) for i in items] == [
            ("IRM0012345678", "USD", "12500.0000"),
            ("IRM0099999999", "EUR", "3000.0000"),
        ]
        assert "<td>IRM0012345678</td><td>2026-11-30</td><td>USD</td>" in html
        assert '<td class="num">12,500.00</td><td>1234567</td><td>INNSA1</td>' in html
        assert '<td>IRM0099999999</td><td>2026-12-02</td><td>EUR</td><td class="num">3,000.00' in (
            html
        )
        assert "IRM0REVERSED01" not in html
    else:
        assert items == []
        assert "IRM0012345678" not in html


async def test_purpose_errors(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await india_world(client, ws)
    sid = w.shipment["id"]
    await broker_on(client, ws, sid)
    await shipping_bill(ws, sid, number="7654321")
    before = (await get(client, ws, GENERATED))["items"]
    cases: list[tuple[dict[str, Any], dict[str, Any]]] = [
        (
            {"type": "AD_LETTER"},
            {"code": "purpose_required", "type": "AD_LETTER", "purposes": PURPOSES},
        ),
        (
            {"type": "AD_LETTER", "purpose": "write_off"},
            {
                "code": "purpose_unknown",
                "type": "AD_LETTER",
                "purpose": "write_off",
                "purposes": PURPOSES,
            },
        ),
        (
            {"type": "CB_AUTH", "purpose": "bill_submission"},
            {"code": "purpose_not_supported", "type": "CB_AUTH", "purpose": "bill_submission"},
        ),
        (
            {"type": "CI", "purpose": "bill_submission"},
            {"code": "purpose_not_supported", "type": "CI", "purpose": "bill_submission"},
        ),
    ]
    for body, details in cases:
        for url in (GEN, f"{GEN}/preview"):
            r = await client.post(url, json={**body, "shipment_id": sid}, headers=ws.headers())
            assert r.status_code == 422, (body, r.text)
            assert r.json()["details"] == details, body
    bad = await client.post(
        GEN,
        json={"type": "AD_LETTER", "purpose": "Not A Code", "shipment_id": sid},
        headers=ws.headers(),
    )
    assert bad.status_code == 422
    assert (await get(client, ws, GENERATED))["items"] == before  # nothing stored
    preview = await client.post(
        f"{GEN}/preview",
        json={"type": "AD_LETTER", "purpose": "bill_submission", "shipment_id": sid},
        headers=ws.headers(),
    )
    assert preview.status_code == 200, preview.text
    assert "7654321" in preview.text
    assert (await get(client, ws, GENERATED))["items"] == before


async def test_ad_letter_guards(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await india_world(client, ws)
    sid = w.shipment["id"]
    await shipping_bill(ws, sid, number=None)  # a draft has no number

    async def refused(purpose: str, code: str) -> None:
        for url in (GEN, f"{GEN}/preview"):
            r = await client.post(
                url,
                json={"type": "AD_LETTER", "purpose": purpose, "shipment_id": sid},
                headers=ws.headers(),
            )
            assert r.status_code == 409, r.text
            assert r.json()["details"] == {"code": code}

    await refused("bill_submission", "shipping_bill_required")
    await refused("edpms_closure", "shipping_bill_required")
    await refused("irm_realisation", "no_remittance_allocated")
    await remittance(ws, sid, "IRM0REVERSED02", "100.00", reversed_=True)
    await refused("irm_realisation", "no_remittance_allocated")  # reversed ones don't count
    await remittance(ws, sid, "IRM0ACTIVE0001", "100.00")
    await generate(client, ws, "AD_LETTER", shipment_id=sid, purpose="irm_realisation")
    assert await generated(client, ws, sid)


# ------------------------------------------------------------------ AC4 one lineage per purpose


async def test_each_purpose_has_its_own_versions(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await india_world(client, ws)
    sid = w.shipment["id"]
    await shipping_bill(ws, sid, number="7654321")
    await remittance(ws, sid, "IRM0012345678", "12500.00")
    first = await generate(
        client, ws, "AD_LETTER", shipment_id=sid, purpose="bill_submission", doc_date="2026-12-04"
    )
    irm = await generate(client, ws, "AD_LETTER", shipment_id=sid, purpose="irm_realisation")
    assert first["doc_number"] != irm["doc_number"]
    by_id = {g["id"]: g for g in await generated(client, ws, sid)}
    assert by_id[first["id"]]["status"] == "proposed"
    assert by_id[irm["id"]]["status"] == "proposed"  # two lineages
    second = await generate(
        client, ws, "AD_LETTER", shipment_id=sid, purpose="bill_submission", doc_date="2026-12-05"
    )
    assert second["doc_number"] == first["doc_number"]  # a new version keeps its number
    by_id = {g["id"]: g for g in await generated(client, ws, sid)}
    assert by_id[first["id"]]["status"] == "superseded"
    assert by_id[second["id"]]["status"] == "proposed"
    assert by_id[irm["id"]]["status"] == "proposed"  # only its own purpose is superseded
    docs = {
        g["id"]: (await get(client, ws, f"{API}/documents/{g['document_id']}"))
        for g in (first, second, irm)
    }
    assert docs[second["id"]]["lineage_id"] == docs[first["id"]]["lineage_id"]
    assert docs[second["id"]]["version"] == 2
    assert docs[irm["id"]]["lineage_id"] != docs[first["id"]]["lineage_id"]
    assert docs[irm["id"]]["is_current"] is True
    # The data editor's refresh loads the same purpose's letter.
    data = await client.get(f"{DOCS}/{irm['document_id']}/data", headers=ws.headers())
    assert data.status_code == 200, data.text
    r = await client.put(
        f"{DOCS}/{irm['document_id']}/data",
        json={
            "overrides": {"master.pack_form.rows.0.value": "Synthetic Bank Ltd, Fort"},
            "reason": "Edited",
        },
        headers={**ws.headers(), "If-Match": data.headers["etag"]},
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["master"]["pack_form"]["purpose"] == "irm_realisation"
    assert r.json()["data"]["master"]["pack_form"]["rows"][0]["value"] == "Synthetic Bank Ltd, Fort"
    assert r.json()["data"]["master"]["pack_form"]["items"][0]["reference"] == "IRM0012345678"


async def test_the_out_of_date_check_reloads_the_same_purpose(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """The staleness check reloads an AD_LETTER with its stored purpose (no 422
    `purpose_required`): a bank change flags the issued letter out of date."""
    t0 = clock.now()
    w = await india_world(client, ws)
    sid = w.shipment["id"]
    await shipping_bill(ws, sid, number="7654321")
    gen = await generate(client, ws, "AD_LETTER", shipment_id=sid, purpose="bill_submission")
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE generated_documents SET status = 'issued' WHERE id = :i"),
            {"i": uuid.UUID(gen["id"])},
        )
    accounts = (await get(client, ws, f"{API}/bank-accounts"))["items"]
    account = next(a for a in accounts if a["ad_code"] == AD_CODE)
    with clock.frozen_at(t0):
        r = await client.patch(
            f"{API}/bank-accounts/{account['id']}",
            json={"bank_name": "Renamed Synthetic Bank"},
            headers={**ws.headers(), "If-Match": f'W/"{account["version"]}"'},
        )
        assert r.status_code == 200, r.text
    at = t0 + timedelta(minutes=3)
    with clock.frozen_at(at):
        report = await TimerDispatchService(ws.sessions).fire_due(
            ctx_for(ws, ActorType.SYSTEM), now=at
        )
    assert report.failed == 0
    flagged = await get(client, ws, f"{GENERATED}/{gen['id']}")
    assert flagged["staleness_checked_at"] is not None
    assert flagged["out_of_date"] is True  # it was reloaded, not refused
    assert any(p.startswith("master.bank") for p in flagged["changed_fields"])


# ------------------------------------------------------------------ AC5 not offered elsewhere


async def test_not_offered_outside_india(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    de = await make_workspace(country="DE", currency="EUR")
    w = await world(client, de)
    before = (await get(client, de, GENERATED))["items"]
    for body in (
        {"type": "CB_AUTH"},
        {"type": "AD_LETTER", "purpose": "bill_submission"},
        {"type": "AD_LETTER"},
    ):
        for url in (GEN, f"{GEN}/preview"):
            r = await client.post(
                url, json={**body, "shipment_id": w.shipment["id"]}, headers=de.headers()
            )
            assert r.status_code == 422, r.text
            assert r.json()["details"] == {
                "code": "doc_type_not_offered",
                "type": body["type"],
                "country": "DE",
            }
    assert (await get(client, de, GENERATED))["items"] == before
    builtins = {b["document_type_code"]: b for b in await get(client, de, f"{TEMPLATES}/builtin")}
    assert builtins["CB_AUTH"]["countries"] == ["IN"]
    assert builtins["AD_LETTER"]["countries"] == ["IN"]
    assert builtins["CB_AUTH"]["name"] == "Letter of authority to the customs broker"
    assert builtins["AD_LETTER"]["name"] == "Letter to the AD bank"


# ------------------------------------------------------------------ AC6 isolation and permission


async def test_other_tenant_gets_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    w = await india_world(client, ws)
    sid = w.shipment["id"]
    await shipping_bill(ws, sid, number="7654321")
    gen = await generate(client, ws, "AD_LETTER", shipment_id=sid, purpose="bill_submission")
    for path in (f"{GENERATED}/{gen['id']}", f"{GENERATED}/{gen['id']}/html"):
        r = await client.get(path, headers=other_ws.headers())
        assert r.status_code == 404, r.text
    r = await client.get(f"{DOCS}/{gen['document_id']}/data", headers=other_ws.headers())
    assert r.status_code == 404, r.text
    assert (await get(client, other_ws, GENERATED))["items"] == []


async def test_generate_needs_documents_write(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await india_world(client, ws)
    sid = w.shipment["id"]
    await broker_on(client, ws, sid)
    viewer = await ws.add_member(Role.VIEWER)
    r = await client.post(GEN, json={"type": "CB_AUTH", "shipment_id": sid}, headers=viewer)
    assert r.status_code == 403, r.text
    gen = await generate(client, ws, "CB_AUTH", shipment_id=sid)
    assert (await client.get(f"{GENERATED}/{gen['id']}", headers=viewer)).status_code == 200
