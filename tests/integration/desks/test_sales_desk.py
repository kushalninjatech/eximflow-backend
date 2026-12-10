"""The Sales desk on the real database (#83, ADR 0456 "Sales desk (#83)"): an RFQ with gaps gets
its clarifying question, a complete quotation is proposed for sending (a person approves), a sent
quotation is followed up before its validity ends; AI off, tenant isolation and permissions."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.desks.base import CaseRef
from app.ai.desks.registry import desks
from app.ai.desks.runner import DeskTurnRunner
from app.ai.desks.runtime import DeskRuntime
from app.ai.desks.sales import SalesDesk
from app.ai.desks.sales.snapshot import read_snapshot
from app.ai.desks.selection import ModelDeskSelector
from app.ai.prompts.registry import PromptRegistry
from app.ai.router.budget import BudgetGuard
from app.ai.router.health import ProviderHealth
from app.ai.router.router import ModelRouter
from app.api.deps import get_object_storage, get_pdf, get_queue, get_upload_scanner
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.fake import FakeLLMProvider
from app.clients.llmtrace.fake import RecordingTracer
from app.clients.locks.fake import MemoryLockStore
from app.clients.pdf.fake import HtmlOnlyRenderer
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.fake import FakeScanner
from app.clients.storage.fake import FakeStorage
from app.core import clock
from app.core.ai_features import AIFeature
from app.core.constants import ModelTier
from app.core.desk_constants import DeskKey, TurnTrigger
from app.core.tenancy import TenantContext
from app.db.session import DbSession, tenant_session
from app.models.approval import Approval
from app.models.intake import RequirementAnalysis
from app.models.task import Task
from app.repositories.ai_run import AIRunRepositories, ai_run_repositories
from app.repositories.desk import DeskRepositories
from app.services.ai_run_service import AIRunService
from app.services.desk_events import install
from app.services.desk_timers import register_desk_timers
from app.services.timer_handlers import TimerHandlerRegistry
from tests.ai.conftest import config, task
from tests.integration.conftest import Workspace
from tests.integration.desks.support import (
    case_of,
    fire_wakes,
    run_enqueued,
    system,
    wakes,
)
from tests.integration.orders_support import (
    QT,
    create_quotation,
    if_match,
    line,
    party,
    product,
    requirement,
    transition,
)
from tests.integration.platform_access.support import create_role, member_with_role

API = "/api/v1"
TASK = "desk_plan_sales"
REQ = f"{API}/orders/requirements"


@pytest.fixture
def app(app: FastAPI) -> FastAPI:
    app.dependency_overrides[get_object_storage] = lambda: FakeStorage()
    app.dependency_overrides[get_queue] = lambda: FakeTaskQueue()
    app.dependency_overrides[get_upload_scanner] = lambda: FakeScanner()
    app.dependency_overrides[get_pdf] = lambda: HtmlOnlyRenderer()
    return app


@pytest.fixture
def sales() -> Iterator[SalesDesk]:
    """The sales desk is this deployment's desk; the event hook follows its events."""
    desk = SalesDesk()
    with desks.override(desk):
        install(desks)
        yield desk
    install(desks)


@pytest.fixture
def sales_router(
    fake_llm: FakeLLMProvider, api_sessions: async_sessionmaker[AsyncSession]
) -> ModelRouter:
    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, api_sessions)

    recorder = AIRunService(scope)
    cfg = config(
        **{
            TASK: task(
                tier=ModelTier.FAST,
                feature=AIFeature.SALES_DESK.value,
                output_schema="desk_selection.v1",
                temperature=None,
                cost_ceiling_usd=Decimal("0.05"),
            )
        }
    )
    return ModelRouter(
        cfg,
        {fake_llm.name: fake_llm},
        prompts=PromptRegistry(),
        recorder=recorder,
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal("10"), requests_per_minute=1000
        ),
        tracer=RecordingTracer(),
        health=ProviderHealth(failure_threshold=3, open_s=30),
        features=recorder,
    )


@pytest.fixture
def turn_queue() -> FakeTaskQueue:
    return FakeTaskQueue()


@pytest.fixture
def sales_runtime(
    ws: Workspace, sales: SalesDesk, sales_router: ModelRouter, turn_queue: FakeTaskQueue
) -> DeskRuntime:
    return DeskRuntime(
        ws.sessions, registry=desks, selector=ModelDeskSelector(sales_router), queue=turn_queue
    )


@pytest.fixture
def sales_runner(sales_runtime: DeskRuntime) -> DeskTurnRunner:
    return DeskTurnRunner(sales_runtime, MemoryLockStore())


@pytest.fixture
def sales_timers(turn_queue: FakeTaskQueue) -> TimerHandlerRegistry:
    registry = TimerHandlerRegistry()
    register_desk_timers(registry, queue=lambda: turn_queue)
    return registry


async def ok(r: httpx.Response, code: int = 200) -> Any:
    assert r.status_code == code, r.text
    return r.json() if r.content else None


async def buyer(client: httpx.AsyncClient, ws: Workspace) -> tuple[str, str]:
    tag = uuid.uuid4().hex[:6]
    pid = await party(client, ws, f"Rheinfeld Chemie Synthetic {tag}", ["customer"])
    contact = await ok(
        await client.post(
            f"{API}/parties/{pid}/contacts",
            json={"name": "Anna", "email": f"buying.{tag}@example.test", "is_primary": True},
            headers=ws.headers(),
        ),
        201,
    )
    return pid, str(contact["id"])


async def enquiry(client: httpx.AsyncClient, ws: Workspace, customer: str) -> str:
    return str((await requirement(client, ws, customer))["id"])


async def analysed(ws: Workspace, rid: str, gaps: list[str]) -> None:
    """What the enquiry's AI analysis records (the reader itself is tested elsewhere)."""
    async with tenant_session(system(ws), ws.sessions) as s:
        s.add(
            RequirementAnalysis(
                tenant_id=ws.tenant_id,
                requirement_id=uuid.UUID(rid),
                status="completed",
                analysed_at=clock.now(),
                gaps=gaps,
            )
        )


async def steps(
    client: httpx.AsyncClient, ws: Workspace, rid: str, headers: dict[str, str] | None = None
) -> dict[str, Any]:
    body: dict[str, Any] = await ok(
        await client.get(
            f"{REQ}/{rid}/next-steps", params={"desk": "sales"}, headers=headers or ws.headers()
        )
    )
    return body


async def approvals(ws: Workspace, case_id: uuid.UUID, action: str) -> list[Approval]:
    async with tenant_session(system(ws), ws.sessions) as s:
        stmt = (
            select(Approval)
            .where(Approval.desk_case_id == case_id, Approval.action_type == action)
            .order_by(Approval.created_at)
        )
        return list((await s.execute(stmt)).scalars())


async def stale(ws: Workspace, document_id: str, value: bool) -> None:
    """What the staleness check (#649) records on a generated document."""
    async with tenant_session(system(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE generated_documents SET out_of_date = :v WHERE document_id = :d"),
            {"v": value, "d": uuid.UUID(document_id)},
        )


async def enquiry_tasks(ws: Workspace, rid: str) -> list[Task]:
    async with tenant_session(system(ws), ws.sessions) as s:
        stmt = (
            select(Task)
            .where(Task.record_type == "requirement", Task.record_id == uuid.UUID(rid))
            .order_by(Task.created_at)
        )
        return list((await s.execute(stmt)).scalars())


async def open_case(ws: Workspace, rid: str) -> uuid.UUID:
    case = await case_of(ws, uuid.UUID(rid))
    assert case is not None
    assert (case.desk, case.subject_type) == ("sales", "requirement")
    return case.id


async def test_ac4_rfq_to_follow_up(
    client: httpx.AsyncClient,
    ws: Workspace,
    sales_runtime: DeskRuntime,
    sales_runner: DeskTurnRunner,
    sales_timers: TimerHandlerRegistry,
    turn_queue: FakeTaskQueue,
    fake_llm: FakeLLMProvider,
) -> None:
    pid, contact = await buyer(client, ws)
    rid = await enquiry(client, ws, pid)
    case_id = await open_case(ws, rid)

    # 1. The RFQ's analysis lists gaps: the clarifying question is proposed to the buyer.
    await analysed(ws, rid, ["packing", "delivery_window"])
    first = await sales_runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.EVENT)
    assert first.status is not None
    [question] = await approvals(ws, case_id, "send_message")
    assert (question.status, question.automation) == ("pending", "sales_desk")
    assert (question.subject_type, str(question.subject_id)) == ("requirement", rid)
    assert question.recipient_party_id == uuid.UUID(pid)
    assert [str(c) for c in question.recipient_contact_ids] == [contact]
    assert "- the packing you prefer" in str(question.payload["body"])
    # Gaps read from an outside enquiry: a person approves.
    assert "untrusted_context" in question.risk_flags
    # Drafting the quotation is a person's task on the enquiry (`tasks.add`).
    async with tenant_session(system(ws), ws.sessions) as s:
        tasks = list(
            (
                await s.execute(
                    select(Task).where(
                        Task.record_type == "requirement", Task.record_id == uuid.UUID(rid)
                    )
                )
            ).scalars()
        )
    assert [t.source for t in tasks] == ["ai"]
    assert "Draft the quotation" in tasks[0].title
    shown = {i["key"]: i for i in (await steps(client, ws, rid))["items"]}
    assert shown["rfq_gaps"]["approval_id"] == str(question.id)
    assert shown["quotation_to_draft"]["task_id"] == str(tasks[0].id)

    # 2. A person drafts the quotation and generates its document: sending it is proposed with
    #    the quotation record's total, and waits for a person whatever the policy.
    sku = await product(client, ws, f"ACE-{uuid.uuid4().hex[:6]}", "Acetone (synthetic)")
    valid = clock.now().date() + timedelta(days=10)
    q = await create_quotation(
        client,
        ws,
        pid,
        [line(sku, qty="16000", price="1.2000")],
        requirement_id=rid,
        valid_until=valid.isoformat(),
    )
    doc = await ok(
        await client.post(
            f"{API}/documents/generate",
            json={"type": "QUOTATION", "quotation_id": q["id"]},
            headers=ws.headers(),
        ),
        201,
    )
    await sales_runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.EVENT)
    [send] = await approvals(ws, case_id, "send_document")
    assert (send.status, send.route) == ("pending", "require_approval")
    assert (send.subject_type, str(send.subject_id)) == ("quotation", q["id"])
    assert send.money_amount == Decimal(q["total_amount"])
    assert send.money_currency == q["currency"]
    assert send.payload["attachments"] == [doc["document_id"]]

    # 2b. (D2) The document goes out of date: nothing new is proposed; regenerating is a task.
    await stale(ws, doc["document_id"], True)
    await sales_runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.EVENT)
    assert len(await approvals(ws, case_id, "send_document")) == 1
    assert any("Regenerate" in t.title for t in await enquiry_tasks(ws, rid))
    await stale(ws, doc["document_id"], False)

    # 2c. (D3) A person approves the send (queued in the outbox), then changes the quotation
    #     and regenerates its document: no second send, only "mark it sent".
    await ok(await client.post(f"{API}/approvals/{send.id}/approve", json={}, headers=ws.headers()))
    fresh = await ok(await client.get(f"{QT}/{q['id']}", headers=ws.headers()))
    await ok(
        await client.patch(
            f"{QT}/{q['id']}",
            json={"valid_until": (valid + timedelta(days=1)).isoformat()},
            headers=if_match(ws, fresh["version"]),
        )
    )
    again = await ok(
        await client.post(
            f"{API}/documents/generate",
            json={"type": "QUOTATION", "quotation_id": q["id"]},
            headers=ws.headers(),
        ),
        201,
    )
    assert again["document_id"] != doc["document_id"]
    valid += timedelta(days=1)
    await sales_runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.EVENT)
    assert [a.id for a in await approvals(ws, case_id, "send_document")] == [send.id]
    assert any("Mark" in t.title for t in await enquiry_tasks(ws, rid))
    shown = {i["key"]: i for i in (await steps(client, ws, rid))["items"]}
    assert "mark it sent" in shown[f"quotation_unsent:{q['ref'].lower()}"]["title"]

    # 3. The person sends it; the buyer stays silent. The desk waits, and the case wakes when
    #    the follow-up window opens (validity - 3 days, workspace time zone: UTC here).
    r = await transition(client, ws, f"{QT}/{q['id']}", "sent")
    assert r.status_code == 200, r.text
    # The send's event woke the case (one coalesced wake): its turn runs as the worker would.
    await fire_wakes(ws, sales_timers)
    ran = await run_enqueued(turn_queue, sales_runner)
    key = f"quotation_expiring:{q['ref'].lower()}"
    assert any(
        r["item_key"] == key and r["outcome"] == "waiting" for o in ran for r in o.results
    ), [o.results for o in ran]
    follow_up = datetime.combine(valid - timedelta(days=3), time(0), UTC)
    assert [w.due_at for w in await wakes(ws, case_id)] == [follow_up]
    assert await approvals(ws, case_id, "send_reminder") == []

    # 4. The wake fires inside the window: a follow-up to the buyer, before the validity ends.
    at = follow_up + timedelta(hours=1)
    with clock.frozen_at(at):
        await fire_wakes(ws, sales_timers, at=at)
        outcomes = await run_enqueued(turn_queue, sales_runner)
    assert outcomes
    [reminder] = await approvals(ws, case_id, "send_reminder")
    assert reminder.status == "pending"
    assert (reminder.subject_type, str(reminder.subject_id)) == ("quotation", q["id"])
    assert [str(c) for c in reminder.recipient_contact_ids] == [contact]
    assert reminder.created_at < datetime.combine(valid, time(0), UTC)
    # Every item had at most one candidate: the selector was never asked.
    assert fake_llm.calls == []


async def test_ac5_ai_off(
    client: httpx.AsyncClient,
    ws: Workspace,
    sales: SalesDesk,
    fake_llm: FakeLLMProvider,
) -> None:
    pid, _ = await buyer(client, ws)
    rid = await enquiry(client, ws, pid)
    case_id = await open_case(ws, rid)
    await analysed(ws, rid, ["packing"])
    on = await steps(client, ws, rid)
    assert on["ai_planning"] is True
    assert {i["desk"] for i in on["items"]} == {"sales"}
    assert {i["key"] for i in on["items"]} == {"rfq_gaps", "quotation_to_draft"}

    await ok(
        await client.put(
            f"{API}/ai/features/sales_desk", json={"enabled": False}, headers=ws.headers()
        )
    )
    other = await enquiry(client, ws, pid)
    assert await case_of(ws, uuid.UUID(other)) is None
    r = await client.post(f"{API}/desk-cases/{case_id}/wake", headers=ws.headers())
    assert r.status_code == 409, r.text
    details = r.json()["details"]
    assert (details["code"], details["feature"]) == ("ai_feature_disabled", "sales_desk")
    off = await steps(client, ws, rid)
    assert off["ai_planning"] is False
    assert [(i["key"], i["deadline"]) for i in off["items"]] == [
        (i["key"], i["deadline"]) for i in on["items"]
    ]
    # The checklist is there for an enquiry that never had a case.
    assert [i["key"] for i in (await steps(client, ws, other))["items"]] == ["quotation_to_draft"]
    assert fake_llm.calls == []
    async with tenant_session(system(ws), ws.sessions) as s:
        assert (await s.execute(select(func.count()).select_from(Approval))).scalar_one() == 0


class _Scope:
    def __init__(self, ctx: TenantContext, session: DbSession) -> None:
        self._ctx = ctx
        self._repos = DeskRepositories.on(session)

    @property
    def ctx(self) -> TenantContext:
        return self._ctx

    def repo[R](self, factory: Callable[[DbSession], R]) -> R:
        return self._repos.repo(factory)


async def test_ac6_other_tenant_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, sales: SalesDesk
) -> None:
    pid, _ = await buyer(client, ws)
    rid = await enquiry(client, ws, pid)
    r = await client.get(f"{REQ}/{rid}/next-steps", headers=other_ws.headers())
    assert r.status_code == 404, r.text
    assert r.json()["details"]["code"] == "not_found"
    # The snapshot on tenant B's transaction sees none of tenant A's rows.
    ref = CaseRef(
        id=uuid.uuid4(),
        tenant_id=other_ws.tenant_id,
        desk=DeskKey.SALES,
        subject_type="requirement",
        subject_id=uuid.UUID(rid),
    )
    async with tenant_session(system(other_ws), other_ws.sessions) as s:
        snapshot = await read_snapshot(_Scope(system(other_ws), s), ref, now=clock.now())
    assert snapshot.facts == {}
    assert snapshot.versions == ()
    assert sales.open_items(snapshot, now=clock.now()) == []


async def test_ac7_no_trade_read_403(
    client: httpx.AsyncClient, ws: Workspace, sales: SalesDesk
) -> None:
    pid, _ = await buyer(client, ws)
    rid = await enquiry(client, ws, pid)
    role = await create_role(client, ws, {"name": "Settings only", "permissions": ["tenant:read"]})
    nobody = await member_with_role(client, ws, role)
    r = await client.get(f"{REQ}/{rid}/next-steps", headers=nobody)
    assert r.status_code == 403, r.text
    assert (await steps(client, ws, rid))["items"]


async def regaps(ws: Workspace, rid: str, gaps: list[str]) -> None:
    async with tenant_session(system(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE requirement_analyses SET gaps = :g WHERE requirement_id = :r"),
            {"g": gaps, "r": uuid.UUID(rid)},
        )


async def test_d1_the_clarifying_question_is_never_asked_twice(
    client: httpx.AsyncClient, ws: Workspace, sales_runtime: DeskRuntime
) -> None:
    pid, _ = await buyer(client, ws)

    # Approved and queued in the outbox, then the gaps change: the desk waits, no new question.
    rid = await enquiry(client, ws, pid)
    case_id = await open_case(ws, rid)
    await analysed(ws, rid, ["packing"])
    await sales_runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.EVENT)
    [first] = await approvals(ws, case_id, "send_message")
    await ok(
        await client.post(f"{API}/approvals/{first.id}/approve", json={}, headers=ws.headers())
    )
    await regaps(ws, rid, ["packing", "payment_terms"])
    turn = await sales_runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.EVENT)
    assert [a.id for a in await approvals(ws, case_id, "send_message")] == [first.id]
    assert any(r["item_key"] == "rfq_gaps" and r["outcome"] == "waiting" for r in turn.results), (
        turn.results
    )

    # A person rejects it, then the gaps change: a task for a person, never a new question.
    other = await enquiry(client, ws, pid)
    other_case = await open_case(ws, other)
    await analysed(ws, other, ["packing"])
    await sales_runtime.run_turn(system(ws), other_case, trigger=TurnTrigger.EVENT)
    [asked] = await approvals(ws, other_case, "send_message")
    await ok(
        await client.post(
            f"{API}/approvals/{asked.id}/reject",
            json={"reason": "We'll call the buyer instead"},
            headers=ws.headers(),
        )
    )
    await regaps(ws, other, ["packing", "payment_terms"])
    await sales_runtime.run_turn(system(ws), other_case, trigger=TurnTrigger.EVENT)
    assert [a.id for a in await approvals(ws, other_case, "send_message")] == [asked.id]
    assert any("about enquiry" in t.title for t in await enquiry_tasks(ws, other))


async def test_the_newest_quotations_are_kept(
    client: httpx.AsyncClient, ws: Workspace, sales: SalesDesk
) -> None:
    """At most 5 quotations a turn: the newest, so an old one drops out before a new one."""
    pid, _ = await buyer(client, ws)
    rid = await enquiry(client, ws, pid)
    refs = []
    for _ in range(6):
        q = await create_quotation(client, ws, pid, [line(None, price=None)], requirement_id=rid)
        refs.append(q["ref"].lower())
    keys = {i["key"] for i in (await steps(client, ws, rid))["items"]}
    assert keys == {f"quotation_to_draft:{r}" for r in refs[1:]}
