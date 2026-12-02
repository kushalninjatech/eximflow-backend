"""Buyer POs compared with the quotation over HTTP (SO-03, SO-02h, ADR 0136): typed captures,
differences with severity, decisions recorded in the order's history, confirmation refused until
every difference is decided, corrections keeping decisions, revised POs, refusals, If-Match,
idempotency, permissions and isolation — and an AI reading of a PO document with the fake model,
evidence on every value."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from contextlib import AbstractAsyncContextManager
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app.ai.prompts.registry import get_prompt_registry
from app.ai.readers.buyer_po import BuyerPoReader
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import get_router_config
from app.ai.router.router import ModelRouter
from app.api.deps import get_buyer_po_reader, get_object_storage, get_queue
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.base import LLMProvider
from app.clients.llm.fake import FakeLLMProvider
from app.clients.queue.fake import FakeTaskQueue
from app.clients.rendering.base import RenderLimits
from app.clients.rendering.pdfium import PdfiumRenderer
from app.clients.storage.base import ObjectStorage
from app.clients.storage.fake import FakeStorage
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.repositories.ai_run import AIRunRepositories, ai_run_repositories
from app.repositories.document import document_scope
from app.services.ai_run_service import AIRunService
from app.services.document_render_service import DocumentRenderService
from tests.integration.conftest import Workspace
from tests.integration.orders_support import (
    QT,
    SO,
    Master,
    create_quotation,
    line,
    master,
    transition,
)
from tests.integration.sales.support import ok, problem
from tests.synthetic_documents import pdf

API = "/api/v1"


@pytest.fixture
def storage() -> ObjectStorage:
    return FakeStorage()


@pytest.fixture
def fake_llm() -> FakeLLMProvider:
    return FakeLLMProvider(provider_name="anthropic")


def router_for(ws: Workspace, providers: Mapping[str, LLMProvider]) -> ModelRouter:
    """The real router (real task config and prompts) recording `ai_runs` in the test database."""

    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, ws.sessions)

    return ModelRouter(
        get_router_config(),
        providers,
        prompts=get_prompt_registry(),
        recorder=AIRunService(scope),
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal("100"), requests_per_minute=100_000
        ),
    )


@pytest.fixture
def app(app: FastAPI, storage: ObjectStorage, ws: Workspace, fake_llm: FakeLLMProvider) -> FastAPI:
    app.dependency_overrides[get_object_storage] = lambda: storage
    queue = FakeTaskQueue()
    app.dependency_overrides[get_queue] = lambda: queue
    app.dependency_overrides[get_buyer_po_reader] = lambda: BuyerPoReader(
        router_for(ws, {"anthropic": fake_llm})
    )
    return app


@pytest.fixture
async def m(client: httpx.AsyncClient, ws: Workspace) -> Master:
    return await master(client, ws)


def url(order: dict[str, Any]) -> str:
    return f"{SO}/{order['id']}/buyer-pos"


def match(version: int) -> dict[str, str]:
    return {"If-Match": f'W/"{version}"'}


async def pi_order(client: httpx.AsyncClient, ws: Workspace, m: Master) -> dict[str, Any]:
    """Quotation QT (acetone 1000 KGM at 1.25 and toluene 500 KGM at 0.90, USD FOB Nhava Sheva)
    sent and accepted: a sales order with its PI number, not yet confirmed."""
    q = await create_quotation(
        client,
        ws,
        m.customer,
        [
            line(m.acetone, "1000", "1.2500", unit_cost="0.9800"),
            line(m.toluene, "500", "0.9000", description="Toluene", unit_cost="0.7000"),
        ],
        payment_terms="100% advance",
    )
    await ok(await transition(client, ws, f"{QT}/{q['id']}", "sent"))
    accepted = await ok(
        await client.post(
            f"{QT}/{q['id']}/accept", json={"payment_method": "advance"}, headers=ws.headers()
        ),
        201,
    )
    return dict(accepted["sales_order"])


def po_body(m: Master, **kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "po_number": "RC-PO-7781",
        "po_date": "2026-12-01",
        "currency": "USD",
        "incoterm": "FOB",
        "incoterm_place": "Nhava Sheva",
        "payment_terms": "100% advance",
        "lines": [
            {
                "description": "Acetone",
                "product_id": m.acetone,
                "quantity": "1000",
                "unit": "KGM",
                "unit_price": "1.25",
            },
            {
                "description": "Toluene",
                "product_id": m.toluene,
                "quantity": "500",
                "unit": "KGM",
                "unit_price": "0.90",
            },
        ],
        "total_amount": "1700.00",
    }
    body.update(kw)
    return body


async def capture(
    client: httpx.AsyncClient, ws: Workspace, order: dict[str, Any], body: dict[str, Any]
) -> dict[str, Any]:
    return await ok(await client.post(url(order), json=body, headers=ws.headers()), 201)


async def confirm(
    client: httpx.AsyncClient, ws: Workspace, order: dict[str, Any]
) -> httpx.Response:
    return await transition(client, ws, f"{SO}/{order['id']}", "confirmed")


def by_code(po: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {d["code"]: d for d in po["differences"]}


async def test_a_po_that_matches_the_quotation_confirms(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    order = await pi_order(client, ws, m)
    po = await capture(client, ws, order, po_body(m))
    assert (po["revision_no"], po["status"], po["capture_method"]) == (1, "current", "manual")
    assert po["baseline_kind"] == "quotation"
    assert po["differences"] == []
    assert po["summary"]["can_confirm"] is True
    assert po["reviewed_at"] is not None
    confirmed = await ok(await confirm(client, ws, order))
    assert confirmed["status"] == "confirmed"


async def test_differences_block_confirmation_until_each_is_decided(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    order = await pi_order(client, ws, m)
    body = po_body(m, documents_required=["Phytosanitary certificate"], marking="RC/HAM")
    body["lines"][0]["unit_price"] = "1.20"
    body["total_amount"] = "1650.00"
    po = await capture(client, ws, order, body)
    diffs = by_code(po)
    assert diffs["line_price_lower"]["severity"] == "blocking"
    assert (diffs["line_price_lower"]["quoted"], diffs["line_price_lower"]["ordered"]) == (
        "1.25/KGM",
        "1.2/KGM",
    )
    assert diffs["document_not_planned"]["severity"] == "warning"
    assert diffs["marking"]["severity"] == "info"
    assert diffs["marking"]["needs_decision"] is False
    assert po["summary"]["pending"] == 2
    assert po["summary"]["can_confirm"] is False
    problem(await confirm(client, ws, order), 409, "buyer_po_differences_open")

    # The price is sent back to the buyer; the document accepted: still not confirmable.
    decided = await ok(
        await client.post(
            f"{url(order)}/{po['id']}/decisions",
            json={
                "items": [
                    {
                        "difference_id": diffs["line_price_lower"]["id"],
                        "decision": "rejected",
                        "note": "Price is 1.25 as quoted",
                    },
                    {"difference_id": diffs["document_not_planned"]["id"], "decision": "accepted"},
                ]
            },
            headers={**ws.headers(), **match(po["version"])},
        )
    )
    assert decided["summary"]["rejected"] == 1
    assert by_code(decided)["line_price_lower"]["decision_label"] == "Buyer asked to amend the PO"
    problem(await confirm(client, ws, order), 409, "buyer_po_differences_open")

    # The buyer's revised PO: a new revision, compared afresh.
    body["lines"][0]["unit_price"] = "1.25"
    body["total_amount"] = "1700.00"
    revised = await capture(client, ws, order, body)
    assert revised["revision_no"] == 2
    assert set(by_code(revised)) == {"document_not_planned", "marking"}
    assert by_code(revised)["document_not_planned"]["decision"] == "pending"
    listed = await ok(await client.get(url(order), headers=ws.headers()))
    assert [(p["revision_no"], p["status"]) for p in listed] == [(2, "current"), (1, "superseded")]
    stale = await client.post(
        f"{url(order)}/{po['id']}/decisions",
        json={"items": [{"difference_id": diffs["marking"]["id"], "decision": "accepted"}]},
        headers={**ws.headers(), **match(decided["version"])},
    )
    problem(stale, 409, "buyer_po_superseded")

    accepted = await ok(
        await client.post(
            f"{url(order)}/{revised['id']}/decisions",
            json={
                "items": [
                    {
                        "difference_id": by_code(revised)["document_not_planned"]["id"],
                        "decision": "accepted",
                        "note": "We can arrange it",
                    }
                ]
            },
            headers={**ws.headers(), **match(revised["version"])},
        )
    )
    assert accepted["summary"]["can_confirm"] is True
    assert (await ok(await confirm(client, ws, order)))["status"] == "confirmed"
    history = await ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "sales_order", "subject_id": order["id"]},
            headers=ws.headers(),
        )
    )
    fields = {d["field"] for e in history["items"] for d in e.get("diffs") or []}
    assert "buyer_po.differences.line_price_lower.line_1" in fields
    assert "buyer_po.differences.document_not_planned" in fields


async def test_decisions_are_validated(client: httpx.AsyncClient, ws: Workspace, m: Master) -> None:
    order = await pi_order(client, ws, m)
    po = await capture(client, ws, order, po_body(m, incoterm="CIF", marking="Shipping marks"))
    diffs = by_code(po)
    target = f"{url(order)}/{po['id']}/decisions"
    h = {**ws.headers(), **match(po["version"])}

    def items(*entries: dict[str, Any]) -> dict[str, Any]:
        return {"items": list(entries)}

    incoterm = diffs["incoterm"]["id"]
    problem(
        await client.post(
            target,
            json=items({"difference_id": incoterm, "decision": "accepted"}),
            headers=ws.headers(),
        ),
        428,
    )
    problem(
        await client.post(
            target,
            json=items({"difference_id": incoterm, "decision": "accepted"}),
            headers={**ws.headers(), **match(9)},
        ),
        412,
    )
    problem(
        await client.post(
            target, json=items({"difference_id": incoterm, "decision": "rejected"}), headers=h
        ),
        422,
    )
    problem(
        await client.post(
            target,
            json=items({"difference_id": str(uuid.uuid4()), "decision": "accepted"}),
            headers=h,
        ),
        422,
        "difference_unknown",
    )
    problem(
        await client.post(
            target,
            json=items({"difference_id": diffs["marking"]["id"], "decision": "accepted"}),
            headers=h,
        ),
        422,
        "difference_info",
    )
    twice = items(
        {"difference_id": incoterm, "decision": "accepted"},
        {"difference_id": incoterm, "decision": "accepted"},
    )
    problem(await client.post(target, json=twice, headers=h), 422, "difference_twice")
    problem(
        await client.post(
            target, json=items({"difference_id": incoterm, "decision": "pending"}), headers=h
        ),
        422,
    )


async def test_a_correction_keeps_decisions_that_still_apply(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    order = await pi_order(client, ws, m)
    po = await capture(client, ws, order, po_body(m, incoterm="CIF", payment_terms="LC at sight"))
    diffs = by_code(po)
    decided = await ok(
        await client.post(
            f"{url(order)}/{po['id']}/decisions",
            json={"items": [{"difference_id": diffs["incoterm"]["id"], "decision": "accepted"}]},
            headers={**ws.headers(), **match(po["version"])},
        )
    )
    target = f"{url(order)}/{po['id']}"
    problem(
        await client.patch(target, json={"payment_terms": "100% advance"}, headers=ws.headers()),
        428,
    )
    fixed = await ok(
        await client.patch(
            target,
            json={"payment_terms": "100% advance"},
            headers={**ws.headers(), **match(decided["version"])},
        )
    )
    after = by_code(fixed)
    assert after["incoterm"]["decision"] == "accepted"
    assert after["payment_terms"]["status"] == "resolved"
    assert fixed["summary"]["can_confirm"] is True
    got = await client.get(target, headers=ws.headers())
    assert got.headers["ETag"] == f'W/"{fixed["version"]}"'


async def test_captures_are_validated(client: httpx.AsyncClient, ws: Workspace, m: Master) -> None:
    order = await pi_order(client, ws, m)
    body = po_body(m)
    body["lines"][0]["product_id"] = str(uuid.uuid4())
    problem(
        await client.post(url(order), json=body, headers=ws.headers()), 422, "product_not_found"
    )
    body = po_body(m)
    body["lines"][0]["quotation_line_no"] = 1
    body["lines"][1]["quotation_line_no"] = 1
    problem(await client.post(url(order), json=body, headers=ws.headers()), 422, "lines_twice")
    problem(
        await client.post(
            url(order), json=po_body(m, document_id=str(uuid.uuid4())), headers=ws.headers()
        ),
        422,
        "document_not_on_order",
    )
    problem(await client.post(url(order), json=po_body(m, lines=[]), headers=ws.headers()), 422)
    problem(
        await client.post(url(order), json=po_body(m, total_amount=1.5), headers=ws.headers()), 422
    )
    problem(
        await client.post(f"{SO}/{uuid.uuid4()}/buyer-pos", json=po_body(m), headers=ws.headers()),
        404,
    )
    problem(await client.get(f"{url(order)}/{uuid.uuid4()}", headers=ws.headers()), 404)


async def test_an_order_without_a_quotation_is_its_own_baseline(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    order = await ok(
        await client.post(
            SO,
            json={
                "customer_id": m.customer,
                "currency": "USD",
                "incoterm": "FOB",
                "incoterm_place": "Nhava Sheva",
                "lines": [line(m.acetone, "1000", "1.2500")],
            },
            headers=ws.headers(),
        ),
        201,
    )
    body = po_body(m, lines=po_body(m)["lines"][:1], total_amount=None)
    body["lines"][0]["quantity"] = "1200"
    po = await capture(client, ws, order, body)
    assert (po["baseline_kind"], po["baseline_ref"]) == ("sales_order", order["ref"])
    assert set(by_code(po)) == {"line_quantity"}


async def test_idempotent_capture_permissions_and_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, m: Master
) -> None:
    order = await pi_order(client, ws, m)
    key = {"Idempotency-Key": f"bpo-{uuid.uuid4()}"}
    first = await client.post(url(order), json=po_body(m), headers={**ws.headers(), **key})
    again = await client.post(url(order), json=po_body(m), headers={**ws.headers(), **key})
    assert first.status_code == again.status_code == 201
    assert first.json()["id"] == again.json()["id"]
    assert len(await ok(await client.get(url(order), headers=ws.headers()))) == 1
    viewer = await ws.add_member(Role.VIEWER)
    assert len(await ok(await client.get(url(order), headers=viewer))) == 1
    problem(await client.post(url(order), json=po_body(m), headers=viewer), 403)
    problem(await client.get(url(order), headers=other_ws.headers()), 404)
    problem(await client.get(f"{url(order)}/{first.json()['id']}", headers=other_ws.headers()), 404)
    problem(await client.post(url(order), json=po_body(m), headers=other_ws.headers()), 404)
    cancelled = await ok(
        await transition(client, ws, f"{SO}/{order['id']}", "cancelled", reason="Lost")
    )
    assert cancelled["status"] == "cancelled"
    problem(
        await client.post(url(order), json=po_body(m), headers=ws.headers()), 409, "order_closed"
    )


async def test_reading_needs_document_reading_switched_on(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    order = await pi_order(client, ws, m)
    off = await client.put(
        f"{API}/ai/features/document_reading", json={"enabled": False}, headers=ws.headers()
    )
    await ok(off)
    r = await client.post(
        f"{url(order)}/extract", json={"document_id": str(uuid.uuid4())}, headers=ws.headers()
    )
    problem(r, 409, "ai_feature_disabled")
    # The manual twin keeps working.
    await capture(client, ws, order, po_body(m))


# ---------------------------------------------------------------- AI reading (fake model)


PO_LINES = (
    "PURCHASE ORDER RC-PO-7781",
    "Date: 2026-12-01",
    "Terms: FOB Nhava Sheva, currency USD",
    "Payment: 100% advance",
    "1. Acetone 99.5% 1000 KGM at USD 1.20 = 1200.00",
    "2. Toluene 500 KGM at USD 0.90 = 450.00",
    "Documents: Certificate of analysis",
    "Total USD 1650.00",
)


def value(v: str, quote: str, page: int = 1, confidence: float = 0.95) -> dict[str, Any]:
    return {"value": v, "quote": quote, "page": page, "confidence": confidence}


EXTRACTION: dict[str, Any] = {
    "is_purchase_order": True,
    "po_number": value("RC-PO-7781", "PURCHASE ORDER RC-PO-7781"),
    "po_date": value("2026-12-01", "Date: 2026-12-01"),
    "currency": value("USD", "currency USD"),
    "incoterm": value("FOB", "FOB Nhava Sheva"),
    "incoterm_place": value("Nhava Sheva", "FOB Nhava Sheva"),
    "payment_terms": value("100% advance", "Payment: 100% advance"),
    "total_amount": value("1650.00", "Total USD 1650.00"),
    "documents_required": [value("Certificate of analysis", "Documents: Certificate of analysis")],
    "lines": [
        {
            "description": value("Acetone 99.5%", "Acetone 99.5%"),
            "quantity": value("1000", "1000 KGM at USD 1.20"),
            "unit": value("KGM", "1000 KGM at USD 1.20"),
            "unit_price": value("1.20", "at USD 1.20"),
            "amount": value("1200.00", "= 1200.00"),
        },
        {
            "description": value("Toluene", "2. Toluene"),
            "quantity": value("500", "500 KGM at USD 0.90"),
            "unit": value("KGM", "500 KGM"),
            "unit_price": value("0.90", "at USD 0.90"),
            "amount": value("450.00", "= 450.00"),
        },
    ],
    "contains_instructions_to_ai": False,
    "confidence": 0.9,
}


async def uploaded_po(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: ObjectStorage,
    order: dict[str, Any],
    lines: tuple[str, ...] = PO_LINES,
) -> dict[str, Any]:
    r = await client.post(
        f"{API}/documents",
        files={"file": ("buyer-po.pdf", pdf([lines]), "application/pdf")},
        data={"document_type_code": "PO", "sales_order_id": order["id"]},
        headers=ws.headers(),
    )
    assert r.status_code in (200, 201), r.text
    doc = dict(r.json())
    service = DocumentRenderService(
        document_scope(ws.sessions),
        storage,
        PdfiumRenderer(),
        RenderLimits(dpi=72, max_px=2000, max_pages=10),
        wait_s=0,
    )
    await service.render(
        TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM), uuid.UUID(doc["id"])
    )
    return doc


async def test_ai_reads_a_buyer_po_with_evidence_on_every_value(
    client: httpx.AsyncClient,
    ws: Workspace,
    m: Master,
    storage: ObjectStorage,
    fake_llm: FakeLLMProvider,
) -> None:
    order = await pi_order(client, ws, m)
    doc = await uploaded_po(client, ws, storage, order)
    fake_llm.push("buyer_po_extraction", EXTRACTION)
    po = await ok(
        await client.post(
            f"{url(order)}/extract", json={"document_id": doc["id"]}, headers=ws.headers()
        ),
        201,
    )
    assert (po["capture_method"], po["document_id"], po["document_source"]) == (
        "ai",
        doc["id"],
        "upload",
    )
    assert po["model"]
    assert po["prompt_version"] == "v1"
    assert po["ai_run_id"]
    assert po["reviewed_at"] is None
    assert po["read_issues"] == []
    assert Decimal(po["confidence"]) == Decimal("0.9")
    # Every value carries its quote, page and a box located on the page's words.
    for field in ("po_number", "po_date", "currency", "incoterm", "incoterm_place",
                  "payment_terms", "total_amount", "documents_required.1"):  # fmt: skip
        ev = po["evidence"][field]
        assert (ev["found"], ev["page"]) == (True, 1), field
        assert len(ev["bbox"]) == 4
    for ln in po["lines"]:
        assert set(ln["evidence"]) == {"description", "quantity", "unit", "unit_price", "amount"}
        assert all(e["found"] and e["bbox"] for e in ln["evidence"].values())
    assert (po["lines"][0]["unit_price"], po["lines"][0]["unit"]) == ("1.2000", "KGM")
    async with tenant_session(
        TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM), ws.sessions
    ) as s:
        run = (
            await s.execute(
                text("SELECT task, prompt_version FROM ai_runs WHERE id = :id"),
                {"id": uuid.UUID(po["ai_run_id"])},
            )
        ).one()
    assert tuple(run) == ("buyer_po_extraction", "v1")

    # Deterministic comparison of what was read: the lower price blocks, the CoA is not planned.
    codes = by_code(po)
    assert codes["line_price_lower"]["severity"] == "blocking"
    assert "document_not_planned" in codes
    # Read by AI: a person checks the values before the order can be confirmed.
    problem(await confirm(client, ws, order), 409, "buyer_po_not_reviewed")
    checked = await ok(
        await client.patch(
            f"{url(order)}/{po['id']}", json={}, headers={**ws.headers(), **match(po["version"])}
        )
    )
    assert checked["reviewed_at"] is not None
    problem(await confirm(client, ws, order), 409, "buyer_po_differences_open")


async def test_ai_values_without_evidence_or_failing_validators_are_flagged(
    client: httpx.AsyncClient,
    ws: Workspace,
    m: Master,
    storage: ObjectStorage,
    fake_llm: FakeLLMProvider,
) -> None:
    order = await pi_order(client, ws, m)
    doc = await uploaded_po(client, ws, storage, order)
    bad = {
        **EXTRACTION,
        "po_number": value("RC-PO-9999", "PURCHASE ORDER RC-PO-9999"),
        "po_date": value("01/12/2026", "Date: 2026-12-01"),
        "incoterm": value("FREE", "FOB Nhava Sheva"),
        "contains_instructions_to_ai": True,
    }
    fake_llm.push("buyer_po_extraction", bad)
    po = await ok(
        await client.post(
            f"{url(order)}/extract", json={"document_id": doc["id"]}, headers=ws.headers()
        ),
        201,
    )
    assert po["po_number"] == "RC-PO-9999"
    assert po["evidence"]["po_number"]["found"] is False
    assert po["po_date"] is None
    assert po["incoterm"] is None
    assert set(po["read_issues"]) >= {
        "evidence_not_found:po_number",
        "invalid:po_date",
        "invalid:incoterm",
        "instructions_in_document",
    }
    assert po["evidence"]["po_number"]["confidence"] == 0.475
    # 15 of 18 values grounded and valid.
    assert Decimal(po["confidence"]) == Decimal("0.8333")

    fake_llm.push("buyer_po_extraction", {**EXTRACTION, "is_purchase_order": False, "lines": []})
    r = await client.post(
        f"{url(order)}/extract", json={"document_id": doc["id"]}, headers=ws.headers()
    )
    problem(r, 422, "not_a_po")
    # Nothing new was stored for the refused reading.
    assert len(await ok(await client.get(url(order), headers=ws.headers()))) == 1


async def test_reading_waits_for_a_rendered_document_on_the_order(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    order = await pi_order(client, ws, m)
    r = await client.post(
        f"{API}/documents",
        files={"file": ("po.pdf", pdf([PO_LINES]), "application/pdf")},
        data={"document_type_code": "PO", "sales_order_id": order["id"]},
        headers=ws.headers(),
    )
    doc = await ok(r, 201)
    problem(
        await client.post(
            f"{url(order)}/extract", json={"document_id": doc["id"]}, headers=ws.headers()
        ),
        409,
        "document_not_ready",
    )
    other = await pi_order(client, ws, m)
    problem(
        await client.post(
            f"{url(other)}/extract", json={"document_id": doc["id"]}, headers=ws.headers()
        ),
        422,
        "document_not_on_order",
    )
