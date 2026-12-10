"""`POST /reports/{key}/summary` (#107): highlight lines on a report result, on the fake model
with the real database. Code computes the facts from the rows the caller sees; the model only
words a selection; a line with a number outside its fact is dropped. Only `ai_runs` is written."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.prompts.registry import get_prompt_registry
from app.ai.router.budget import BudgetGuard
from app.ai.router.health import ProviderHealth
from app.ai.router.router import ModelRouter
from app.api.deps import get_model_router
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.fake import FakeLLMProvider
from app.clients.llmtrace.fake import RecordingTracer
from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.ai_run import AIRun
from app.models.company import CompanyRegistration
from app.models.report_question_run import ReportQuestionRun
from app.repositories.ai_run import ai_run_repositories
from app.services.ai_run_service import AIRunService
from tests.ai.conftest import config, task
from tests.integration.conftest import Workspace
from tests.integration.platform_access.support import create_role, member_with_role
from tests.integration.reports.support import (
    invoice,
    ok,
    order,
    party,
    product,
    so_line,
)
from tests.integration.reports.support import report as run_report

pytestmark = pytest.mark.asyncio


@dataclass(frozen=True)
class InEntity(Workspace):
    """The workspace's owner working in one legal entity (`X-Entity-Id`)."""

    entity_id: str = ""

    def headers(self, subject: str | None = None) -> dict[str, str]:
        return {**super().headers(subject), "X-Entity-Id": self.entity_id}


AGEING = "receivables-ageing"
SUMMARY = f"/api/v1/reports/{AGEING}/summary"
FEATURE = "/api/v1/ai/features/report_questions"
LATE = "enum:bucket:90_plus:USD"


@pytest.fixture
def fake_llm() -> FakeLLMProvider:
    return FakeLLMProvider(provider_name="anthropic")


@pytest.fixture
def app(
    app: FastAPI, fake_llm: FakeLLMProvider, api_sessions: async_sessionmaker[AsyncSession]
) -> FastAPI:
    def scope(ctx: TenantContext) -> Any:
        return ai_run_repositories(ctx, api_sessions)

    router = ModelRouter(
        config(report_summary=task(output_schema="report_summary.v1", feature="report_questions")),
        {"anthropic": fake_llm},
        prompts=get_prompt_registry(),
        recorder=AIRunService(scope),
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal("10"), requests_per_minute=1000
        ),
        tracer=RecordingTracer(),
        health=ProviderHealth(failure_threshold=3, open_s=30),
    )
    app.dependency_overrides[get_model_router] = lambda: router
    return app


def ctx_of(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def run_count(ws: Workspace) -> int:
    async with tenant_session(ctx_of(ws), ws.sessions) as session:
        found = await session.scalar(
            select(func.count()).select_from(AIRun).where(AIRun.task == "report_summary")
        )
        return int(found or 0)


async def question_rows(ws: Workspace) -> int:
    async with tenant_session(ctx_of(ws), ws.sessions) as session:
        found = await session.scalar(select(func.count()).select_from(ReportQuestionRun))
        return int(found or 0)


def day(days_ago: int) -> str:
    return (clock.now() - timedelta(days=days_ago)).date().isoformat()


async def book(client: httpx.AsyncClient, ws: Workspace) -> None:
    """Three USD invoices on 30-day terms: about 120 days late, 50 days late, not due yet."""
    alpha = await party(client, ws, "Alpha Chemie Synthetic GmbH", ["customer"])
    busan = await party(client, ws, "Busan Synthetic Co", ["customer"], country="KR")
    acetone = await product(client, ws)
    for customer, qty, price, issued in (
        (alpha, "1000", "12.4500", 150),
        (busan, "500", "3.0000", 80),
        (alpha, "100", "10.0000", 10),
    ):
        so = await order(client, ws, customer, [so_line(acetone, qty, price)])
        await invoice(client, ws, so["id"], issue_date=day(issued), payment_terms_days=30)


def words(*lines: tuple[str, str]) -> dict[str, Any]:
    return {"highlights": [{"fact_id": i, "text": t} for i, t in lines]}


async def summary(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    query: dict[str, Any] | None = None,
    *,
    key: str = AGEING,
    status: int = 200,
) -> dict[str, Any]:
    body: dict[str, Any] = {"query": query or {}}
    r = await client.post(f"/api/v1/reports/{key}/summary", json=body, headers=headers)
    assert r.status_code == status, r.text
    out: dict[str, Any] = r.json()
    return out


def facts_sent(fake_llm: FakeLLMProvider) -> str:
    text: str = fake_llm.calls[-1].request.messages[0].parts[1].text  # type: ignore[union-attr]
    return text


async def test_ac1_highlights_point_at_rows_and_figures(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    await book(client, ws)
    h = ws.headers()
    data = await run_report(client, h, AGEING)
    late_rows = [r["id"] for r in data["rows"] if r["values"]["bucket"] == "90_plus"]
    assert len(late_rows) == 1
    total = [a["amount"] for a in data["totals"]["values"]["outstanding"] if a["currency"] == "USD"]
    late_amount = next(r["values"]["outstanding"] for r in data["rows"] if r["id"] == late_rows[0])
    fake_llm.push(
        "report_summary",
        words(
            (LATE, "One invoice is over 90 days late: USD 12,450.00, 83% of what is owed"),
            ("total:USD", "Total outstanding: USD 14,950.00"),
        ),
    )
    body = await summary(client, h)
    assert body["key"] == AGEING
    assert [x["tone"] for x in body["highlights"]] == ["block", "neutral"]
    first, second = body["highlights"]
    assert first["row_ids"] == late_rows
    assert first["figure"] == {"column": "outstanding", "value": "12450.00"}
    assert Decimal(first["figure"]["value"]) == Decimal(late_amount)
    assert Decimal(second["figure"]["value"]) == Decimal(total[0])
    assert set(second["row_ids"]) == {r["id"] for r in data["rows"]}
    assert body["confidence"] == 1.0
    assert body["generated_at"]
    # Only the AI run is stored; the model saw the facts as an untrusted data block.
    assert await run_count(ws) == 1
    assert await question_rows(ws) == 0
    assert facts_sent(fake_llm).startswith("<<<UNTRUSTED_DATA")
    assert LATE in facts_sent(fake_llm)
    # The same query with a filter and a group-by works like the report's own parameters.
    fake_llm.push("report_summary", words(("total:USD", "Total outstanding: USD 12,450.00")))
    narrowed = await summary(
        client, h, {"filters": {"bucket": ["90_plus"]}, "group_by": "customer"}
    )
    assert [x["figure"]["value"] for x in narrowed["highlights"]] == ["12450.00"]


async def test_ac2_numbers_are_checked(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    await book(client, ws)
    h = ws.headers()
    fake_llm.push(
        "report_summary",
        words(
            (LATE, "One invoice is over 90 days late: USD 13,000.00"),
            ("total:USD", "Total outstanding: USD 14,950.00 in 4 invoices"),
        ),
    )
    body = await summary(client, h)
    assert body["highlights"] == []
    assert body["confidence"] == 0.0
    # A line that keeps to its fact's numbers stands next to one that does not.
    fake_llm.push(
        "report_summary",
        words(
            (LATE, "One invoice is over 90 days late: USD 12,450.00"),
            ("total:USD", "Total outstanding: USD 14,950.00 in 4 invoices"),
        ),
    )
    mixed = await summary(client, h)
    assert [x["text"] for x in mixed["highlights"]] == [
        "One invoice is over 90 days late: USD 12,450.00"
    ]
    assert mixed["confidence"] == 0.5
    assert mixed["dropped"] == 1
    assert body["dropped"] == 2


async def test_ac2_model_failure_is_a_200_without_highlights(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    await book(client, ws)
    bad = words(("not-a-fact", "Anything"))
    fake_llm.push("report_summary", bad, bad, bad)
    body = await summary(client, ws.headers())
    assert (body["highlights"], body["confidence"]) == ([], 0.0)


async def test_ac3_hidden_columns_never_reach_facts_or_text(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    await book(client, ws)
    owner = ws.headers()
    fake_llm.push("report_summary", words((LATE, "Over 90 days late: USD 12,450.00")))
    await summary(client, owner)
    assert "Total outstanding: USD 14,950.00 across 3 rows" in facts_sent(fake_llm)
    # A viewer sees invoices but no amounts: counts only, no currency, no figure.
    viewer = await ws.add_member(Role.VIEWER)
    fake_llm.push("report_summary", words(("count", "3 rows in this report")))
    body = await summary(client, viewer)
    sent = facts_sent(fake_llm)
    assert "USD" not in sent
    assert "outstanding" not in sent.lower()
    assert [x["figure"] for x in body["highlights"]] == [None]
    assert len(body["highlights"][0]["row_ids"]) == 3
    # The model cannot name a fact it was not offered, so the amount facts do not exist for them.
    fake_llm.push("report_summary", words(("total:USD", "Total outstanding: USD 14,950.00")))
    again = await summary(client, viewer)
    assert again["highlights"] == []


async def test_ac4_ai_off_is_409_and_the_report_still_runs(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    await book(client, ws)
    h = ws.headers()
    off = await client.put(FEATURE, json={"enabled": False}, headers=h)
    assert off.status_code == 200, off.text
    body = await summary(client, h, status=409)
    assert body["details"]["code"] == "ai_feature_disabled"
    assert fake_llm.calls == []
    assert await run_count(ws) == 0
    data = await run_report(client, h, AGEING)
    assert len(data["rows"]) == 3


async def test_ac5_permission_isolation_and_errors(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    await book(client, ws)
    role = await create_role(
        client,
        ws,
        {
            "name": "No trade access",
            "permissions": ["tenant:read", "master:read"],
            "hidden_fields": [],
        },
    )
    nobody = await member_with_role(client, ws, role)
    await summary(client, nobody, status=403)
    assert fake_llm.calls == []
    # Another workspace has no rows: no facts, no model call, nothing of ours.
    empty = await summary(client, other_ws.headers())
    assert (empty["highlights"], empty["confidence"]) == ([], 0.0)
    assert fake_llm.calls == []
    assert await run_count(other_ws) == 0
    # Our facts never carry another tenant's rows.
    await book(client, other_ws)
    fake_llm.push("report_summary", words(("total:USD", "Total outstanding: USD 14,950.00")))
    mine = await summary(client, ws.headers())
    theirs_rows = {r["id"] for r in (await run_report(client, other_ws.headers(), AGEING))["rows"]}
    assert not theirs_rows & {i for x in mine["highlights"] for i in x["row_ids"]}
    assert len(mine["highlights"][0]["row_ids"]) == 3
    assert await run_count(ws) == 1
    # Unknown report 404; a query the report does not accept 422.
    await summary(client, ws.headers(), key="no-such-report", status=404)
    await summary(client, ws.headers(), {"filters": {"nope": "x"}}, status=422)
    await summary(client, ws.headers(), {"group_by": "nope"}, status=422)
    r = await client.post(SUMMARY, json={"query": {}, "extra": 1}, headers=ws.headers())
    assert r.status_code == 422


async def test_entity_scope_member_gets_only_their_entity_in_the_facts(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    api = "/api/v1"
    entities = (await ok(await client.get(f"{api}/entities", headers=ws.headers())))["items"]
    a = next(e for e in entities if e["is_default"])["id"]
    b = (
        await ok(
            await client.post(
                f"{api}/entities",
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
    ctx = ctx_of(ws)
    async with tenant_session(ctx, ws.sessions) as s:
        s.add(
            CompanyRegistration(
                tenant_id=ws.tenant_id,
                entity_id=uuid.UUID(b),
                country="IN",
                type_code="LUT",
                number="AD2703260000002",
                valid_to=date(2099, 3, 31),
                print_on_documents=False,
            )
        )
    for entity, qty, price, issued in ((a, "1000", "12.4500", 150), (b, "100", "20.0000", 80)):
        inside = InEntity(
            ws.tenant_id, ws.owner_id, ws.org, ws.owner_subject, ws.sessions, entity_id=entity
        )
        buyer = await party(client, inside, "Synthetic Buyer", ["customer"])
        acetone = await product(client, inside)
        so = await order(client, inside, buyer, [so_line(acetone, qty, price)])
        await invoice(client, inside, so["id"], issue_date=day(issued), payment_terms_days=30)
    member = await ws.add_member(Role.ADMIN)
    me = await ok(await client.get(f"{api}/me", headers=member))
    members: Any = await ok(await client.get(f"{api}/workspace/members", headers=ws.headers()))
    row = next(m for m in members if m["user_id"] == me["user_id"])
    limited = await ok(
        await client.put(
            f"{api}/workspace/members/{row['membership_id']}/entities",
            json={"entity_ids": [a]},
            headers=ws.headers(),
        )
    )
    assert limited["restricted"] is True
    # Both entities for the owner; only their own entity's rows and totals for the member.
    fake_llm.push("report_summary", words(("total:USD", "Total outstanding: USD 14,450.00")))
    both = await summary(client, ws.headers())
    assert len(both["highlights"][0]["row_ids"]) == 2
    own = {r["id"] for r in (await run_report(client, member, AGEING))["rows"]}
    assert len(own) == 1
    fake_llm.push("report_summary", words(("total:USD", "Total outstanding: USD 12,450.00")))
    mine = await summary(client, member)
    assert "Total outstanding: USD 12,450.00 across 1 row" in facts_sent(fake_llm)
    assert "14,450" not in facts_sent(fake_llm)
    assert set(mine["highlights"][0]["row_ids"]) == own
    assert mine["highlights"][0]["figure"]["value"] == "12450.00"
