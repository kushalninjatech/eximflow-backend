"""The Collections desk on the real database (#82, ADR 0456 "Collections desk (#82)"): a short
payment within the bank-charges band (a task and a message, then the case closes when it is
booked), a complaint pausing the reminder ladder, AI off, tenant isolation and permissions."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.desks.base import CaseRef
from app.ai.desks.collections import CollectionsDesk
from app.ai.desks.collections.snapshot import read_snapshot
from app.ai.desks.registry import desks
from app.ai.desks.runtime import DeskRuntime
from app.ai.desks.selection import ModelDeskSelector
from app.ai.prompts.registry import PromptRegistry
from app.ai.router.budget import BudgetGuard
from app.ai.router.health import ProviderHealth
from app.ai.router.router import ModelRouter
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.base import LLMRequest
from app.clients.llm.fake import FakeLLMProvider, FakeReply
from app.clients.llmtrace.fake import RecordingTracer
from app.clients.queue.fake import FakeTaskQueue
from app.core import clock
from app.core.ai_features import AIFeature
from app.core.constants import ModelTier, Role
from app.core.desk_constants import DeskKey, TurnTrigger
from app.core.payment_constants import TimerKind as PaymentTimerKind
from app.core.tenancy import TenantContext
from app.db.session import DbSession, tenant_session
from app.models.approval import Approval
from app.models.audit import DomainEvent
from app.models.desk import DeskCase
from app.models.task import Task
from app.repositories.ai_run import AIRunRepositories, ai_run_repositories
from app.repositories.desk import DeskRepositories
from app.services.ai_run_service import AIRunService
from app.services.desk_events import install
from app.services.timer_dispatch_service import TimerDispatchService
from app.services.timer_handlers import TimerHandlerRegistry, handle_invoice_collection
from tests.ai.conftest import config, task
from tests.ai_switches import turn_off
from tests.desk_support import offered
from tests.integration.claims.support import create as create_claim
from tests.integration.claims.support import move as move_claim
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.desks.support import system
from tests.integration.payments.support import (
    API,
    INVOICES,
    PAYMENTS,
    customer,
    if_match,
    invoice,
    ok,
    payment,
    post,
    receivable,
    sales_order,
)
from tests.integration.payments.support import NOW as PAYMENTS_NOW

TASK = "desk_plan_collections"


@pytest.fixture
def collections() -> Iterator[CollectionsDesk]:
    """The collections desk is this deployment's desk; the event hook follows its events."""
    desk = CollectionsDesk()
    with desks.override(desk):
        install(desks)
        yield desk
    install(desks)


@pytest.fixture
def col_router(
    fake_llm: FakeLLMProvider, api_sessions: async_sessionmaker[AsyncSession]
) -> ModelRouter:
    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, api_sessions)

    recorder = AIRunService(scope)
    cfg = config(
        **{
            TASK: task(
                tier=ModelTier.FAST,
                feature=AIFeature.COLLECTIONS_DESK.value,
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
def col_runtime(
    api_sessions: async_sessionmaker[AsyncSession],
    collections: CollectionsDesk,
    col_router: ModelRouter,
) -> DeskRuntime:
    return DeskRuntime(
        api_sessions, registry=desks, selector=ModelDeskSelector(col_router), queue=FakeTaskQueue()
    )


def prefer(text: str) -> Callable[[LLMRequest], FakeReply]:
    """A scripted selector: per item, the candidate whose label has `text`, else the first."""

    def reply(request: LLMRequest) -> FakeReply:
        chosen: dict[str, str] = {}
        for c in offered(request):
            if c["item"] not in chosen or text in c["does"]:
                chosen[c["item"]] = c["id"]
        return FakeReply(
            output={
                "selected": [
                    {"candidate_id": i, "reason_code": "most_urgent"} for i in chosen.values()
                ],
                "note": "Scripted selector.",
            }
        )

    return reply


async def steps(
    client: httpx.AsyncClient, ws: Workspace, inv: str, headers: dict[str, str] | None = None
) -> dict[str, Any]:
    r = await client.get(
        f"{INVOICES}/{inv}/next-steps",
        params={"desk": "collections"},
        headers=headers or ws.headers(),
    )
    return ok(r)


async def case_on(ws: Workspace, inv: str) -> DeskCase | None:
    async with tenant_session(system(ws), ws.sessions) as s:
        stmt = select(DeskCase).where(
            DeskCase.subject_id == uuid.UUID(inv), DeskCase.desk == "collections"
        )
        return (await s.execute(stmt)).scalar_one_or_none()


async def opened(ws: Workspace, inv: str) -> uuid.UUID:
    case = await case_on(ws, inv)
    assert case is not None
    assert (case.subject_type, case.status) == ("invoice", "active")
    return case.id


async def invoice_tasks(ws: Workspace, inv: str) -> list[Task]:
    async with tenant_session(system(ws), ws.sessions) as s:
        stmt = select(Task).where(
            Task.record_type == "invoice", Task.record_id == uuid.UUID(inv), Task.source == "ai"
        )
        return list((await s.execute(stmt)).scalars())


async def case_approvals(ws: Workspace, case_id: uuid.UUID) -> list[Approval]:
    async with tenant_session(system(ws), ws.sessions) as s:
        stmt = select(Approval).where(Approval.desk_case_id == case_id)
        return list((await s.execute(stmt)).scalars())


async def test_ac3_short_payment_and_close(
    client: httpx.AsyncClient,
    make_workspace: WorkspaceFactory,
    col_runtime: DeskRuntime,
    fake_llm: FakeLLMProvider,
) -> None:
    # A German exporter: its pack has no realisation rule, so a paid invoice is done.
    de = await make_workspace(country="DE", currency="EUR", fiscal_year_start_month=1)
    cust = await customer(client, de)
    so = await sales_order(client, de, cust, price="18.4000")
    inv = await invoice(client, de, so["id"])
    assert (inv["currency"], Decimal(inv["total_amount"])) == ("USD", Decimal("18400"))
    iid = str(inv["id"])
    case_id = await opened(de, iid)

    # USD 18,355.00 arrives and a person matches it: 45.00 is left, within the band.
    p = await payment(client, de, "18355.00", payer_party_id=cust, bank_reference="FT-SYN-82")
    made = await post(
        client,
        f"{PAYMENTS}/{p['id']}/allocate",
        {"lines": [{"invoice_id": iid, "amount": "18355.00"}]},
        de.headers(),
        200,
    )
    [short] = (await steps(client, de, iid))["items"]
    assert short["key"] == "short_payment"
    assert short["title"] == (
        "Received USD 18,355.00 of 18,400.00: 45.00 short (likely bank charges)"
    )
    assert short["waiting_on"] == "person"
    assert short["deadline"] is not None
    assert short["desk_name"] == "Collections desk"

    # Turn 1: the selector picks the question for a person: one AI task on the invoice.
    fake_llm.push(TASK, prefer("as bank charges"), prefer("about the short payment"))
    first = await col_runtime.run_turn(system(de), case_id, trigger=TurnTrigger.TIMER)
    assert [r["outcome"] for r in first.results] == ["done"]
    [t] = await invoice_tasks(de, iid)
    assert t.title.startswith("Book USD 45.00 short on invoice")
    shown = {i["key"]: i for i in (await steps(client, de, iid))["items"]}
    assert shown["short_payment"]["task_id"] == str(t.id)
    # Turn 2: the message asking the buyer, with the record's amount.
    second = await col_runtime.run_turn(system(de), case_id, trigger=TurnTrigger.TIMER)
    assert [r["outcome"] for r in second.results] == ["proposed"]
    [approval] = await case_approvals(de, case_id)
    assert approval.action_type == "send_message"
    assert approval.automation == "collections_desk"
    assert approval.recipient_party_id == uuid.UUID(cust)
    assert approval.money_amount == Decimal("45.0000")
    assert approval.money_currency == "USD"
    assert "USD 18,355.00" in str(approval.payload["body"])
    assert len(await invoice_tasks(de, iid)) == 1

    # The 45.00 is booked as bank charges: the invoice is paid, the case closes.
    pay = made["payment"]
    undone = ok(
        await client.delete(
            f"{PAYMENTS}/{pay['id']}/allocations/{pay['allocations'][0]['id']}",
            headers=if_match(de.headers(), pay["version"]),
        )
    )
    rebooked = await post(
        client,
        f"{PAYMENTS}/{p['id']}/allocate",
        {"lines": [{"invoice_id": iid, "amount": "18355.00", "bank_charges": "45.00"}]},
        if_match(de.headers(), undone["version"]),
        200,
    )
    assert [i["status"] for i in rebooked["invoices"]] == ["paid"]
    assert (await steps(client, de, iid))["items"] == []
    last = await col_runtime.run_turn(system(de), case_id, trigger=TurnTrigger.TIMER)
    assert last.results == ()
    case = await case_on(de, iid)
    assert case is not None
    assert case.status == "closed"
    assert case.next_wake_at is None
    # No reminder was ever proposed, and nothing more is after the close.
    approvals = await case_approvals(de, case_id)
    assert [a.action_type for a in approvals] == ["send_message"]


async def test_ac4_complaint_pauses_ladder(
    client: httpx.AsyncClient,
    ws: Workspace,
    col_runtime: DeskRuntime,
) -> None:
    today = clock.now().date()
    rec = await receivable(
        client,
        ws,
        issue_date=str(today - timedelta(days=70)),
        due_date=str(today - timedelta(days=40)),
    )
    iid = str(rec.invoice["id"])
    case_id = await opened(ws, iid)
    claim = await create_claim(client, ws, invoice_ref=rec.invoice["ref"])
    assert claim["invoice_id"] == iid

    keys = {i["key"] for i in (await steps(client, ws, iid))["items"]}
    assert f"complaint_open:{claim['id']}" in keys
    overdue = [k for k in keys if k.startswith("invoice_overdue:")]
    assert overdue
    paused = await col_runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    waits = {str(r["item_key"]): r["outcome"] for r in paused.results}
    assert waits[overdue[0]] == "waiting"
    assert not [
        a for a in await case_approvals(ws, case_id) if a.action_type == "send_payment_reminder"
    ]
    # The claim is linked to the case, so its closing wakes it.
    async with tenant_session(system(ws), ws.sessions) as s:
        links = await DeskRepositories.on(s).links.for_case(case_id)
    assert ("claim", uuid.UUID(claim["id"])) in {(lk.subject_type, lk.subject_id) for lk in links}

    # The buyer withdraws the claim: the ladder resumes with the reminder.
    ok(await move_claim(client, ws, claim, "withdrawn", "Buyer dropped the claim"))
    keys = {i["key"] for i in (await steps(client, ws, iid))["items"]}
    assert not any(k.startswith("complaint_open:") for k in keys)
    resumed = await col_runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    outcomes = {str(r["item_key"]): r["outcome"] for r in resumed.results}
    assert outcomes[overdue[0]] == "proposed"
    [reminder] = [
        a for a in await case_approvals(ws, case_id) if a.action_type == "send_payment_reminder"
    ]
    assert reminder.recipient_party_id == uuid.UUID(rec.customer_id)
    assert reminder.money_amount == Decimal(rec.invoice["outstanding_amount"])


async def test_ac5_ai_off(
    client: httpx.AsyncClient,
    ws: Workspace,
    collections: CollectionsDesk,
    fake_llm: FakeLLMProvider,
) -> None:
    rec = await receivable(client, ws)
    iid = str(rec.invoice["id"])
    case_id = await opened(ws, iid)
    on = await steps(client, ws, iid)
    assert on["ai_planning"] is True
    assert {i["desk"] for i in on["items"]} == {"collections"}
    # An Indian exporter: the IN pack's realisation deadline is an item from day one.
    assert any(i["key"] == "proceeds_deadline" for i in on["items"])

    ok(
        await client.put(
            f"{API}/ai/features/collections_desk", json={"enabled": False}, headers=ws.headers()
        )
    )
    other = await receivable(client, ws)
    assert await case_on(ws, str(other.invoice["id"])) is None
    r = await client.post(f"{API}/desk-cases/{case_id}/wake", headers=ws.headers())
    assert r.status_code == 409, r.text
    details = r.json()["details"]
    assert (details["code"], details["feature"]) == ("ai_feature_disabled", "collections_desk")
    off = await steps(client, ws, iid)
    assert off["ai_planning"] is False
    assert [(i["key"], i["title"], i["deadline"]) for i in off["items"]] == [
        (i["key"], i["title"], i["deadline"]) for i in on["items"]
    ]
    # The same list for an invoice that never had a case.
    assert any(
        i["key"] == "proceeds_deadline"
        for i in (await steps(client, ws, str(other.invoice["id"])))["items"]
    )
    assert fake_llm.calls == []
    async with tenant_session(system(ws), ws.sessions) as s:
        # Nothing proposed by a desk (invoicing files its own approvals, e.g. e-invoicing).
        stmt = select(func.count()).where(
            (Approval.desk_case_id.is_not(None)) | (Approval.automation == "collections_desk")
        )
        assert (await s.execute(stmt)).scalar_one() == 0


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
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    collections: CollectionsDesk,
) -> None:
    rec = await receivable(client, ws)
    iid = str(rec.invoice["id"])
    r = await client.get(f"{INVOICES}/{iid}/next-steps", headers=other_ws.headers())
    assert r.status_code == 404, r.text
    assert r.json()["details"]["code"] == "not_found"
    # The snapshot on tenant B's transaction sees none of tenant A's rows.
    ref = CaseRef(
        id=uuid.uuid4(),
        tenant_id=other_ws.tenant_id,
        desk=DeskKey.COLLECTIONS,
        subject_type="invoice",
        subject_id=uuid.UUID(iid),
    )
    now = clock.now()
    async with tenant_session(system(other_ws), other_ws.sessions) as s:
        snapshot = await read_snapshot(_Scope(system(other_ws), s), ref, now=now)
    assert snapshot.facts == {}
    assert snapshot.versions == ()
    assert collections.open_items(snapshot, now=now) == []


async def test_ac7_no_finance_read_403(
    client: httpx.AsyncClient, ws: Workspace, collections: CollectionsDesk
) -> None:
    rec = await receivable(client, ws)
    iid = str(rec.invoice["id"])
    sales = await ws.add_member(Role.SALES)
    r = await client.get(f"{INVOICES}/{iid}/next-steps", headers=sales)
    assert r.status_code == 403, r.text
    assert (await steps(client, ws, iid))["items"]


async def test_a_buyers_unmatched_payment_shows_on_its_oldest_open_invoice_only(
    client: httpx.AsyncClient, ws: Workspace, collections: CollectionsDesk
) -> None:
    today = clock.now().date()
    cust = await customer(client, ws)
    older = await invoice(
        client,
        ws,
        (await sales_order(client, ws, cust))["id"],
        issue_date=str(today - timedelta(days=10)),
    )
    newer = await invoice(client, ws, (await sales_order(client, ws, cust))["id"])
    p = await payment(client, ws, "500.00", payer_party_id=cust, bank_reference="FT-SYN-82B")
    key = f"payment_advice_unmatched:{p['id']}"
    assert key in {i["key"] for i in (await steps(client, ws, str(older["id"])))["items"]}
    assert key not in {i["key"] for i in (await steps(client, ws, str(newer["id"])))["items"]}


LEGACY_AT = (datetime(2026, 12, 28, 12, 0, tzinfo=UTC), datetime(2027, 1, 1, 12, 0, tzinfo=UTC))


async def fire_legacy(ws: Workspace, at: datetime) -> None:
    """Fire only the legacy collection timers (as `tests/integration/payments/test_collections`)."""
    registry = TimerHandlerRegistry()
    registry.register(PaymentTimerKind.INVOICE_COLLECTION.value, handle_invoice_collection)
    with clock.frozen_at(at):
        await TimerDispatchService(ws.sessions, registry).fire_due(system(ws), now=at)


async def legacy_reminders(ws: Workspace, inv: str) -> list[Approval]:
    async with tenant_session(system(ws), ws.sessions) as s:
        stmt = select(Approval).where(
            Approval.automation == "collections",
            Approval.action_type == "send_payment_reminder",
            Approval.subject_id == uuid.UUID(inv),
        )
        return list((await s.execute(stmt)).scalars())


async def overdue_events(ws: Workspace, inv: str) -> int:
    async with tenant_session(system(ws), ws.sessions) as s:
        stmt = select(func.count()).where(
            DomainEvent.type == "invoice.overdue", DomainEvent.subject_id == uuid.UUID(inv)
        )
        return int((await s.execute(stmt)).scalar_one())


async def test_legacy_collection_timer_defers_to_an_active_desk_case(
    client: httpx.AsyncClient, ws: Workspace, col_runtime: DeskRuntime
) -> None:
    with clock.frozen_at(PAYMENTS_NOW):
        rec = await receivable(client, ws)
    iid = str(rec.invoice["id"])
    case_id = await opened(ws, iid)
    for at in LEGACY_AT:
        await fire_legacy(ws, at)
    # The timer still flags the invoice overdue, but drafts no reminder: the desk does.
    assert await legacy_reminders(ws, iid) == []
    assert await overdue_events(ws, iid) >= 1
    with clock.frozen_at(LEGACY_AT[1]):
        outcome = await col_runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    results = {str(r["item_key"]): r["outcome"] for r in outcome.results}
    assert results["invoice_overdue:1_30"] == "proposed"
    [reminder] = [
        a for a in await case_approvals(ws, case_id) if a.action_type == "send_payment_reminder"
    ]
    assert reminder.automation == "collections_desk"
    # The manual twin is unchanged: a person can still ask for a reminder by hand.
    with clock.frozen_at(LEGACY_AT[1]):
        r = await client.post(f"{INVOICES}/{iid}/reminders", headers=ws.headers())
    assert r.status_code in (200, 201), r.text


async def test_legacy_collection_timer_unchanged_with_the_desk_off(
    client: httpx.AsyncClient, ws: Workspace, collections: CollectionsDesk
) -> None:
    with clock.frozen_at(PAYMENTS_NOW):
        rec = await receivable(client, ws)
    iid = str(rec.invoice["id"])
    assert await case_on(ws, iid) is not None
    await turn_off(ws.sessions, ws.tenant_id, AIFeature.COLLECTIONS_DESK)
    for at in LEGACY_AT:
        await fire_legacy(ws, at)
    assert len(await legacy_reminders(ws, iid)) == 2
    assert await overdue_events(ws, iid) >= 1
