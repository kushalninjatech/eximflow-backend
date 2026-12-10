"""The broker's checklist compared field by field with our records (CUS-03, #647, ADR 0720), over
HTTP: compare, decide, rounds between versions, the approve guard, AI off, isolation.

The checklist's fields are typed through `PATCH /documents/{id}/fields/{key}` (the manual twin of
Document reading); our records are a synthetic shipment with one line and a received invoice."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.ai_run import AIRun
from app.models.audit import AuditLog, DomainEvent
from app.models.extraction import ExtractionRun
from tests.integration.compose.support import world
from tests.integration.conftest import Workspace
from tests.integration.customs.conftest import (
    API,
    add_checklist,
    code,
    make_party,
    make_shipment,
    match,
    ok,
)
from tests.synthetic_documents import pdf

pytestmark = pytest.mark.asyncio

INVOICE_NO = "SYN-2026-0417"
LINE_DESC = "Acetone 99.5% min, 160 kg drums"
# Agrees with the world's shipment except the item quantity (ours: 16000 KGM).
HEADER = {
    "invoice.number": INVOICE_NO,
    "incoterm": "FOB",
    "transport.pol": "INNSA1",
    "transport.pod": "DEHAM",
    "invoice.currency": "USD",
    "goods.destination_country": "Germany",
}
ROW = {
    "line.description": LINE_DESC,
    "line.hs_code": "2914.11.00",
    "line.quantity": "15000 KGS",
}


@dataclass
class Case:
    sid: str
    doc: str  # the checklist version's document
    etags: dict[str, str]  # field key -> ETag of the typed checklist field


def job_url(sid: str) -> str:
    return f"{API}/shipments/{sid}/customs-job"


def comparison_url(sid: str, version: int = 1) -> str:
    return f"{job_url(sid)}/checklists/{version}/comparison"


def decision_url(sid: str, finding_id: str, version: int = 1) -> str:
    return f"{job_url(sid)}/checklists/{version}/findings/{finding_id}/decision"


async def type_field(
    client: httpx.AsyncClient,
    ws: Workspace,
    doc: str,
    key: str,
    value: str,
    *,
    row: int | None = None,
    etag: str | None = None,
) -> str:
    headers = {**ws.headers(), **({"If-Match": etag} if etag else {})}
    r = await client.patch(
        f"{API}/documents/{doc}/fields/{key}",
        json={"value": value, "reason": "Typed from the broker's checklist"},
        params={"row_index": row} if row is not None else None,
        headers=headers,
    )
    assert r.status_code == 200, r.text
    return str(r.headers["ETag"])


async def received_invoice(client: httpx.AsyncClient, ws: Workspace, sid: str) -> None:
    r = await client.post(
        f"{API}/documents",
        files={"file": ("ci.pdf", pdf([["CI", uuid.uuid4().hex]]), "application/pdf")},
        data={"document_type_code": "CI", "shipment_id": sid},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    body = r.json()
    doc = (body.get("document") or body)["id"]
    await type_field(client, ws, doc, "invoice.number", INVOICE_NO)


async def checklist_version(
    client: httpx.AsyncClient,
    ws: Workspace,
    sid: str,
    header: dict[str, str] | None = None,
    row: dict[str, str] | None = None,
) -> Case:
    version = await ok(await add_checklist(client, ws, sid, f"Checklist {uuid.uuid4().hex}"), 201)
    doc = str(version["document_id"])
    etags: dict[str, str] = {}
    for key, value in (HEADER if header is None else header).items():
        etags[key] = await type_field(client, ws, doc, key, value)
    for key, value in (ROW if row is None else row).items():
        etags[key] = await type_field(client, ws, doc, key, value, row=0)
    return Case(sid, doc, etags)


async def shipment_case(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> Case:
    w = await world(client, ws)
    sid = str(w.shipment["id"])
    await received_invoice(client, ws, sid)
    return await checklist_version(client, ws, sid, **kw)


async def compare(
    client: httpx.AsyncClient, ws: Workspace, sid: str, version: int = 1
) -> dict[str, Any]:
    return await ok(await client.post(comparison_url(sid, version), headers=ws.headers()))


def by_key(data: dict[str, Any]) -> dict[tuple[str, str | None], dict[str, Any]]:
    return {(f["field_key"], f["row_ref"]): f for f in data["findings"]}


async def decide(
    client: httpx.AsyncClient,
    ws: Workspace,
    sid: str,
    finding: dict[str, Any],
    decision: str,
    *,
    version: int = 1,
    note: str | None = None,
) -> httpx.Response:
    body: dict[str, Any] = {"decision": decision}
    if note is not None:
        body["note"] = note
    return await client.post(
        decision_url(sid, finding["id"], version),
        json=body,
        headers={**ws.headers(), **match(finding["version"])},
    )


async def count[T](ws: Workspace, model: type[T], *conditions: object) -> int:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        stmt = select(func.count()).select_from(model).where(*conditions)  # type: ignore[arg-type]
        return int((await s.execute(stmt)).scalar_one())


async def events(ws: Workspace, sid: str, type_: str) -> int:
    return await count(
        ws, DomainEvent, DomainEvent.type == type_, DomainEvent.subject_id == uuid.UUID(sid)
    )


# ---------------------------------------------------------------- AC3 compare


async def test_compare_stores_and_returns(client: httpx.AsyncClient, ws: Workspace) -> None:
    case = await shipment_case(client, ws)
    never = await ok(await client.get(comparison_url(case.sid), headers=ws.headers()))
    assert never["compared_at"] is None
    assert never["findings"] == []
    assert never["status"] == "pending"
    audits_before = await count(ws, AuditLog, AuditLog.subject_id == uuid.UUID(case.sid))

    data = await compare(client, ws, case.sid)
    assert data["compared_at"] is not None
    assert data["version_no"] == 1
    assert data["document_id"] == case.doc
    assert data["previous_version_no"] is None
    found = by_key(data)
    number = found[("invoice.number", None)]
    assert (number["result"], number["our_source"], number["our_value"]) == (
        "match",
        "CI",
        INVOICE_NO,
    )
    assert number["checklist_confirmed"] is True
    assert number["label"] == "Invoice number"
    assert found[("transport.pol", None)]["result"] == "match"  # INNSA1 vs INNSA
    assert found[("goods.destination_country", None)]["result"] == "match"  # Germany vs DE
    assert found[("incoterm", None)]["result"] == "match"
    qty = found[("line.quantity", "line:1")]
    assert (qty["result"], qty["rule"], qty["label"]) == (
        "blocking",
        "line_quantity",
        "Item 1: Quantity",
    )
    assert (qty["checklist_value"], qty["our_value"]) == ("15000 KGS", "16000 KGM")
    assert found[("line.hs_code", "line:1")]["result"] == "match"
    # We always expect the exporter's declaration; the checklist didn't show it.
    declaration = found[("customs.exporter_declaration", None)]
    assert (declaration["result"], declaration["checklist_value"]) == ("not_read", None)
    assert all(f["round_status"] is None for f in data["findings"])
    assert data["summary"]["blocking"] == 1
    assert data["summary"]["open_blocking"] == 1
    assert data["summary"]["match"] >= 5
    assert data["suggested_corrections"] == []
    # Rule order: header fields first, item lines after.
    keys = [f["field_key"] for f in data["findings"]]
    assert keys.index("invoice.number") < keys.index("transport.pol") < keys.index("line.quantity")

    assert await events(ws, case.sid, "customs_checklist.compared") == 1
    audits = await count(ws, AuditLog, AuditLog.subject_id == uuid.UUID(case.sid))
    assert audits == audits_before + 1
    again = await ok(await client.get(comparison_url(case.sid), headers=ws.headers()))
    assert again == data
    assert await events(ws, case.sid, "customs_checklist.compared") == 1


async def test_rerun_keeps_unchanged_decisions(client: httpx.AsyncClient, ws: Workspace) -> None:
    case = await shipment_case(client, ws, header={**HEADER, "incoterm": "CIF"})
    found = by_key(await compare(client, ws, case.sid))
    qty, incoterm = found[("line.quantity", "line:1")], found[("incoterm", None)]
    assert incoterm["result"] == "blocking"
    await ok(await decide(client, ws, case.sid, qty, "broker_right"))
    await ok(await decide(client, ws, case.sid, incoterm, "dismissed"))

    same = by_key(await compare(client, ws, case.sid))
    assert same[("line.quantity", "line:1")]["decision"] == "broker_right"
    assert same[("incoterm", None)]["decision"] == "dismissed"
    assert same[("line.quantity", "line:1")]["id"] == qty["id"]

    await type_field(client, ws, case.doc, "incoterm", "CFR", etag=case.etags["incoterm"])
    rerun = by_key(await compare(client, ws, case.sid))
    changed = rerun[("incoterm", None)]
    assert (changed["checklist_value"], changed["result"], changed["decision"]) == (
        "CFR",
        "blocking",
        None,
    )
    assert changed["decided_at"] is None
    assert rerun[("line.quantity", "line:1")]["decision"] == "broker_right"
    assert await events(ws, case.sid, "customs_checklist.compared") == 3


async def test_compare_refused_when_decided_or_not_latest(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    case = await shipment_case(client, ws)
    await compare(client, ws, case.sid)
    await checklist_version(client, ws, case.sid, header={}, row={})
    old = await client.post(comparison_url(case.sid, 1), headers=ws.headers())
    assert old.status_code == 409
    assert code(old) == "checklist_not_latest"
    approved = await client.post(
        f"{job_url(case.sid)}/checklists/2/decision",
        json={"decision": "approve"},
        headers=ws.headers(),
    )
    await ok(approved)
    decided = await client.post(comparison_url(case.sid, 2), headers=ws.headers())
    assert decided.status_code == 409
    assert code(decided) == "checklist_decided"
    missing = await client.post(comparison_url(case.sid, 9), headers=ws.headers())
    assert missing.status_code == 404


async def test_compare_refused_while_reading(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = (await make_shipment(client, ws))["id"]
    case = await checklist_version(client, ws, sid, header={"incoterm": "FOB"}, row={})
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        s.add(
            ExtractionRun(
                tenant_id=ws.tenant_id,
                document_id=uuid.UUID(case.doc),
                trigger="manual",
                status="running",
                state={},
                ai_run_ids=[],
            )
        )
    r = await client.post(comparison_url(sid), headers=ws.headers())
    assert r.status_code == 409
    assert code(r) == "checklist_reading"
    assert r.json()["details"]["status"] == "running"
    assert await events(ws, sid, "customs_checklist.compared") == 0


# ---------------------------------------------------------------- AC4 decisions


async def test_decide_finding(client: httpx.AsyncClient, ws: Workspace) -> None:
    case = await shipment_case(client, ws)
    qty = by_key(await compare(client, ws, case.sid))[("line.quantity", "line:1")]
    assert qty["version"] == 1
    r = await decide(client, ws, case.sid, qty, "ask_broker", note="16,000 KGS per packing list")
    decided = await ok(r)
    assert r.headers["ETag"] == 'W/"2"'
    assert decided["decision"] == "ask_broker"
    assert decided["decision_note"] == "16,000 KGS per packing list"
    assert decided["decided_at"] is not None
    assert decided["decided_by"] is not None
    assert decided["version"] == 2
    data = await ok(await client.get(comparison_url(case.sid), headers=ws.headers()))
    assert data["suggested_corrections"] == [
        {
            "field": "Item 1: Quantity",
            "found": "15000 KGS",
            "expected": "16000 KGM",
            "note": "16,000 KGS per packing list",
        }
    ]
    assert data["summary"]["open_blocking"] == 1  # asked of the broker: still open
    assert await events(ws, case.sid, "customs_checklist.finding_decided") == 1
    audits = await count(
        ws,
        AuditLog,
        AuditLog.subject_id == uuid.UUID(case.sid),
        AuditLog.summary.contains("Item 1: Quantity"),
    )
    assert audits == 1


async def test_decide_not_decidable(client: httpx.AsyncClient, ws: Workspace) -> None:
    case = await shipment_case(client, ws)
    found = by_key(await compare(client, ws, case.sid))
    for key in (("invoice.number", None), ("customs.exporter_declaration", None)):
        r = await decide(client, ws, case.sid, found[key], "dismissed")
        assert r.status_code == 409, key
        assert code(r) == "finding_not_decidable"
    unknown = {"id": str(uuid.uuid4()), "version": 1}
    assert (await decide(client, ws, case.sid, unknown, "dismissed")).status_code == 404
    # A decided checklist takes no more decisions.
    await ok(
        await client.post(
            f"{job_url(case.sid)}/checklists/1/decision",
            json={"decision": "return", "corrections": [{"field": "Item 1: Quantity"}]},
            headers=ws.headers(),
        )
    )
    late = await decide(client, ws, case.sid, found[("line.quantity", "line:1")], "dismissed")
    assert late.status_code == 409
    assert code(late) == "checklist_decided"


async def test_decide_on_superseded_version_409(client: httpx.AsyncClient, ws: Workspace) -> None:
    case = await shipment_case(client, ws)
    qty = by_key(await compare(client, ws, case.sid))[("line.quantity", "line:1")]
    await checklist_version(client, ws, case.sid, header={}, row={})  # v2 supersedes v1
    r = await decide(client, ws, case.sid, qty, "dismissed")
    assert r.status_code == 409
    assert code(r) == "checklist_decided"
    assert r.json()["details"]["status"] == "superseded"
    assert await events(ws, case.sid, "customs_checklist.finding_decided") == 0


async def test_decide_needs_if_match(client: httpx.AsyncClient, ws: Workspace) -> None:
    case = await shipment_case(client, ws)
    qty = by_key(await compare(client, ws, case.sid))[("line.quantity", "line:1")]
    url = decision_url(case.sid, qty["id"])
    body = {"decision": "dismissed"}
    assert (await client.post(url, json=body, headers=ws.headers())).status_code == 428
    stale = await client.post(url, json=body, headers={**ws.headers(), **match(5)})
    assert stale.status_code == 412
    bad = await client.post(url, json={"decision": "ignore"}, headers={**ws.headers(), **match(1)})
    assert bad.status_code == 422
    assert await events(ws, case.sid, "customs_checklist.finding_decided") == 0


# ---------------------------------------------------------------- AC5 rounds


async def test_rounds_between_versions(client: httpx.AsyncClient, ws: Workspace) -> None:
    case = await shipment_case(client, ws, header={**HEADER, "invoice.number": "SYN-2026-0471"})
    v1 = by_key(await compare(client, ws, case.sid))
    assert v1[("transport.pol", None)]["result"] == "match"
    await ok(await decide(client, ws, case.sid, v1[("invoice.number", None)], "ask_broker"))
    await ok(await decide(client, ws, case.sid, v1[("line.quantity", "line:1")], "ask_broker"))

    await checklist_version(client, ws, case.sid, header={**HEADER, "transport.pol": "INMUN1"})
    data = await compare(client, ws, case.sid, version=2)
    assert data["previous_version_no"] == 1
    v2 = by_key(data)
    assert v2[("invoice.number", None)]["round_status"] == "fixed"
    assert v2[("line.quantity", "line:1")]["round_status"] == "still_open"
    pol = v2[("transport.pol", None)]
    assert (pol["result"], pol["round_status"]) == ("blocking", "changed_unasked")
    assert v2[("incoterm", None)]["round_status"] is None
    summary = data["summary"]
    assert (summary["fixed"], summary["still_open"], summary["changed_unasked"]) == (1, 1, 1)
    # Decisions belong to their version: version 2 starts undecided.
    assert v2[("line.quantity", "line:1")]["decision"] is None


# ---------------------------------------------------------------- AC6 approve guard


async def test_approve_blocked_by_open_blocking(client: httpx.AsyncClient, ws: Workspace) -> None:
    case = await shipment_case(client, ws, header={**HEADER, "incoterm": "CIF"})
    found = by_key(await compare(client, ws, case.sid))
    blocking = sorted(f["id"] for f in found.values() if f["result"] == "blocking")
    assert len(blocking) == 2
    approve = f"{job_url(case.sid)}/checklists/1/decision"
    r = await client.post(approve, json={"decision": "approve"}, headers=ws.headers())
    assert r.status_code == 409
    details = r.json()["details"]
    assert details["code"] == "checklist_blocking_differences"
    assert details["count"] == 2
    assert sorted(details["finding_ids"]) == blocking
    # Asking the broker keeps it open.
    await ok(await decide(client, ws, case.sid, found[("incoterm", None)], "ask_broker"))
    r = await client.post(approve, json={"decision": "approve"}, headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"]["count"] == 2
    # Returning is never blocked: the suggested corrections go to the broker.
    data = await ok(await client.get(comparison_url(case.sid), headers=ws.headers()))
    returned = await ok(
        await client.post(
            approve,
            json={"decision": "return", "corrections": data["suggested_corrections"]},
            headers=ws.headers(),
        )
    )
    assert returned["status"] == "returned"
    assert returned["corrections"][0]["field"] == "Incoterm"


async def test_approve_after_decisions(client: httpx.AsyncClient, ws: Workspace) -> None:
    case = await shipment_case(client, ws, header={**HEADER, "incoterm": "CIF"})
    found = by_key(await compare(client, ws, case.sid))
    await ok(await decide(client, ws, case.sid, found[("incoterm", None)], "broker_right"))
    await ok(await decide(client, ws, case.sid, found[("line.quantity", "line:1")], "dismissed"))
    approved = await ok(
        await client.post(
            f"{job_url(case.sid)}/checklists/1/decision",
            json={"decision": "approve"},
            headers=ws.headers(),
        )
    )
    assert approved["status"] == "approved"


async def test_uncompared_checklist_approves(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = (await make_shipment(client, ws))["id"]
    await ok(await add_checklist(client, ws, sid, "Checklist v1"), 201)
    approved = await ok(
        await client.post(
            f"{job_url(sid)}/checklists/1/decision",
            json={"decision": "approve"},
            headers=ws.headers(),
        )
    )
    assert approved["status"] == "approved"


# ---------------------------------------------------------------- AC7 manual twin


async def test_typed_fields_compared_with_ai_off(client: httpx.AsyncClient, ws: Workspace) -> None:
    off = await client.put(
        f"{API}/ai/features/document_reading", json={"enabled": False}, headers=ws.headers()
    )
    assert off.status_code == 200, off.text
    runs_before = await count(ws, AIRun)
    case = await shipment_case(client, ws)
    data = await compare(client, ws, case.sid)
    typed = [f for f in data["findings"] if f["checklist_value"] is not None]
    assert len(typed) >= len(HEADER)
    assert all(f["checklist_confirmed"] for f in typed)
    assert all(f["document_field_id"] for f in typed)
    assert by_key(data)[("line.quantity", "line:1")]["result"] == "blocking"
    assert await count(ws, AIRun) == runs_before


# ---------------------------------------------------------------- AC8 isolation and roles


async def test_other_tenant_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    case = await shipment_case(client, ws)
    qty = by_key(await compare(client, ws, case.sid))[("line.quantity", "line:1")]
    theirs = other_ws.headers()
    assert (await client.get(comparison_url(case.sid), headers=theirs)).status_code == 404
    assert (await client.post(comparison_url(case.sid), headers=theirs)).status_code == 404
    r = await client.post(
        decision_url(case.sid, qty["id"]),
        json={"decision": "dismissed"},
        headers={**theirs, **match(1)},
    )
    assert r.status_code == 404
    assert await events(ws, case.sid, "customs_checklist.finding_decided") == 0


async def test_other_entity_404(client: httpx.AsyncClient, ws: Workspace) -> None:
    entities = (await ok(await client.get(f"{API}/entities", headers=ws.headers())))["items"]
    default = next(e for e in entities if e["is_default"])["id"]
    other = (
        await ok(
            await client.post(
                f"{API}/entities",
                json={
                    "code": "GUJ",
                    "legal_name": f"Synthetic Gujarat Exports {uuid.uuid4().hex[:6]}",
                    "country": "IN",
                    "base_currency": "INR",
                    "timezone": "Asia/Kolkata",
                },
                headers=ws.headers(),
            ),
            201,
        )
    )["id"]
    in_other = {**ws.headers(), "X-Entity-Id": other}
    customer = await make_party(client, ws)
    r = await client.post(
        f"{API}/shipments",
        json={
            "customer_id": customer,
            "origin_country": "IN",
            "destination_country": "DE",
            "pol": "INNSA",
            "pod": "DEHAM",
            "incoterm": "FOB",
            "incoterm_place": "Nhava Sheva",
            "payment_method": "advance",
        },
        headers=in_other,
    )
    sid = (await ok(r, 201))["id"]
    await ok(await add_checklist(client, ws, sid, "Checklist v1", headers=in_other), 201)
    member = await ws.add_member(Role.ADMIN)
    me = await ok(await client.get(f"{API}/me", headers=member))
    members = await client.get(f"{API}/workspace/members", headers=ws.headers())
    assert members.status_code == 200, members.text
    row = next(m for m in members.json() if m["user_id"] == me["user_id"])
    await ok(
        await client.put(
            f"{API}/workspace/members/{row['membership_id']}/entities",
            json={"entity_ids": [default]},
            headers=ws.headers(),
        )
    )
    assert (await client.get(comparison_url(sid), headers=member)).status_code == 404
    assert (await client.post(comparison_url(sid), headers=member)).status_code == 404
    assert (await client.get(comparison_url(sid), headers=in_other)).status_code == 200


async def test_viewer_403_on_writes(client: httpx.AsyncClient, ws: Workspace) -> None:
    case = await shipment_case(client, ws)
    qty = by_key(await compare(client, ws, case.sid))[("line.quantity", "line:1")]
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.get(comparison_url(case.sid), headers=viewer)).status_code == 200
    assert (await client.post(comparison_url(case.sid), headers=viewer)).status_code == 403
    r = await client.post(
        decision_url(case.sid, qty["id"]),
        json={"decision": "dismissed"},
        headers={**viewer, **match(1)},
    )
    assert r.status_code == 403
