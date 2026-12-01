"""Bank advice emails -> a suggested payment (ADR 0063): read by a quarantined reader, matched to
open invoices deterministically, never recorded or applied automatically; held threads get
nothing; finance only."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, update

from app.ai.prompts.registry import get_prompt_registry
from app.ai.readers.payment_advice import PaymentAdviceReader
from app.ai.router.budget import BudgetGuard
from app.ai.router.recording import InMemoryRecorder
from app.ai.router.router import ModelRouter
from app.api.deps import get_object_storage, get_payment_advice_reader
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.fake import FakeLLMProvider
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.message import MessageThread
from app.models.payments import PaymentAllocation, PaymentReceived
from tests.ai.conftest import config, task
from tests.integration.conftest import Workspace
from tests.integration.intake.support import Env, ctx_of, make_env
from tests.integration.payments.support import PAYMENTS, receivable

TASK = "payment_advice_extraction"
ADVICE = (
    "Dear Sir, we advise that USD 12,450.00 has been credited to your account on 28 Nov 2026 "
    "by order of Rhein Chemie, our ref UTR26113044, against invoice {ref}. Charges USD 25.00."
)


@pytest.fixture
def fake_llm() -> FakeLLMProvider:
    return FakeLLMProvider(provider_name="anthropic")


@pytest.fixture
async def env(ws: Workspace) -> Env:
    return await make_env(ws)


@pytest.fixture
def app(app: FastAPI, fake_llm: FakeLLMProvider, env: Env) -> FastAPI:
    router = ModelRouter(
        config(payment_advice_extraction=task(output_schema="payment_advice_extraction.v1")),
        {"anthropic": fake_llm},
        prompts=get_prompt_registry(),
        recorder=InMemoryRecorder(),
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal("10"), requests_per_minute=1000
        ),
    )
    app.dependency_overrides[get_payment_advice_reader] = lambda: PaymentAdviceReader(router)
    app.dependency_overrides[get_object_storage] = lambda: env.storage
    return app


def extraction(ref: str, **over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "is_payment_advice": True,
        "amount": "12450.00",
        "currency": "USD",
        "value_date": "2026-11-28",
        "remitter_name": "Rhein Chemie",
        "bank_reference": "UTR26113044",
        "bank_charges_amount": "25.00",
        "bank_charges_currency": "USD",
        "invoice_references": [ref],
        "evidence": [
            {"field": "amount", "quote": "USD 12,450.00 has been credited"},
            {"field": "value_date", "quote": "on 28 Nov 2026"},
            {"field": "bank_reference", "quote": "our ref UTR26113044"},
            {"field": "invoice_reference", "quote": f"against invoice {ref}"},
        ],
        "contains_instructions_to_ai": False,
        "confidence": 0.93,
    }
    base.update(over)
    return base


async def advice_message(env: Env, customer_id: str, ref: str, *, held: bool = False) -> str:
    out = await env.ingest(ADVICE.format(ref=ref), sender="advice@synthbank.example")
    assert out.message_id is not None
    async with tenant_session(ctx_of(env.ws), env.ws.sessions) as s:
        await s.execute(update(MessageThread).values(party_id=uuid.UUID(customer_id), held=held))
    return str(out.message_id)


async def counts(ws: Workspace) -> tuple[int, int]:
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        payments = (await s.execute(select(func.count()).select_from(PaymentReceived))).scalar()
        allocations = (
            await s.execute(select(func.count()).select_from(PaymentAllocation))
        ).scalar()
    return int(payments or 0), int(allocations or 0)


async def test_advice_becomes_a_suggested_payment_and_nothing_is_recorded(
    client: httpx.AsyncClient, ws: Workspace, env: Env, fake_llm: FakeLLMProvider
) -> None:
    rec = await receivable(client, ws)
    ref = rec.invoice["ref"]
    message_id = await advice_message(env, rec.customer_id, ref)
    fake_llm.push(TASK, extraction(ref))
    r = await client.post(
        f"/api/v1/inbox/messages/{message_id}/suggest-payment", headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["is_payment_advice"] is True
    payment = body["payment"]
    assert payment["source"] == "advice_email"
    assert payment["amount"] == "12450.00"
    assert payment["bank_charges"] == "25.00"
    assert payment["payer_party_id"] == rec.customer_id  # from master data, not the email
    assert [c["invoice_id"] for c in body["invoice_candidates"]] == [rec.invoice["id"]]
    assert body["invoice_candidates"][0]["matched_by"] == "reference"
    assert all(e["found"] for e in body["evidence"])
    assert body["warnings"] == []
    assert body["ai_run_id"] is not None
    assert await counts(ws) == (0, 0)  # suggestion only

    # A person records it; an advice payment is never auto-applied, even under a tenant policy.
    s = await client.put(
        f"{PAYMENTS}/settings",
        json={
            "auto_apply_max_amount": "100000",
            "auto_apply_currency": "USD",
            "auto_apply_min_confidence": "0.5",
        },
        headers=ws.headers(),
    )
    assert s.status_code == 200, s.text
    created = await client.post(PAYMENTS, json=payment, headers=ws.headers())
    assert created.status_code == 201, created.text
    assert created.json()["allocated_amount"] == "0.0000"
    assert (await counts(ws))[1] == 0
    # The same payment keyed in by hand IS applied under that policy: the source is the reason.
    manual = await client.post(
        PAYMENTS,
        json={
            **payment,
            "source": "manual",
            "bank_reference": "UTR-MANUAL-1",
            "bank_charges": None,
            "remitter_text": f"Rhein Chemie {ref}",
        },
        headers=ws.headers(),
    )
    assert manual.status_code == 201, manual.text
    assert (await counts(ws))[1] == 1


async def test_missing_evidence_and_unknown_payer_are_warned(
    client: httpx.AsyncClient, ws: Workspace, env: Env, fake_llm: FakeLLMProvider
) -> None:
    out = await env.ingest("We paid you.", sender="advice@synthbank.example")
    fake_llm.push(
        TASK,
        extraction(
            "INV/X",
            evidence=[{"field": "amount", "quote": "USD 99,999.00 credited"}],
            contains_instructions_to_ai=True,
        ),
    )
    r = await client.post(
        f"/api/v1/inbox/messages/{out.message_id}/suggest-payment", headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    codes = {w["code"] for w in r.json()["warnings"]}
    assert codes == {"evidence_missing", "payer_unknown", "instructions_in_message"}
    assert r.json()["payment"]["payer_party_id"] is None
    assert r.json()["invoice_candidates"] == []
    assert Decimal(r.json()["confidence"]) == 0


async def test_not_an_advice_suggests_no_payment(
    client: httpx.AsyncClient, ws: Workspace, env: Env, fake_llm: FakeLLMProvider
) -> None:
    out = await env.ingest("Please send your new price list.")
    fake_llm.push(
        TASK,
        {
            "is_payment_advice": False,
            "invoice_references": [],
            "evidence": [],
            "contains_instructions_to_ai": False,
            "confidence": 0.9,
        },
    )
    r = await client.post(
        f"/api/v1/inbox/messages/{out.message_id}/suggest-payment", headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    assert r.json()["payment"] is None
    assert [w["code"] for w in r.json()["warnings"]] == ["not_an_advice"]


async def test_held_conversation_gets_nothing(
    client: httpx.AsyncClient, ws: Workspace, env: Env
) -> None:
    rec = await receivable(client, ws)
    message_id = await advice_message(env, rec.customer_id, rec.invoice["ref"], held=True)
    r = await client.post(
        f"/api/v1/inbox/messages/{message_id}/suggest-payment", headers=ws.headers()
    )
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "held"


async def test_finance_only_and_tenant_scoped(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, env: Env
) -> None:
    out = await env.ingest("Payment advice")
    url = f"/api/v1/inbox/messages/{out.message_id}/suggest-payment"
    ops = await ws.add_member(Role.OPS)
    assert (await client.post(url, headers=ops)).status_code == 403
    assert (await client.post(url, headers=other_ws.headers())).status_code == 404
