"""The document editor, finalise, revise, versions and diffs over HTTP (ADR 0095), and the new
built-ins: bill of exchange and bank covering letter (PRN-08, PRN-09)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from sqlalchemy import select

from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.check import Discrepancy
from app.models.compose import DocumentDataOverride
from tests.integration.compose.support import GENERATED, generate, get, world
from tests.integration.conftest import Workspace

DOCS = "/api/v1/documents"


async def data_of(client: httpx.AsyncClient, ws: Workspace, document_id: str) -> httpx.Response:
    r = await client.get(f"{DOCS}/{document_id}/data", headers=ws.headers())
    assert r.status_code == 200, r.text
    return r


async def put_data(
    client: httpx.AsyncClient,
    ws: Workspace,
    document_id: str,
    overrides: dict[str, Any],
    *,
    etag: str | None,
    reason: str | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    h = dict(headers or ws.headers())
    if etag is not None:
        h["If-Match"] = etag
    body: dict[str, Any] = {"overrides": overrides}
    if reason:
        body["reason"] = reason
    return await client.put(f"{DOCS}/{document_id}/data", json=body, headers=h)


# ---------------------------------------------------------------- new built-ins


async def test_bill_of_exchange_and_bank_letter_are_generated_from_master_data(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws, lc_amount="25000,00")
    sid = w.shipment["id"]
    ci = await generate(client, ws, "CI", shipment_id=sid)
    boe = await generate(client, ws, "DRAFT", shipment_id=sid)
    cover = await generate(client, ws, "LC_COVER", shipment_id=sid)
    assert boe["doc_number"].startswith("BOE/")
    assert cover["doc_number"].startswith("LCP/")
    assert boe["template_ref"].startswith("builtin:DRAFT:")
    html = (await client.get(f"{GENERATED}/{boe['id']}/html", headers=ws.headers())).text
    assert "FIRST of Exchange" in html
    assert "SECOND of Exchange" in html
    assert "USD TWENTY THOUSAND AND 00/100 ONLY" in html
    assert "DRAWN UNDER DOCUMENTARY CREDIT NO. SYN/LC/" in html
    data = (await data_of(client, ws, boe["document_id"])).json()
    assert data["data"]["master"]["bill"]["tenor"] == "AT SIGHT"
    cover_data = (await data_of(client, ws, cover["document_id"])).json()
    enclosed = [e["type_code"] for e in cover_data["data"]["master"]["enclosures"]]
    assert enclosed == ["DRAFT", "CI"]
    assert cover_data["data"]["master"]["enclosures"][1]["number"] == ci["doc_number"]
    letter = (await client.get(f"{GENERATED}/{cover['id']}/html", headers=ws.headers())).text
    assert "PRESENTATION OF DOCUMENTS" in letter


async def test_a_bill_without_an_lc_is_drawn_on_the_buyer_against_the_invoice(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    sid = w.shipment["id"]
    ci = await generate(client, ws, "CI", shipment_id=sid)
    boe = await generate(client, ws, "DRAFT", shipment_id=sid)
    bill = (await data_of(client, ws, boe["document_id"])).json()["data"]["master"]["bill"]
    assert bill["drawn_under"] == f"AGAINST INVOICE NO. {ci['doc_number']}"
    assert bill["drawee_lines"][0].startswith("Rhein <Synthetic> Chemie")
    assert bill["payee"] == "OURSELVES"


async def test_the_covering_letter_is_a_collection_instruction_without_an_lc(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    sid = w.shipment["id"]
    # Paid in advance: no bank letter at all.
    r = await client.post(
        "/api/v1/documents/generate",
        json={"type": "LC_COVER", "shipment_id": sid},
        headers=ws.headers(),
    )
    assert r.status_code == 409
    got = await client.get(f"/api/v1/shipments/{sid}", headers=ws.headers())
    r = await client.patch(
        f"/api/v1/shipments/{sid}",
        json={"payment_method": "dp"},
        headers={**ws.headers(), "If-Match": got.headers["etag"]},
    )
    assert r.status_code == 200, r.text
    await generate(client, ws, "CI", shipment_id=sid)
    cover = await generate(client, ws, "LC_COVER", shipment_id=sid)
    html = (await client.get(f"{GENERATED}/{cover['id']}/html", headers=ws.headers())).text
    assert "DOCUMENTS FOR COLLECTION" in html
    assert "URC 522" in html
    bill = (await data_of(client, ws, cover["document_id"])).json()["data"]["master"]["bill"]
    assert bill["collection_terms"] == "D/P"


async def test_a_bill_needs_a_shipment(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    r = await client.post(
        "/api/v1/documents/generate",
        json={"type": "DRAFT", "sales_order_id": w.sales_order["id"]},
        headers=ws.headers(),
    )
    assert r.status_code == 409


# ---------------------------------------------------------------- data and overrides


async def test_override_is_rendered_logged_and_kept_apart_from_master_data(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    gen = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    first = await data_of(client, ws, gen["document_id"])
    assert first.headers["etag"] == 'W/"1"'
    body = first.json()
    assert body["overrides"] == []
    assert body["history"] == []
    assert body["data"]["master"]["lines"][0]["marks"] == "RSC/HAM/1-100"
    assert "master.bank" in body["locked_paths"]

    r = await put_data(
        client,
        ws,
        gen["document_id"],
        {"master.lines.0.marks": "RSC/HAM/1-100 MADE IN INDIA"},
        etag=first.headers["etag"],
        reason="Buyer asked for origin in the marks",
    )
    assert r.status_code == 200, r.text
    assert r.headers["etag"] == 'W/"2"'
    after = r.json()
    assert after["data"]["master"]["lines"][0]["marks"] == "RSC/HAM/1-100 MADE IN INDIA"
    assert after["base"]["master"]["lines"][0]["marks"] == "RSC/HAM/1-100"
    assert after["overrides"][0]["path"] == "master.lines.0.marks"
    assert after["overrides"][0]["original"] == "RSC/HAM/1-100"
    assert after["overrides"][0]["changed_by"] == str(ws.owner_id)
    log = after["history"][0]
    assert (log["old_value"], log["new_value"]) == ("RSC/HAM/1-100", "RSC/HAM/1-100 MADE IN INDIA")
    assert log["reason"] == "Buyer asked for origin in the marks"
    # Same version, new bytes: the draft is edited in place.
    html = (await client.get(f"{GENERATED}/{gen['id']}/html", headers=ws.headers())).text
    assert "MADE IN INDIA" in html
    doc = await get(client, ws, f"{DOCS}/{gen['document_id']}")
    assert doc["version"] == 1
    assert doc["is_current"]
    # The history of the record shows it, old -> new.
    audit = await get(
        client, ws, f"/api/v1/audit?subject_type=document&subject_id={gen['document_id']}"
    )
    assert any("master.lines.0.marks" in str(e.get("diffs")) for e in audit["items"])

    # Leaving the path out goes back to master data (logged as well).
    back = await put_data(client, ws, gen["document_id"], {}, etag=r.headers["etag"])
    assert back.status_code == 200
    assert back.json()["overrides"] == []
    assert back.json()["data"]["master"]["lines"][0]["marks"] == "RSC/HAM/1-100"
    assert len(back.json()["history"]) == 2


async def test_override_refusals(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    gen = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    doc_id = gen["document_id"]
    etag = (await data_of(client, ws, doc_id)).headers["etag"]
    # Amounts, our bank and the document number never change here.
    for path, value in (
        ("master.lines.0.amount", "1.00"),
        ("master.bank.iban", "DE89370400440532013000"),
        ("doc_number", "X-1"),
        ("master.currency", "EUR"),
    ):
        r = await put_data(client, ws, doc_id, {path: value}, etag=etag)
        assert r.status_code == 422, path
        assert r.json()["details"]["code"] == "override_path"
    # Nothing is invented: a path that isn't in the data.
    r = await put_data(client, ws, doc_id, {"master.lines.7.marks": "X"}, etag=etag)
    assert r.status_code == 422
    assert r.json()["details"]["paths"] == ["master.lines.7.marks"]
    # The result must still be valid data.
    r = await put_data(client, ws, doc_id, {"master.lines.0.quantity": "lots"}, etag=etag)
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "override_invalid"
    # Concurrency: a stale or missing ETag.
    assert (await put_data(client, ws, doc_id, {}, etag='W/"9"')).status_code == 412
    assert (await put_data(client, ws, doc_id, {}, etag=None)).status_code == 428
    # A viewer can read the data but not change it.
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.get(f"{DOCS}/{doc_id}/data", headers=viewer)).status_code == 200
    r = await put_data(client, ws, doc_id, {}, etag=etag, headers=viewer)
    assert r.status_code == 403


async def test_overriding_a_shared_value_raises_a_finding_that_blocks_finalising(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    sid = w.shipment["id"]
    await generate(client, ws, "PL", shipment_id=sid)
    gen = await generate(client, ws, "CI", shipment_id=sid)
    etag = (await data_of(client, ws, gen["document_id"])).headers["etag"]
    r = await put_data(
        client,
        ws,
        gen["document_id"],
        {"master.consignee_lines": ["SOMEONE ELSE GMBH", "BREMEN"]},
        etag=etag,
    )
    assert r.status_code == 200, r.text
    assert r.json()["blocking_count"] >= 1
    assert r.json()["status"] == "blocked"
    fin = await client.post(f"{DOCS}/{gen['document_id']}/finalize", headers=ws.headers())
    assert fin.status_code == 409
    assert fin.json()["details"]["blocking_rules"]


async def test_data_of_a_received_document_is_409(client: httpx.AsyncClient, ws: Workspace) -> None:
    from tests.synthetic_documents import pdf

    up = await client.post(
        DOCS, files={"file": ("bl.pdf", pdf(), "application/pdf")}, headers=ws.headers()
    )
    assert up.status_code == 201, up.text
    r = await client.get(f"{DOCS}/{up.json()['id']}/data", headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "not_generated"
    assert (
        await client.get(f"{DOCS}/{uuid.uuid4()}/data", headers=ws.headers())
    ).status_code == 404


# ---------------------------------------------------------------- finalise and revise


async def test_finalise_locks_and_closes_the_pending_approval(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    gen = await generate(client, ws, "PL", shipment_id=w.shipment["id"])
    doc_id = gen["document_id"]
    sales = await ws.add_member(Role.SALES)
    r = await client.post(f"{DOCS}/{doc_id}/finalize", headers=sales)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["document"]["status"] == "issued"
    assert body["document"]["locked_at"] is not None
    assert body["generated_document"]["status"] == "issued"
    assert body["closed_approval_ids"] == [gen["approval_id"]]
    approval = await get(client, ws, f"/api/v1/approvals/{gen['approval_id']}")
    assert approval["status"] == "approved"
    assert approval["decided_by"] is not None
    assert approval["outbox_item_id"] is None
    # Idempotent: finalising again returns it as it is.
    again = await client.post(f"{DOCS}/{doc_id}/finalize", headers=ws.headers())
    assert again.status_code == 200
    assert again.json()["closed_approval_ids"] == []
    # Locked: no data change, no metadata change, no archive.
    etag = (await data_of(client, ws, doc_id)).headers["etag"]
    locked = await put_data(client, ws, doc_id, {}, etag=etag)
    assert locked.status_code == 409
    assert locked.json()["details"]["code"] == "document_locked"
    doc = await client.get(f"{DOCS}/{doc_id}", headers=ws.headers())
    patch = await client.patch(
        f"{DOCS}/{doc_id}",
        json={"issuer_name": "Someone"},
        headers={**ws.headers(), "If-Match": doc.headers["etag"]},
    )
    assert patch.status_code == 409
    assert (await client.delete(f"{DOCS}/{doc_id}", headers=ws.headers())).status_code == 409


async def test_finalise_needs_the_permission(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    gen = await generate(client, ws, "PL", shipment_id=w.shipment["id"])
    viewer = await ws.add_member(Role.VIEWER)
    r = await client.post(f"{DOCS}/{gen['document_id']}/finalize", headers=viewer)
    assert r.status_code == 403
    finance = await ws.add_member(Role.FINANCE)
    assert (
        await client.post(f"{DOCS}/{gen['document_id']}/finalize", headers=finance)
    ).status_code == 200


async def test_finalising_a_received_document_waits_for_its_blocking_findings(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    from tests.synthetic_documents import pdf

    w = await world(client, ws)
    up = await client.post(
        DOCS,
        files={"file": ("bl.pdf", pdf(), "application/pdf")},
        data={"document_type_code": "BL", "shipment_id": w.shipment["id"]},
        headers=ws.headers(),
    )
    assert up.status_code == 201, up.text
    doc_id = up.json()["id"]
    run = await client.post(
        "/api/v1/check-runs",
        json={"shipment_id": w.shipment["id"], "fields": {}},
        headers=ws.headers(),
    )
    assert run.status_code in (200, 201), run.text
    await _plant_blocking(ws, w.shipment["id"], run.json()["id"], doc_id)
    r = await client.post(f"{DOCS}/{doc_id}/finalize", headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "blocking_discrepancy"
    assert r.json()["details"]["blocking_rules"] == ["Synthetic blocking rule"]


async def _plant_blocking(ws: Workspace, shipment_id: str, run_id: str, doc_id: str) -> None:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        s.add(
            Discrepancy(
                tenant_id=ws.tenant_id,
                shipment_id=uuid.UUID(shipment_id),
                check_run_id=uuid.UUID(run_id),
                last_check_run_id=uuid.UUID(run_id),
                rule_key="synthetic.rule",
                rule_name="Synthetic blocking rule",
                field_key="consignee.text",
                operator="exact",
                severity="blocking",
                subject_source="BL",
                subject_document_id=uuid.UUID(doc_id),
                sources=[],
                explanation="Synthetic finding",
                fingerprint=uuid.uuid4().hex,
            )
        )


async def test_revise_makes_a_new_version_and_keeps_the_finalised_one(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    gen = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    v1 = gen["document_id"]
    etag = (await data_of(client, ws, v1)).headers["etag"]
    assert (
        await put_data(client, ws, v1, {"master.lines.0.marks": "CARRIED"}, etag=etag)
    ).status_code == 200
    # Only a finalised document is revised.
    early = await client.post(f"{DOCS}/{v1}/revise", json={"reason": "x"}, headers=ws.headers())
    assert early.status_code == 409
    assert early.json()["details"]["code"] == "not_finalized"
    assert (await client.post(f"{DOCS}/{v1}/finalize", headers=ws.headers())).status_code == 200
    bad = await client.post(f"{DOCS}/{v1}/revise", json={}, headers=ws.headers())
    assert bad.status_code == 422

    r = await client.post(
        f"{DOCS}/{v1}/revise", json={"reason": "Buyer's PO number added"}, headers=ws.headers()
    )
    assert r.status_code == 201, r.text
    body = r.json()
    v2 = body["document"]["id"]
    assert body["previous_document_id"] == v1
    assert body["document"]["version"] == 2
    assert body["document"]["revision_reason"] == "Buyer's PO number added"
    assert body["document"]["locked_at"] is None
    assert body["generated_document"]["doc_number"] == gen["doc_number"]
    assert body["generated_document"]["status"] == "proposed"
    assert body["dropped_overrides"] == []
    data = (await data_of(client, ws, v2)).json()
    assert data["data"]["master"]["lines"][0]["marks"] == "CARRIED"
    old = await get(client, ws, f"{DOCS}/{v1}")
    assert old["is_current"] is False
    assert old["locked_at"] is not None
    # The old version can't be revised again, or finalised (it is no longer current).
    again = await client.post(f"{DOCS}/{v1}/revise", json={"reason": "x"}, headers=ws.headers())
    assert again.status_code == 409

    versions = await get(client, ws, f"{DOCS}/{v2}/versions")
    assert [v["version"] for v in versions] == [2, 1]
    assert versions[1]["locked_at"] is not None
    assert versions[0]["revision_reason"] == "Buyer's PO number added"
    assert versions[0]["override_count"] == 1

    diff = await get(client, ws, f"{DOCS}/{v2}/diff")
    assert diff["against_id"] == v1
    assert diff["basis"] == "data"
    assert isinstance(diff["changes"], list)
    other = await generate(client, ws, "PL", shipment_id=w.shipment["id"])
    r = await client.get(f"{DOCS}/{v2}/diff?against={other['document_id']}", headers=ws.headers())
    assert r.status_code == 422
    first = await client.get(f"{DOCS}/{v1}/diff", headers=ws.headers())
    assert first.status_code == 409
    # The changes carried over are logged on the new version too.
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        rows = list(
            (
                await s.execute(
                    select(DocumentDataOverride).where(
                        DocumentDataOverride.document_id == uuid.UUID(v2)
                    )
                )
            ).scalars()
        )
    assert [r.path for r in rows] == ["master.lines.0.marks"]


async def test_revising_a_received_document_means_uploading_a_new_version(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    from tests.synthetic_documents import pdf

    up = await client.post(
        DOCS, files={"file": ("coa.pdf", pdf(), "application/pdf")}, headers=ws.headers()
    )
    doc_id = up.json()["id"]
    assert (await client.post(f"{DOCS}/{doc_id}/finalize", headers=ws.headers())).status_code == 200
    r = await client.post(f"{DOCS}/{doc_id}/revise", json={"reason": "x"}, headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "not_generated"


async def test_editor_reads_are_isolated_between_workspaces(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    w = await world(client, ws)
    gen = await generate(client, ws, "PL", shipment_id=w.shipment["id"])
    for path in ("data", "versions", "diff"):
        r = await client.get(f"{DOCS}/{gen['document_id']}/{path}", headers=other_ws.headers())
        assert r.status_code == 404, path
    r = await client.post(f"{DOCS}/{gen['document_id']}/finalize", headers=other_ws.headers())
    assert r.status_code == 404


async def test_archiving_a_draft_closes_its_pending_finalize_approval(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    gen = await generate(client, ws, "PL", shipment_id=w.shipment["id"])
    r = await client.delete(f"{DOCS}/{gen['document_id']}", headers=ws.headers())
    assert r.status_code == 204, r.text
    approval = await get(client, ws, f"/api/v1/approvals/{gen['approval_id']}")
    assert approval["status"] == "cancelled"
    assert approval["outbox_item_id"] is None
    # A new packing list starts a new document with a new number.
    again = await generate(client, ws, "PL", shipment_id=w.shipment["id"])
    assert again["document_id"] != gen["document_id"]
    assert again["doc_number"] != gen["doc_number"]


async def test_finalising_through_approvals_locks_the_document_too(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    from app.clients.messaging.fake import FakeMessagingSender
    from app.clients.ratelimit.fake import MemoryRateLimiter
    from app.services.outbox_dispatcher import OutboxDispatcher

    w = await world(client, ws)
    gen = await generate(client, ws, "PL", shipment_id=w.shipment["id"])
    r = await client.post(
        f"/api/v1/approvals/{gen['approval_id']}/approve", json={}, headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    await OutboxDispatcher.on_sessions(
        ws.sessions, FakeMessagingSender(), MemoryRateLimiter()
    ).dispatch_tenant(ws.tenant_id)
    doc = await get(client, ws, f"{DOCS}/{gen['document_id']}")
    assert doc["status"] == "issued"
    assert doc["locked_at"] is not None
    assert doc["locked_by"] == str(ws.owner_id)
