"""Payment suggestions and freight quote reading in shadow mode (ADR 0212), end to end.

With the feature on, a person asks for these (`suggest-payment`, `parse-reply`). In shadow those
endpoints answer 409 and the same jobs run on the events that would have led a person there: a
message the Smart inbox classified as a bank advice, and a reply from a forwarder with a quote
still requested. Neither writes a payment, an allocation, a quote line or anything visible; each
is compared with what the person then recorded by hand.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy import text, update

from app.ai.prompts.registry import get_prompt_registry
from app.ai.readers.freight_quote import FreightQuoteReader
from app.ai.readers.payment_advice import PaymentAdviceReader
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import get_router_config
from app.ai.router.recording import InMemoryRecorder
from app.ai.router.router import ModelRouter
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.base import LLMRequest
from app.clients.llm.fake import FakeLLMProvider, ScriptItem
from app.clients.queue.fake import FakeTaskQueue
from app.core import clock, tenancy
from app.core.shadow import SHADOW_FREIGHT_QUOTE_TASK, SHADOW_PAYMENT_ADVICE_TASK, ShadowJob
from app.db.session import tenant_session
from app.models.message import MessageThread
from app.services.ai_feature_service import AIFeatureGate
from app.services.intake_service import IngestOutcome
from app.services.shadow.jobs import ShadowJobs
from app.workers.ingest import ingest_message_body
from tests.intake_fixtures import classification
from tests.integration.conftest import Workspace
from tests.integration.intake.support import Env, make_env
from tests.integration.payments.support import PAYMENTS, receivable
from tests.integration.shadow.support import (
    compare_and_rollup,
    effects,
    gate_for,
    matches,
    runs,
    set_mode,
    sys_ctx,
)
from tests.integration.shadow.test_shadow_intake import gated
from tests.integration.tracking.api_support import party

ADVICE = (
    "Dear Sir, we advise that USD 12,450.00 has been credited to your account on 28 Nov 2026 "
    "by order of Rhein Chemie, our ref UTR26113044, against invoice {ref}. Charges USD 25.00."
)
REPLY = (
    "Hello, our rate INNSA-DEHAM: 40HC ocean freight USD 1650 per container, BAF USD 240 per "
    "container, documentation fee USD 50 per BL. Free time 10 days at destination, transit 23 "
    "days."
)
CHARGES: list[dict[str, Any]] = [
    {
        "code": "OCEAN",
        "side": "freight",
        "basis": "per_container",
        "amount": "1650",
        "currency": "USD",
        "evidence": "40HC ocean freight USD 1650 per container",
    },
    {
        "code": "BAF",
        "side": "freight",
        "basis": "per_container",
        "amount": "240",
        "currency": "USD",
        "evidence": "BAF USD 240 per container",
    },
    {
        "code": "DOC",
        "side": "origin",
        "basis": "per_bl",
        "amount": "50",
        "currency": "USD",
        "evidence": "documentation fee USD 50 per BL",
    },
]


def advice_extraction(ref: str) -> dict[str, Any]:
    return {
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
        ],
        "contains_instructions_to_ai": False,
        "confidence": 0.93,
    }


QUOTE_EXTRACTION: dict[str, Any] = {
    "is_quote": True,
    "equipment": "40HC",
    "container_count": None,
    "valid_until": None,
    "transit_days": 23,
    "free_days_origin": None,
    "free_days_destination": 10,
    "per_diem_amount": None,
    "per_diem_currency": None,
    "carrier_name": None,
    "charges": CHARGES,
    "evidence": ["Free time 10 days at destination"],
    "contains_instructions_to_ai": False,
    "confidence": 0.95,
}


def providers(answers: dict[str, dict[str, Any]]) -> dict[str, FakeLLMProvider]:
    def answer(request: LLMRequest) -> ScriptItem:
        return answers[request.task]

    return {
        name: FakeLLMProvider(provider_name=name, default=answer)
        for name in ("anthropic", "openai", "google")
    }


def jobs_for(ws: Workspace, env: Env, fakes: dict[str, FakeLLMProvider]) -> ShadowJobs:
    """The real task config (features: collections, freight_quotes) behind the workspace's real
    switches: calls succeed only inside the job's shadow scope."""
    router = ModelRouter(
        get_router_config(),
        dict(fakes),
        prompts=get_prompt_registry(),
        recorder=InMemoryRecorder(),
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal("10"), requests_per_minute=1000
        ),
        features=gate_for(ws),
    )
    return ShadowJobs(
        ws.sessions,
        storage=env.storage,
        payment_reader=PaymentAdviceReader(router),
        freight_reader=FreightQuoteReader(router),
        features=AIFeatureGate.on(ws.sessions),
    )


def calls(fakes: dict[str, FakeLLMProvider]) -> int:
    return sum(len(f.calls) for f in fakes.values())


async def set_thread_party(env: Env, message_id: uuid.UUID, party_id: str) -> None:
    async with tenant_session(sys_ctx(env.ws), env.ws.sessions) as s:
        thread_id = (
            await s.execute(
                text("SELECT thread_id FROM messages WHERE id = :id"), {"id": message_id}
            )
        ).scalar_one()
        await s.execute(
            update(MessageThread)
            .where(MessageThread.id == thread_id)
            .values(party_id=uuid.UUID(party_id))
        )


# ================================================================ payment matching


async def test_a_bank_advice_in_shadow_suggests_nothing_and_is_compared_with_the_payment(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    env = await make_env(ws)
    rec = await receivable(client, ws)
    ref = rec.invoice["ref"]
    await set_mode(client, ws, "collections", "shadow")

    # Smart inbox is on: it classifies the advice as usual, and starts the shadow suggestion.
    stored = await env.ingest(ADVICE.format(ref=ref), sender="advice@synthbank.example")
    assert stored.message_id is not None
    await set_thread_party(env, stored.message_id, rec.customer_id)
    graph = gated(env)
    env.harness.a.push(
        "intake_classify",
        classification(
            intent="payment_advice",
            evidence=["USD 12,450.00 has been credited"],
            summary="Bank advice of a payment received",
        ),
    )
    await graph.run(env.ctx, stored.message_id)
    [task] = [t for t in env.queue.enqueued if t.task == SHADOW_PAYMENT_ADVICE_TASK]
    assert task.payload == {"message_id": str(stored.message_id)}

    # The person can't ask for it while it measures in the background.
    refused = await client.post(
        f"/api/v1/inbox/messages/{stored.message_id}/suggest-payment", headers=ws.headers()
    )
    assert refused.status_code == 409
    assert refused.json()["details"]["reason"] == "shadow_for_workspace"

    fakes = providers({"payment_advice_extraction": advice_extraction(ref)})
    jobs = jobs_for(ws, env, fakes)
    before = await effects(ws)
    ref_run = await jobs.payment_advice(env.ctx, stored.message_id)
    assert ref_run is not None
    assert calls(fakes) == 1
    assert await effects(ws) == before  # no payment, no allocation, no approval
    assert await jobs.payment_advice(env.ctx, stored.message_id) is None  # once per message
    assert calls(fakes) == 1
    [run] = await runs(ws, ShadowJob.PAYMENT_MATCHING)
    assert run.output["amount"] == "12450.00"
    assert run.output["payer_party_id"] == rec.customer_id
    assert [i["invoice_id"] for i in run.output["invoices"]] == [rec.invoice["id"]]

    # The person records the payment and allocates it to the invoice.
    created = await client.post(
        PAYMENTS,
        json={
            "amount": "12450.00",
            "currency": "USD",
            "value_date": "2026-11-28",
            "payer_party_id": rec.customer_id,
            "bank_reference": "UTR26113044",
            "source": "manual",
        },
        headers=ws.headers(),
    )
    assert created.status_code == 201, created.text
    payment = created.json()
    if payment["allocated_amount"] == "0.0000":
        allocated = await client.post(
            f"{PAYMENTS}/{payment['id']}/allocate",
            json={"lines": [{"invoice_id": rec.invoice["id"], "amount": "12450.00"}]},
            headers=ws.headers(),
        )
        assert allocated.status_code == 200, allocated.text
    await compare_and_rollup(ws, clock.now() + timedelta(minutes=5))
    [m] = await matches(ws, ShadowJob.PAYMENT_MATCHING)
    assert m.verdict == "match"
    assert m.field_scores == {
        "amount": 1.0,
        "currency": 1.0,
        "value_date": 1.0,
        "payer": 1.0,
        "invoices": 1.0,
    }


async def test_collections_off_suggests_nothing_in_the_background(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    env = await make_env(ws)
    await set_mode(client, ws, "collections", "off")
    stored = await env.ingest("We paid you.", sender="advice@synthbank.example")
    assert stored.message_id is not None
    fakes = providers({"payment_advice_extraction": advice_extraction("X")})
    assert await jobs_for(ws, env, fakes).payment_advice(env.ctx, stored.message_id) is None
    assert calls(fakes) == 0
    assert await runs(ws) == []


# ================================================================ freight quote reading


async def requested_quote(client: httpx.AsyncClient, ws: Workspace) -> tuple[str, dict[str, Any]]:
    forwarder = await party(client, ws, "Forwarder Shadow GmbH", "freight_forwarder")
    r = await client.post(
        "/api/v1/freight-quotes/requests",
        json={
            "lane": {"origin": "INNSA", "destination": "DEHAM"},
            "equipment": "40HC",
            "provider_party_ids": [forwarder],
        },
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    return forwarder, r.json()["quotes"][0]


class Stored:
    """The ingest step's service, already past storing this message."""

    def __init__(self, message_id: uuid.UUID) -> None:
        self.message_id = message_id

    async def ingest_event(self, *args: object, **kw: object) -> IngestOutcome:
        return IngestOutcome(message_id=self.message_id, duplicate=False)


async def test_a_forwarders_reply_is_read_in_shadow_and_compared_with_the_entered_quote(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    env = await make_env(ws)
    forwarder, quote = await requested_quote(client, ws)
    await set_mode(client, ws, "freight_quotes", "shadow")
    stored = await env.ingest(REPLY, sender="desk@example.test")
    assert stored.message_id is not None
    await set_thread_party(env, stored.message_id, forwarder)
    fakes = providers({"freight_quote_extraction": QUOTE_EXTRACTION})
    jobs = jobs_for(ws, env, fakes)

    # The ingest worker starts the shadow reading for the quote this reply may answer.
    queue = FakeTaskQueue()
    with tenancy.use(sys_ctx(ws)):
        await ingest_message_body(
            Stored(stored.message_id),  # type: ignore[arg-type]
            event_key="k",
            connection_id=str(uuid.uuid4()),
            queue=queue,
            features=AIFeatureGate.on(ws.sessions),
            shadow_jobs=jobs,
        )
    [task] = [t for t in queue.enqueued if t.task == SHADOW_FREIGHT_QUOTE_TASK]
    assert task.payload == {"quote_id": quote["id"], "message_id": str(stored.message_id)}

    refused = await client.post(
        f"/api/v1/freight-quotes/{quote['id']}/parse-reply",
        json={"message_id": str(stored.message_id)},
        headers=ws.headers(),
    )
    assert refused.status_code == 409

    before = await effects(ws)
    ref_run = await jobs.freight_quote(env.ctx, uuid.UUID(quote["id"]), stored.message_id)
    assert ref_run is not None
    assert calls(fakes) == 1
    assert await effects(ws) == before
    shown = (await client.get(f"/api/v1/freight-quotes/{quote['id']}", headers=ws.headers())).json()
    assert (shown["status"], shown["source"], shown["lines"], shown["version"]) == (
        "requested",
        "email",
        [],
        quote["version"],
    )
    audit = await client.get(
        f"/api/v1/audit?subject_type=freight_quote&subject_id={quote['id']}",
        headers=ws.headers(),
    )
    assert len(audit.json()["items"]) == 1  # only the person's request
    [run] = await runs(ws, ShadowJob.FREIGHT_QUOTE_READING)
    assert [c["code"] for c in run.output["charges"]] == ["OCEAN", "BAF", "DOC"]
    assert run.model is not None

    # The person types the quote from the email.
    entered = await client.put(
        f"/api/v1/freight-quotes/{quote['id']}",
        json={
            "provider_party_id": forwarder,
            "origin": "INNSA",
            "destination": "DEHAM",
            "equipment": "40HC",
            "container_count": 1,
            "transit_days": 23,
            "charges": [
                {"code": "OCEAN", "side": "freight", "unit_amount": "1650", "currency": "USD"},
                {"code": "BAF", "side": "freight", "unit_amount": "240", "currency": "USD"},
                {
                    "code": "DOC",
                    "side": "origin",
                    "basis": "per_bl",
                    "unit_amount": "55",
                    "currency": "USD",
                },
            ],
        },
        headers={**ws.headers(), "If-Match": f'W/"{quote["version"]}"'},
    )
    assert entered.status_code == 200, entered.text
    await compare_and_rollup(ws, clock.now() + timedelta(minutes=5))
    [m] = await matches(ws, ShadowJob.FREIGHT_QUOTE_READING)
    assert m.verdict == "partial"  # DOC typed as 55, read as 50
    assert (m.fields_scored, m.fields_matched) == (4, 2)


async def test_freight_quotes_off_reads_nothing(client: httpx.AsyncClient, ws: Workspace) -> None:
    env = await make_env(ws)
    forwarder, quote = await requested_quote(client, ws)
    await set_mode(client, ws, "freight_quotes", "off")
    stored = await env.ingest(REPLY, sender="desk@example.test")
    assert stored.message_id is not None
    await set_thread_party(env, stored.message_id, forwarder)
    fakes = providers({"freight_quote_extraction": QUOTE_EXTRACTION})
    jobs = jobs_for(ws, env, fakes)
    assert await jobs.quotes_awaiting(env.ctx, stored.message_id) == []
    assert await jobs.freight_quote(env.ctx, uuid.UUID(quote["id"]), stored.message_id) is None
    assert calls(fakes) == 0
    assert await runs(ws) == []
