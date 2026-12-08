"""`POST /reports/ask` (#99, ADR 0456): a question answered as a catalogue report and its filters,
on the fake model with the real database. The answer carries no report data and runs no report
SQL; every question is logged in `report_question_runs`."""

from __future__ import annotations

import json
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.ai.prompts.registry import get_prompt_registry
from app.ai.router.budget import BudgetGuard
from app.ai.router.health import ProviderHealth
from app.ai.router.router import ModelRouter
from app.api.deps import get_model_router
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.fake import FakeLLMProvider
from app.clients.llmtrace.fake import RecordingTracer
from app.core.config import get_settings
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.ai_run import AIRun
from app.models.report_question_run import ReportQuestionRun
from app.repositories.ai_run import ai_run_repositories
from app.services.ai_run_service import AIRunService
from tests.ai.conftest import config, task
from tests.integration.conftest import Workspace
from tests.integration.platform_access.support import (
    SALES_NO_COSTS,
    create_role,
    member_with_role,
)
from tests.integration.reports.support import counting
from tests.integration.reports.support import report as run_report

pytestmark = pytest.mark.asyncio

ASK = "/api/v1/reports/ask"
FEATURE = "/api/v1/ai/features/report_questions"
AGEING = "receivables-ageing"
QUESTION = "Who owes us more than 60 days? Biggest first"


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
        config(report_query_plan=task(output_schema="report_query.v1", feature="report_questions")),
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


@pytest.fixture
def deployment(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    def set_env(**env: str) -> None:
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        get_settings.cache_clear()

    yield set_env
    monkeypatch.undo()
    get_settings.cache_clear()


def plan(
    report_key: str | None = AGEING,
    filters: list[dict[str, Any]] | None = None,
    group_by: str | None = None,
    sort: str | None = None,
    alternatives: list[dict[str, str]] | None = None,
    explanation: str = "Receivables ageing, invoices more than 60 days late",
) -> dict[str, Any]:
    return {
        "report_key": report_key,
        "filters": filters or [],
        "group_by": group_by,
        "sort": sort,
        "explanation": explanation,
        "alternatives": alternatives or [],
    }


def ctx_of(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def rows(ws: Workspace) -> list[ReportQuestionRun]:
    async with tenant_session(ctx_of(ws), ws.sessions) as session:
        found = (await session.execute(select(ReportQuestionRun))).scalars().all()
        return list(found)


async def ask(
    client: httpx.AsyncClient, headers: dict[str, str], question: str = QUESTION, status: int = 200
) -> dict[str, Any]:
    r = await client.post(ASK, json={"question": question}, headers=headers)
    assert r.status_code == status, r.text
    body: dict[str, Any] = r.json()
    return body


def offered_text(fake_llm: FakeLLMProvider) -> dict[str, Any]:
    """The catalogue the model was sent in its last call, by report key."""
    first = fake_llm.calls[-1].request.messages[0].parts[0]
    text: str = first.text  # type: ignore[union-attr]
    raw = text.split("Report catalogue (JSON):\n", 1)[1].split("\n\nToday:", 1)[0]
    return {r["key"]: r for r in json.loads(raw)}


async def test_ac1_answered_question_returns_query_and_logs_run(
    client: httpx.AsyncClient,
    ws: Workspace,
    fake_llm: FakeLLMProvider,
    api_engine: AsyncEngine,
    api_sessions: async_sessionmaker[AsyncSession],
) -> None:
    fake_llm.push(
        "report_query_plan",
        plan(
            filters=[{"key": "bucket", "value": ["61_90", "90_plus"]}],
            group_by="customer",
            sort="-outstanding",
            explanation="Receivables ageing, invoices more than 60 days late, by buyer",
        ),
    )
    with counting(api_engine) as statements:
        body = await ask(client, ws.headers())
    assert body["status"] == "answered"
    assert body["report_key"] == AGEING
    assert body["title"] == "Receivables ageing"
    assert body["query"] == {
        "filters": {"bucket": ["61_90", "90_plus"]},
        "group_by": "customer",
        "sort": "-outstanding",
    }
    assert body["confidence"] == 1.0
    assert (body["alternatives"], body["dropped"]) == ([], [])
    assert body["question"] == QUESTION
    # No report data in the answer, and the flow read no report source.
    assert not {"rows", "totals", "values"} & set(body)
    sql = " ".join(statements).lower()
    for source in ("invoices", "sales_orders", "shipments", "payments"):
        assert f"from {source}" not in sql, source

    [row] = await rows(ws)
    assert str(row.id) == body["id"]
    assert row.user_id == ws.owner_id
    assert (row.status, row.report_key, row.question) == ("answered", AGEING, QUESTION)
    assert row.query == body["query"]
    assert row.explanation == body["explanation"]
    assert row.confidence == Decimal("1.0000")
    assert row.ai_run_id is not None
    async with tenant_session(ctx_of(ws), api_sessions) as session:
        run = await session.scalar(select(AIRun).where(AIRun.id == row.ai_run_id))
    assert run is not None
    assert run.task == "report_query_plan"


async def test_ac1_alternatives_lower_confidence_and_refused_items_are_listed(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    alt = [{"report_key": "order-book", "explanation": "Open orders with their values"}]
    fake_llm.push("report_query_plan", plan(alternatives=alt))
    body = await ask(client, ws.headers())
    assert body["confidence"] == 0.75
    assert [(a["report_key"], a["title"]) for a in body["alternatives"]] == [
        ("order-book", "Order book")
    ]
    fake_llm.push(
        "report_query_plan",
        plan(
            filters=[
                {"key": "bucket", "value": ["61_90"]},
                {"key": "buyer_country", "value": "DE"},
                {"key": "customer_id", "value": "Hansa"},
                {"key": "due_date", "value": ["2026-11-01", ""]},
            ]
        ),
    )
    body = await ask(client, ws.headers())
    assert body["confidence"] == 0.5
    assert body["query"]["filters"] == {"bucket": ["61_90"], "due_date": {"from": "2026-11-01"}}
    assert body["dropped"] == [
        {"key": "buyer_country", "reason": "unknown_filter"},
        {"key": "customer_id", "reason": "not_offered"},
    ]
    stored = await rows(ws)
    assert sorted(float(r.confidence or 0) for r in stored) == [0.5, 0.75]


async def test_ac2_cost_hidden_role_cannot_get_supplier_filter(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    role = await create_role(client, ws, SALES_NO_COSTS)
    hidden = await member_with_role(client, ws, role)
    answer = plan(
        "order-book",
        [{"key": "supplier_id", "value": "Acme"}, {"key": "order_status", "value": "confirmed"}],
        group_by="supplier",
        sort="-margin_pct",
        explanation="Open orders by supplier",
    )
    fake_llm.push("report_query_plan", answer)
    body = await ask(client, hidden)
    assert body["status"] == "answered"
    assert body["query"] == {
        "filters": {"order_status": ["confirmed"]},
        "group_by": None,
        "sort": None,
    }
    assert body["dropped"] == [
        {"key": "supplier_id", "reason": "unknown_filter"},
        {"key": "group_by", "reason": "unknown_group"},
        {"key": "sort", "reason": "unknown_sort"},
    ]
    assert body["confidence"] == 0.5
    # The model was never offered what this role cannot see.
    book = offered_text(fake_llm)["order-book"]
    assert "supplier" not in book["group_by"]
    assert not {"supplier", "unit_cost", "balance_cost", "margin_pct"} & set(book["sort"])
    # The owner is offered the supplier group and sort, but never a record id filter.
    fake_llm.push("report_query_plan", answer)
    owner = await ask(client, ws.headers())
    assert owner["dropped"] == [{"key": "supplier_id", "reason": "not_offered"}]
    assert owner["query"]["group_by"] == "supplier"
    assert owner["query"]["sort"] == "-margin_pct"
    full = offered_text(fake_llm)["order-book"]
    assert "supplier" in full["group_by"]
    assert all(f["key"] != "supplier_id" for f in full["filters"])


async def test_ac3_unsupported_names_closest_report(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    fake_llm.push(
        "report_query_plan",
        plan(
            None,
            alternatives=[
                {"report_key": "order-book", "explanation": "Open orders with their values"}
            ],
            explanation="Costs per container are not in any report",
        ),
    )
    body = await ask(client, ws.headers(), "What's our profit on the Hansa contract by container?")
    assert body["status"] == "unsupported"
    assert body["report_key"] is None
    assert body["title"] is None
    assert body["query"] == {"filters": {}, "group_by": None, "sort": None}
    assert body["confidence"] == 0.0
    assert body["explanation"] == "Costs per container are not in any report"
    assert [a["report_key"] for a in body["alternatives"]] == ["order-book"]
    [row] = await rows(ws)
    assert (row.status, row.report_key, row.confidence) == ("unsupported", None, Decimal("0"))
    assert row.query == {"filters": {}, "group_by": None, "sort": None}


async def test_ac4_model_failure_logs_failed_row(
    client: httpx.AsyncClient, other_ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    # A key that was not offered (no realisation scheme in this workspace's pack) is refused by
    # the narrowed schema; the answer is a 200 with the way to do it by hand.
    fake_llm.push("report_query_plan", plan("realisation-pending"), plan("realisation-pending"))
    body = await ask(client, other_ws.headers())
    assert body["status"] == "failed"
    assert body["report_key"] is None
    assert body["confidence"] == 0.0
    assert "set its filters yourself" in body["explanation"]
    assert body["query"] == {"filters": {}, "group_by": None, "sort": None}
    [row] = await rows(other_ws)
    assert (row.status, row.confidence, row.report_key) == ("failed", None, None)
    assert str(row.id) == body["id"]
    assert row.ai_run_id is not None


async def test_ac5_offered_catalogue_follows_role_and_pack(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    fake_llm: FakeLLMProvider,
) -> None:
    fake_llm.push("report_query_plan", plan(), plan())
    await ask(client, ws.headers())
    india = offered_text(fake_llm)
    assert "realisation-pending" in india
    assert "incentives-pending" in india
    fake_llm.push("report_query_plan", plan())
    await ask(client, other_ws.headers())
    germany = offered_text(fake_llm)
    assert "realisation-pending" not in germany
    assert AGEING in germany
    # A role without finance:read is offered receivables-ageing with no amount to sort by.
    viewer = await ws.add_member(Role.OPS)
    fake_llm.push("report_query_plan", plan())
    await ask(client, viewer)
    ops = offered_text(fake_llm)
    assert "outstanding" not in ops.get(AGEING, {"sort": []})["sort"]
    # The question reached the model as an untrusted data block.
    text = fake_llm.calls[-1].request.messages[0].parts[1].text  # type: ignore[union-attr]
    assert text.startswith("<<<UNTRUSTED_DATA")
    assert QUESTION in text


async def test_ac6_ai_off_and_shadow_409_viewer_still_works(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider, deployment: Any
) -> None:
    filters = json.dumps({"bucket": ["61_90"]})
    viewer_url = f"/api/v1/reports/{AGEING}"

    async def refused(why: str) -> None:
        body = await ask(client, ws.headers(), status=409)
        assert body["details"]["code"] == "ai_feature_disabled", why
        assert fake_llm.calls == []
        assert await rows(ws) == []
        r = await client.get(viewer_url, params={"filters": filters}, headers=ws.headers())
        assert r.status_code == 200, r.text

    off = await client.put(FEATURE, json={"enabled": False}, headers=ws.headers())
    assert off.status_code == 200, off.text
    await refused("switch off")
    on = await client.put(FEATURE, json={"enabled": True}, headers=ws.headers())
    assert on.status_code == 200, on.text
    deployment(AI_REPORT_QUESTIONS_ENABLED="false")
    await refused("deployment flag off")
    deployment(AI_REPORT_QUESTIONS_ENABLED="true", AI_DEFAULT_MODE="shadow")
    await refused("deployment shadow")
    # The manual twin with the same filters through the shared helper.
    data = await run_report(client, ws.headers(), AGEING, filters={"bucket": ["61_90"]})
    assert data["rows"] == []


async def test_ac7_permission_and_tenant_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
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
    await ask(client, nobody, status=403)
    assert fake_llm.calls == []
    assert await rows(ws) == []

    fake_llm.push("report_query_plan", plan())
    await ask(client, ws.headers())
    assert len(await rows(ws)) == 1
    assert await rows(other_ws) == []
    fake_llm.push("report_query_plan", plan())
    await ask(client, other_ws.headers(), "Who owes us money?")
    [theirs] = await rows(other_ws)
    assert theirs.tenant_id == other_ws.tenant_id
    assert theirs.question == "Who owes us money?"
    [mine] = await rows(ws)
    assert mine.question == QUESTION
    async with tenant_session(ctx_of(ws), ws.sessions) as session:
        total = await session.scalar(select(func.count()).select_from(ReportQuestionRun))
    assert total == 1
    # Every built-in role may ask.
    viewer = await ws.add_member(Role.VIEWER)
    fake_llm.push("report_query_plan", plan())
    await ask(client, viewer)


async def test_request_validation(client: httpx.AsyncClient, ws: Workspace) -> None:
    for body in (
        {"question": "hi"},
        {"question": "   "},
        {"question": "x" * 501},
        {"question": "Who owes us money?", "report_key": AGEING},
        {},
    ):
        r = await client.post(ASK, json=body, headers=ws.headers())
        assert r.status_code == 422, (body, r.text)
    assert await rows(ws) == []
