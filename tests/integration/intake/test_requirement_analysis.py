"""Orders "AI analysis" on real Postgres: RFQ message -> requirement -> analysis with evidence,
catalogue match, rule-pack documents, term deviations, clarifying question and quotation, both
proposed through Approvals; plus the API (ADR 0051)."""

from __future__ import annotations

import uuid
from decimal import Decimal

import httpx
from fastapi import FastAPI
from sqlalchemy import select

from app.api.deps import get_ai_router, get_product_index
from app.clients.llm.base import ProviderUnavailableError
from app.core.approval_constants import ApprovalStatus
from app.core.constants import Role
from app.core.intake_constants import MatchMethod, RequirementAnalysisStatus
from app.db.session import tenant_session
from app.models.orders import Quotation, Requirement, RequirementLine, SalesOrderLine
from tests.intake_fixtures import RFQ_TEXT, classification, extraction, field
from tests.integration.conftest import Workspace
from tests.integration.intake.support import ANNA, Env, make_env

RFQ_CLASS = classification(
    intent="rfq", evidence=["Please quote 20 MT Acetone 99.5% min"], summary="RFQ acetone"
)


async def price_history(env: Env, price: str = "1.2500") -> None:
    """A confirmed order line: the last price this buyer saw for acetone."""
    async with tenant_session(env.ctx, env.ws.sessions) as s:
        s.add(
            SalesOrderLine(
                tenant_id=env.ctx.tenant_id,
                sales_order_id=env.seeded.orders["so_rhein"],
                line_no=1,
                product_id=env.seeded.products["acetone"],
                description="Acetone 99.5%",
                quantity=Decimal(10000),
                unit="KGM",
                unit_price=Decimal(price),
                discount_pct=Decimal(0),
            )
        )


async def rfq(env: Env, **extract: object) -> uuid.UUID:
    env.harness.a.push("intake_classify", RFQ_CLASS)
    env.harness.a.push("requirement_extract", extraction(**extract))
    outcome = await env.run(RFQ_TEXT, sender=ANNA, subject="RFQ acetone", requirements=True)
    assert outcome.requirement_id is not None
    return outcome.requirement_id


async def test_rfq_message_is_analysed_end_to_end(ws: Workspace) -> None:
    env = await make_env(ws)
    await price_history(env)
    requirement_id = await rfq(
        env,
        packing=field("not_stated"),
        quantity=field(amount="20000", unit="kg", evidence="20 MT"),
    )
    read = await env.analyser().get(env.ctx, requirement_id)
    assert read.status is RequirementAnalysisStatus.COMPLETED
    # Field by field, with evidence; "not stated" explicit.
    assert read.fields["packing"].status == "not_stated"
    assert read.fields["incoterm"].evidence[0].quote == "CIF Hamburg"
    assert read.fields["incoterm"].evidence[0].found
    assert read.gaps == ["packing"]
    assert read.gap_labels == ["the packing you prefer"]
    # Catalogue: exact name match first.
    (match,) = read.product_matches
    assert match.method is MatchMethod.EXACT
    assert match.product_id == env.seeded.products["acetone"]
    # Rule packs, not the model, list the documents (starter packs: export to DE).
    assert read.required_documents
    assert all(d.reasons for d in read.required_documents)
    # 60 days asked vs the customer's usual 45.
    assert [d.message for d in read.term_deviations] == ["60 days requested vs usual 45 days"]
    assert read.credit is not None
    assert read.credit.over_limit is False
    # Blank requirement fields were filled from the analysis, with evidence per field.
    async with tenant_session(env.ctx, ws.sessions) as s:
        req = (await s.execute(select(Requirement))).scalar_one()
        line = (await s.execute(select(RequirementLine))).scalar_one()
        quotation = (await s.execute(select(Quotation))).scalar_one()
    assert req.incoterm == "CIF"
    assert req.destination_country == "DE"
    assert req.analysis["quantity"]["evidence"][0]["quote"] == "20 MT"
    assert line.product_id == env.seeded.products["acetone"]
    assert (line.quantity, line.unit) == (Decimal(20000), "KGM")
    assert read.quotation_id == quotation.id
    # Two drafts in Approvals; nothing sent.
    approvals = {a.id: a for a in await env.approvals()}
    clarify = approvals[read.clarifying_approval_id]  # type: ignore[index]
    assert clarify.status == ApprovalStatus.PENDING.value
    assert "- the packing you prefer" in clarify.payload["body"]
    assert clarify.recipient_party_id == env.seeded.parties["rhein"]
    quote = approvals[read.quotation_approval_id]  # type: ignore[index]
    assert "1.25 EUR per KGM" in quote.payload["body"]
    assert quote.subject_id == quotation.id


async def test_reanalysis_keeps_the_drafts(ws: Workspace) -> None:
    env = await make_env(ws)
    await price_history(env)
    requirement_id = await rfq(env, packing=field("not_stated"))
    first = await env.analyser().get(env.ctx, requirement_id)
    env.harness.a.push("requirement_extract", extraction(packing=field("not_stated")))
    second = await env.analyser().analyse(env.ctx, requirement_id)
    assert second.runs == 2
    assert second.quotation_id == first.quotation_id
    assert second.clarifying_approval_id == first.clarifying_approval_id
    assert len(await env.approvals()) == 2


async def test_unpriced_quotation_is_drafted_but_not_proposed(ws: Workspace) -> None:
    env = await make_env(ws)
    requirement_id = await rfq(env)
    read = await env.analyser().get(env.ctx, requirement_id)
    assert read.gaps == []
    assert read.quotation_id is not None
    assert read.quotation_approval_id is None
    assert any("add prices" in n for n in read.notes)
    assert await env.approvals() == []


async def test_rfq_from_an_unknown_sender_has_no_customer_and_no_drafts(ws: Workspace) -> None:
    env = await make_env(ws)
    env.harness.a.push("intake_classify", RFQ_CLASS)
    env.harness.a.push("requirement_extract", extraction(packing=field("not_stated")))
    outcome = await env.run(RFQ_TEXT, sender="buyer@newco-synthetic.example", requirements=True)
    assert outcome.requirement_id is not None
    read = await env.analyser().get(env.ctx, outcome.requirement_id)
    assert read.gaps == ["packing"]
    assert read.clarifying_approval_id is None
    assert read.quotation_id is None
    assert read.credit is None
    assert any("No customer" in n for n in read.notes)


async def test_malformed_extraction_needs_review(ws: Workspace) -> None:
    env = await make_env(ws)
    env.harness.a.push("intake_classify", RFQ_CLASS)
    for fake in (env.harness.a, env.harness.o, env.harness.g):
        fake.push("requirement_extract", '{"product": "x"}', '{"product": "x"}')
    outcome = await env.run(RFQ_TEXT, sender=ANNA, requirements=True)
    assert outcome.requirement_id is not None
    read = await env.analyser().get(env.ctx, outcome.requirement_id)
    assert read.status is RequirementAnalysisStatus.NEEDS_REVIEW
    assert read.fields == {}
    assert await env.approvals() == []


# ---------------------------------------------------------------- API


async def api_env(ws: Workspace, app: FastAPI) -> Env:
    env = await make_env(ws)
    app.dependency_overrides[get_ai_router] = lambda: env.harness.router
    app.dependency_overrides[get_product_index] = env.products
    return env


async def create_requirement(client: httpx.AsyncClient, ws: Workspace, customer: uuid.UUID) -> str:
    r = await client.post(
        "/api/v1/orders/requirements",
        json={
            "customer_id": str(customer),
            "notes": "Buyer called: 20 MT acetone CIF Hamburg, 60 days",
            "lines": [{"description": "Acetone 99.5%", "quantity": "20", "unit": "TNE"}],
        },
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


async def test_api_analyse_and_read(ws: Workspace, app: FastAPI, client: httpx.AsyncClient) -> None:
    env = await api_env(ws, app)
    rid = await create_requirement(client, ws, env.seeded.parties["rhein"])
    url = f"/api/v1/orders/requirements/{rid}"
    r = await client.get(f"{url}/analysis", headers=ws.headers())
    assert r.status_code == 404
    env.harness.a.push("requirement_extract", extraction(packing=field("not_stated")))
    r = await client.post(f"{url}/analyse", headers=ws.headers())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "completed"
    # Quotes the notes don't contain lose half their confidence and become questions.
    assert body["gaps"] == ["packing", "delivery_window", "payment_terms"]
    assert body["fields"]["quantity"]["confidence"] == "0.9000"
    assert body["fields"]["payment_terms"]["confidence"] == "0.4500"
    assert body["fields"]["payment_terms"]["issues"] == ["evidence_not_found"]
    r = await client.get(f"{url}/analysis", headers=ws.headers())
    assert r.status_code == 200
    assert r.json()["requirement_id"] == rid
    # A person's line stays: only the product is filled in.
    async with tenant_session(env.ctx, ws.sessions) as s:
        line = (await s.execute(select(RequirementLine))).scalar_one()
    assert line.quantity == Decimal(20)
    assert line.product_id == env.seeded.products["acetone"]


async def test_api_deferred_and_permissions(
    ws: Workspace, app: FastAPI, client: httpx.AsyncClient
) -> None:
    env = await api_env(ws, app)
    rid = await create_requirement(client, ws, env.seeded.parties["rhein"])
    url = f"/api/v1/orders/requirements/{rid}"
    for fake in (env.harness.a, env.harness.o, env.harness.g):
        fake.push("requirement_extract", ProviderUnavailableError(fake.name, "m", "down"))
    r = await client.post(f"{url}/analyse", headers=ws.headers())
    assert r.status_code == 200
    assert r.json()["status"] == "deferred"
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.post(f"{url}/analyse", headers=viewer)).status_code == 403
    assert (await client.get(f"{url}/analysis", headers=viewer)).status_code == 200
    missing = f"/api/v1/orders/requirements/{uuid.uuid4()}"
    assert (await client.post(f"{missing}/analyse", headers=ws.headers())).status_code == 404
    assert (await client.get(f"{missing}/analysis", headers=ws.headers())).status_code == 404
