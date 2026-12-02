"""The desk runtime with AI on (ADR 0211, plan AG1.1 "AI on"), on the real database.

A scripted selector drives the probe desk; every write goes through the gates: `AIGateway` to
`ShipmentCoordinator` at the snapshot's versions, `ApprovalService.propose` for anything else.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.desks.runner import DeskTurnRunner
from app.ai.desks.runtime import DeskRuntime
from app.ai.desks.selection import ModelDeskSelector, SelectionRequest, SelectionResult
from app.ai.router.router import ModelRouter
from app.clients.llm.base import LLMRequest, ProviderUnavailableError, StructuredResponse
from app.clients.llm.fake import FakeLLMProvider
from app.clients.locks.fake import MemoryLockStore
from app.clients.queue.fake import FakeTaskQueue
from app.core import clock
from app.core.desk_constants import (
    DESK_TURN_TASK,
    CandidateOutcome,
    DeskCaseStatus,
    Provenance,
    SelectionSource,
    TurnStatus,
    TurnTrigger,
)
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.repositories.desk import DeskRepositories
from app.schemas.shipment import ShipmentUpdate
from app.services.ai_gateway import AIActor, AIGateway, CommandNotAllowedError, VersionBook
from app.services.shipments.proposals import DetailsUpdated, TaskAdded
from app.services.timer_handlers import TimerHandlerRegistry
from tests.desk_support import (
    PROBE_TASK,
    ProbeDesk,
    ask_and_wait,
    choose,
    choose_ids,
    command,
    one_task,
    set_etd,
)
from tests.integration.conftest import Workspace
from tests.integration.desks.support import (
    ai_tasks,
    case_of,
    fire_wakes,
    run_enqueued,
    system,
    turns_of,
    wakes,
)
from tests.integration.shipments.helpers import apply, create_shipment

API = "/api/v1"


async def version_of(ws: Workspace, shipment_id: uuid.UUID) -> int:
    async with tenant_session(system(ws), ws.sessions) as s:
        return int(
            (
                await s.execute(
                    text("SELECT version FROM shipments WHERE id = :id"), {"id": shipment_id}
                )
            ).scalar_one()
        )


async def opened(ws: Workspace) -> tuple[uuid.UUID, uuid.UUID]:
    """A synthetic shipment; creating it opens the probe desk's case."""
    shipment = await create_shipment(ws)
    case = await case_of(ws, shipment.id)
    assert case is not None
    return shipment.id, case.id


# ---------------------------------------------------------------- five wakes


async def test_a_scripted_selector_drives_five_wakes_with_consecutive_versions(
    ws: Workspace,
    runner: DeskTurnRunner,
    queue: FakeTaskQueue,
    timers: TimerHandlerRegistry,
    fake_llm: FakeLLMProvider,
) -> None:
    shipment_id, case_id = await opened(ws)
    assert len(await wakes(ws, case_id)) == 1  # the first look, after the coalescing window
    fake_llm.push(PROBE_TASK, *[choose("plan A") for _ in range(5)])
    at = clock.now()
    for n in range(1, 6):
        before = await version_of(ws, shipment_id)
        at += timedelta(hours=2)  # past the item's deadline: its planned wake is due
        report = await fire_wakes(ws, timers, at=at)
        assert report.fired == 1, n
        outcomes = await run_enqueued(queue, runner)
        assert [o.status for o in outcomes] == [TurnStatus.COMPLETED], n
        assert outcomes[0].selection_source is SelectionSource.MODEL
        # The turn's TaskAdded went through the coordinator: exactly one version step.
        assert await version_of(ws, shipment_id) == before + 1
    tasks = await ai_tasks(ws, shipment_id)
    assert [t.title for t in tasks] == [f"Step {n}: plan A" for n in range(1, 6)]
    assert all(t.dedupe_key and t.dedupe_key.startswith(f"desk:{case_id}:") for t in tasks)
    assert len(fake_llm.calls) == 5

    turns = await turns_of(ws, case_id)
    assert [t.seq for t in turns] == [1, 2, 3, 4, 5]
    assert {t.status for t in turns} == {"completed"}
    assert [t.trigger for t in turns] == ["opened", "timer", "timer", "timer", "timer"]
    for turn, task in zip(turns, tasks, strict=True):
        assert turn.ai_run_id is not None
        assert turn.cost_usd > 0
        assert turn.selection_source == "model"
        assert turn.snapshot_hash is not None
        [result] = turn.results
        assert result["outcome"] == CandidateOutcome.DONE.value
        assert result["ref"] == str(task.id)
        assert turn.selection is not None
        assert turn.selection["note"] == "Plan chosen by the scripted selector."
    # Each turn read the version the previous turn left.
    versions = [t.record_versions[0]["version"] for t in turns]
    assert versions == list(range(versions[0], versions[0] + 5))

    async with tenant_session(system(ws), ws.sessions) as s:
        case = await DeskRepositories.on(s).cases.get(case_id)
        assert case is not None
        assert case.turn_count == 5
        assert case.last_turn_status == "completed"
        audit = list(
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.subject_id == shipment_id, AuditLog.actor_type == "ai"
                    )
                )
            ).scalars()
        )
        assert len(audit) == 5
        assert all(a.request_id and a.request_id.startswith("ai:logistics_desk:") for a in audit)
        events = list(
            (
                await s.execute(
                    select(DomainEvent).where(
                        DomainEvent.type == "desk.turn.completed", DomainEvent.subject_id == case_id
                    )
                )
            ).scalars()
        )
        assert len(events) == 5
    # The desk's own writes never woke its own case: only the planned wake is pending.
    assert len(await wakes(ws, case_id)) == 1


async def test_no_model_is_called_when_each_item_has_one_candidate(
    ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk, fake_llm: FakeLLMProvider
) -> None:
    probe.plan = one_task()
    shipment_id, case_id = await opened(ws)
    outcome = await runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert outcome.status is TurnStatus.COMPLETED
    assert outcome.selection_source is SelectionSource.DEFAULT
    assert fake_llm.calls == []
    assert [t.title for t in await ai_tasks(ws, shipment_id)] == ["Check the booking"]
    # Running the same plan again adds nothing (the task's dedupe key carries the candidate).
    again = await runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert again.status is TurnStatus.COMPLETED
    assert len(await ai_tasks(ws, shipment_id)) == 1


# ---------------------------------------------------------------- apply_record_change

ETD = clock.now().replace(microsecond=0) + timedelta(days=10)


async def proposed_change(
    ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk
) -> tuple[uuid.UUID, uuid.UUID, str]:
    probe.plan = set_etd(ETD)
    shipment_id, case_id = await opened(ws)
    outcome = await runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert outcome.status is TurnStatus.COMPLETED
    [result] = outcome.results
    assert result["outcome"] == CandidateOutcome.PROPOSED.value
    assert result["detail"] == "require_approval"
    approval_id = str(result["ref"])
    return shipment_id, case_id, approval_id


async def test_a_record_change_approved_by_a_person_updates_etd(
    client: httpx.AsyncClient,
    ws: Workspace,
    runtime: DeskRuntime,
    probe: ProbeDesk,
    fake_llm: FakeLLMProvider,
) -> None:
    shipment_id, case_id, approval_id = await proposed_change(ws, runtime, probe)
    assert fake_llm.calls == []  # one candidate: default order
    r = await client.get(f"{API}/approvals/{approval_id}", headers=ws.headers())
    assert r.status_code == 200, r.text
    approval = r.json()
    assert approval["action_type"] == "apply_record_change"
    assert approval["automation"] == "live_tracking"
    assert approval["status"] == "pending"
    assert approval["route_reason"] == "never_automatic"
    assert approval["desk_case_id"] == str(case_id)
    assert approval["desk_turn_id"] is not None
    assert approval["payload"]["record"]["expected_version"] == await version_of(ws, shipment_id)
    r = await client.post(f"{API}/approvals/{approval_id}/approve", json={}, headers=ws.headers())
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved"
    shipment = (await client.get(f"{API}/shipments/{shipment_id}", headers=ws.headers())).json()
    assert shipment["etd"].startswith(ETD.date().isoformat())
    # Applied by the person who approved it, through the coordinator.
    async with tenant_session(system(ws), ws.sessions) as s:
        rows = list(
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.subject_id == shipment_id, AuditLog.actor_type == "human"
                    )
                )
            ).scalars()
        )
        assert any("etd" in (a.changes or {}) for a in rows)


async def test_a_stale_record_change_is_a_409_and_stays_pending(
    client: httpx.AsyncClient, ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk
) -> None:
    shipment_id, _, approval_id = await proposed_change(ws, runtime, probe)
    await apply(
        ws, shipment_id, DetailsUpdated(changes=ShipmentUpdate(notes="Changed by a person"))
    )
    r = await client.post(f"{API}/approvals/{approval_id}/approve", json={}, headers=ws.headers())
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == "record_changed", r.text
    assert (await client.get(f"{API}/approvals/{approval_id}", headers=ws.headers())).json()[
        "status"
    ] == "pending"
    shipment = (await client.get(f"{API}/shipments/{shipment_id}", headers=ws.headers())).json()
    assert shipment["etd"] is None
    r = await client.post(
        f"{API}/approvals/{approval_id}/reject", json={"reason": "Stale"}, headers=ws.headers()
    )
    assert r.status_code == 200, r.text


async def test_a_member_who_cant_change_shipments_cant_apply_a_record_change(
    client: httpx.AsyncClient, ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk
) -> None:
    from app.core.constants import Role

    _, _, approval_id = await proposed_change(ws, runtime, probe)
    finance = await ws.add_member(Role.FINANCE)
    r = await client.post(f"{API}/approvals/{approval_id}/approve", json={}, headers=finance)
    assert r.status_code == 403, r.text


async def test_a_change_triggered_by_outside_content_is_flagged_for_a_person(
    client: httpx.AsyncClient, ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk
) -> None:
    probe.plan = set_etd(ETD, provenance=Provenance.AI_UNTRUSTED_INPUT)
    _, case_id = await opened(ws)
    outcome = await runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    approval = (
        await client.get(f"{API}/approvals/{outcome.results[0]['ref']}", headers=ws.headers())
    ).json()
    assert "untrusted_context" in approval["risk_flags"]


# ---------------------------------------------------------------- stale turn, re-plan


class PersonEditsDuringSelection:
    """A selector during whose call a person PATCHes the shipment over HTTP (while the model
    "thinks", with no transaction of the turn open)."""

    def __init__(
        self,
        inner: ModelDeskSelector,
        client: httpx.AsyncClient,
        ws: Workspace,
        shipment_id: uuid.UUID,
    ) -> None:
        self._inner = inner
        self._client = client
        self._ws = ws
        self._shipment_id = shipment_id
        self.edits = 0

    def ceiling_usd(self, desk: object) -> Decimal | None:
        return self._inner.ceiling_usd(desk)  # type: ignore[arg-type]

    async def select(self, ctx: TenantContext, request: SelectionRequest) -> SelectionResult:
        if self.edits == 0:
            self.edits += 1
            url = f"{API}/shipments/{self._shipment_id}"
            version = (await self._client.get(url, headers=self._ws.headers())).json()["version"]
            r = await self._client.patch(
                url,
                json={"notes": "A person edited this"},
                headers={**self._ws.headers(), "If-Match": f'W/"{version}"'},
            )
            assert r.status_code == 200, r.text
        return await self._inner.select(ctx, request)


async def test_a_concurrent_edit_makes_the_turn_stale_and_the_replan_succeeds(
    client: httpx.AsyncClient,
    ws: Workspace,
    router: ModelRouter,
    queue: FakeTaskQueue,
    fake_llm: FakeLLMProvider,
    probe: ProbeDesk,
    registered: ProbeDesk,
) -> None:
    from app.ai.desks.registry import desks

    shipment_id, case_id = await opened(ws)
    selector = PersonEditsDuringSelection(ModelDeskSelector(router), client, ws, shipment_id)
    runtime = DeskRuntime(
        ws.sessions,
        registry=desks,
        selector=selector,
        queue=queue,  # type: ignore[arg-type]
    )
    fake_llm.push(PROBE_TASK, choose("plan A"), choose("plan A"))
    start = await version_of(ws, shipment_id)
    outcomes = await DeskTurnRunner(runtime, MemoryLockStore()).run(
        system(ws), case_id, trigger=TurnTrigger.TIMER
    )
    assert [o.status for o in outcomes] == [TurnStatus.STALE, TurnStatus.COMPLETED]
    assert outcomes[0].replan
    stale, replanned = await turns_of(ws, case_id)
    assert (stale.status, stale.status_reason) == ("stale", "stale_record")
    assert replanned.trigger == "replan"
    assert replanned.trigger_ref == {"replans": str(stale.id)}
    # The person's edit, then the desk's task at the new version; nothing from the stale turn.
    assert await version_of(ws, shipment_id) == start + 2
    assert [t.title for t in await ai_tasks(ws, shipment_id)] == ["Step 1: plan A"]
    assert stale.record_versions[0]["version"] == start
    assert replanned.record_versions[0]["version"] == start + 1


# ---------------------------------------------------------------- refusals


async def test_a_command_not_on_the_allow_list_is_refused_with_403_and_audited(
    ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk
) -> None:
    probe.plan = command("shipment.transition")
    shipment_id, case_id = await opened(ws)
    before = await version_of(ws, shipment_id)
    outcome = await runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert outcome.status is TurnStatus.COMPLETED
    [result] = outcome.results
    assert result["outcome"] == CandidateOutcome.REFUSED.value
    assert result["detail"] == "ai_command_not_allowed"
    assert await version_of(ws, shipment_id) == before
    async with tenant_session(system(ws), ws.sessions) as s:
        refusals = list(
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.subject_type == "ai_command", AuditLog.subject_id == case_id
                    )
                )
            ).scalars()
        )
    assert len(refusals) == 1
    assert refusals[0].summary == "ai:logistics_desk was refused: shipment.transition"


async def test_a_registered_command_off_the_desks_list_is_refused(
    ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk
) -> None:
    probe.commands = frozenset({"shipment.task_add"})
    probe.plan = command("shipment.risk_refresh")
    _, case_id = await opened(ws)
    outcome = await runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert outcome.results[0]["outcome"] == CandidateOutcome.REFUSED.value


async def test_the_gateway_refuses_directly_with_403_and_keeps_the_audit_row(ws: Workspace) -> None:
    shipment = await create_shipment(ws)
    actor = AIActor(desk=ProbeDesk.key, case_id=uuid.uuid4(), turn_id=uuid.uuid4())
    async with tenant_session(system(ws), ws.sessions) as s:
        gateway = AIGateway(ws.tenant_id, s)
        with pytest.raises(CommandNotAllowedError) as caught:
            await gateway.submit(
                actor,
                "shipments.delete",
                {"shipment_id": str(shipment.id)},
                versions=VersionBook([("shipment", shipment.id, shipment.version)]),
                allowed=None,
            )
    assert caught.value.http_status == 403
    assert caught.value.details is not None
    assert caught.value.details["code"] == "ai_command_not_allowed"
    async with tenant_session(system(ws), ws.sessions) as s:
        rows = (
            await s.execute(select(AuditLog).where(AuditLog.subject_id == actor.case_id))
        ).scalars()
        assert [r.action for r in rows] == ["reject"]


async def test_a_desk_may_update_only_the_tasks_its_case_created(
    ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk
) -> None:
    shipment_id, case_id = await opened(ws)
    person_task = await apply(
        ws,
        shipment_id,
        TaskAdded(task={"title": "A person's own task"}),  # type: ignore[arg-type]
    )
    probe.plan = command(
        "shipment.task_update",
        {
            "shipment_id": str(shipment_id),
            "task_id": str(person_task.subject_id),
            "changes": {"status": "done"},
        },
    )
    outcome = await runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert outcome.results[0]["outcome"] == CandidateOutcome.REFUSED.value


async def test_an_unknown_candidate_id_needs_review_and_nothing_runs(
    ws: Workspace, runtime: DeskRuntime, fake_llm: FakeLLMProvider
) -> None:
    fake_llm.push(PROBE_TASK, choose_ids(["step_1:submit_command:000000000000"]))
    shipment_id, case_id = await opened(ws)
    before = await version_of(ws, shipment_id)
    outcome = await runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert (outcome.status, outcome.reason) == (TurnStatus.NEEDS_REVIEW, "unknown_candidate")
    assert outcome.results == ()
    assert await ai_tasks(ws, shipment_id) == []
    assert await version_of(ws, shipment_id) == before
    [turn] = await turns_of(ws, case_id)
    assert turn.status == "needs_review"
    assert turn.ai_run_id is not None  # the run is kept for a person to look at


async def test_two_candidates_for_one_item_need_review(
    ws: Workspace, runtime: DeskRuntime, fake_llm: FakeLLMProvider
) -> None:
    fake_llm.push(PROBE_TASK, choose("Add the step 1 task"))  # both plan A and plan B
    shipment_id, case_id = await opened(ws)
    outcome = await runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert (outcome.status, outcome.reason) == (TurnStatus.NEEDS_REVIEW, "two_for_one_item")
    assert await ai_tasks(ws, shipment_id) == []


# ---------------------------------------------------------------- no transaction during the call


class ProbingProvider(FakeLLMProvider):
    """Counts this database's sessions sitting inside a transaction when the model is called."""

    def __init__(self, engine: AsyncEngine) -> None:
        super().__init__(provider_name="anthropic")
        self._engine = engine
        self.open_transactions: list[int] = []

    async def complete_structured(self, request: LLMRequest, output_type):  # type: ignore[no-untyped-def,override]
        async with self._engine.connect() as conn:
            count = (
                await conn.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
                        " AND state LIKE 'idle in transaction%' AND pid <> pg_backend_pid()"
                    )
                )
            ).scalar_one()
        self.open_transactions.append(int(count))
        result: StructuredResponse[object] = await super().complete_structured(request, output_type)
        return result


async def test_no_transaction_is_open_during_the_selector_call(
    ws: Workspace,
    app_engine: AsyncEngine,
    queue: FakeTaskQueue,
    registered: ProbeDesk,
) -> None:
    from contextlib import AbstractAsyncContextManager

    from app.ai.desks.registry import desks
    from app.repositories.ai_run import AIRunRepositories, ai_run_repositories
    from app.services.ai_run_service import AIRunService
    from tests.desk_support import probe_router

    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, ws.sessions)

    provider = ProbingProvider(app_engine)
    provider.push(PROBE_TASK, choose("plan A"))
    recorder = AIRunService(scope)
    runtime = DeskRuntime(
        ws.sessions,
        registry=desks,
        selector=ModelDeskSelector(probe_router(provider, recorder, features=recorder)),
        queue=queue,
    )
    shipment_id, case_id = await opened(ws)
    outcome = await runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert outcome.status is TurnStatus.COMPLETED
    assert provider.open_transactions == [0]
    assert len(await ai_tasks(ws, shipment_id)) == 1


# ---------------------------------------------------------------- caps, budgets, deferral


async def test_over_budget_the_desk_works_in_default_order_without_a_model(
    ws: Workspace, runtime: DeskRuntime, fake_llm: FakeLLMProvider
) -> None:
    shipment_id, case_id = await opened(ws)
    async with tenant_session(system(ws), ws.sessions) as s:
        case = await DeskRepositories.on(s).cases.get(case_id)
        assert case is not None
        case.budget_usd_month = Decimal("0.0100")
    outcome = await runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert (outcome.status, outcome.reason) == (TurnStatus.COMPLETED, "over_budget")
    assert outcome.selection_source is SelectionSource.DEFAULT
    assert fake_llm.calls == []
    assert [t.title for t in await ai_tasks(ws, shipment_id)] == ["Step 1: plan A"]


async def test_providers_down_defer_the_turn_and_it_looks_again_later(
    ws: Workspace, runtime: DeskRuntime, fake_llm: FakeLLMProvider
) -> None:
    fake_llm.push(PROBE_TASK, ProviderUnavailableError("anthropic", "a-1", "overloaded"))
    shipment_id, case_id = await opened(ws)
    started = clock.now()
    outcome = await runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert outcome.status is TurnStatus.DEFERRED
    assert await ai_tasks(ws, shipment_id) == []
    [wake] = await wakes(ws, case_id)
    assert started + timedelta(seconds=30) < wake.due_at <= clock.now() + timedelta(seconds=90)


# ---------------------------------------------------------------- the other candidate kinds


async def test_ask_a_person_and_wait(
    ws: Workspace,
    runtime: DeskRuntime,
    probe: ProbeDesk,
    timers: TimerHandlerRegistry,
    queue: FakeTaskQueue,
) -> None:
    until = clock.now().replace(microsecond=0) + timedelta(hours=6)
    probe.plan = ask_and_wait(until)
    shipment_id, case_id = await opened(ws)
    # Spend the first look (asked for when the case opened); this test runs the turn itself.
    assert (await fire_wakes(ws, timers)).fired == 1
    queue.enqueued.clear()
    outcome = await runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert {r["item_key"]: r["outcome"] for r in outcome.results} == {
        "ask": "done",
        "later": "waiting",
    }
    [task] = await ai_tasks(ws, shipment_id)
    assert (task.title, task.assignee_type) == ("Confirm the vessel name", "human")
    # The wait (also the item's deadline) is the next look.
    assert [w.due_at for w in await wakes(ws, case_id)] == [until]


async def test_start_job_enqueues_after_commit_with_the_case(
    ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk, queue: FakeTaskQueue
) -> None:
    from app.ai.desks.candidates import OpenItem, start_job

    def plan(snapshot, now):  # type: ignore[no-untyped-def]
        item = OpenItem(key="reread", title="Read the BL draft again")
        return [item], [
            start_job(item, job="eximflow.probe.reread", label="Read it again"),
        ]

    probe.plan = plan
    probe.jobs = frozenset({"eximflow.probe.reread"})
    _, case_id = await opened(ws)
    queue.enqueued.clear()
    outcome = await runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert outcome.results[0]["outcome"] == "enqueued"
    [job] = queue.enqueued
    assert job.task == "eximflow.probe.reread"
    assert job.payload["desk_case_id"] == str(case_id)
    probe.jobs = frozenset()
    queue.enqueued.clear()
    refused = await runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert refused.results[0]["detail"] == "job_not_allowed"
    assert queue.enqueued == []


async def test_a_done_record_closes_its_case(
    ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk
) -> None:
    probe._done = lambda snapshot: True
    shipment_id, case_id = await opened(ws)
    outcome = await runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert outcome.status is TurnStatus.COMPLETED
    case = await case_of(ws, shipment_id)
    assert case is not None
    assert case.status == DeskCaseStatus.CLOSED.value
    assert await wakes(ws, case_id) == []
    after = await runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert (after.turn_id, after.reason) == (None, "closed")


async def test_a_desk_that_fails_to_plan_records_a_failed_turn(
    ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk
) -> None:
    def broken(snapshot, now):  # type: ignore[no-untyped-def]
        raise RuntimeError("bug in the rules")

    probe.plan = broken
    _, case_id = await opened(ws)
    outcome = await runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert (outcome.status, outcome.reason) == (TurnStatus.FAILED, "plan_failed")
    [turn] = await turns_of(ws, case_id)
    assert turn.status == "failed"


# ---------------------------------------------------------------- events wake cases


async def test_events_on_the_record_coalesce_into_one_wake(
    ws: Workspace, registered: ProbeDesk, timers: TimerHandlerRegistry, queue: FakeTaskQueue
) -> None:
    shipment_id, case_id = await opened(ws)
    [first] = await wakes(ws, case_id)
    for note in ("first edit", "second edit", "third edit"):
        await apply(ws, shipment_id, DetailsUpdated(changes=ShipmentUpdate(notes=note)))
    pending = await wakes(ws, case_id)
    assert len(pending) == 1
    assert pending[0].due_at <= first.due_at + timedelta(seconds=1)
    report = await fire_wakes(ws, timers)
    assert report.fired == 1
    [task] = queue.enqueued
    assert task.task == DESK_TURN_TASK
    assert task.payload["case_id"] == str(case_id)
    assert task.payload["trigger"] in ("opened", "event")


async def test_paused_cases_are_not_woken_and_take_no_turn(
    ws: Workspace,
    runtime: DeskRuntime,
    timers: TimerHandlerRegistry,
    queue: FakeTaskQueue,
) -> None:
    shipment_id, case_id = await opened(ws)
    async with tenant_session(system(ws), ws.sessions) as s:
        case = await DeskRepositories.on(s).cases.get(case_id)
        assert case is not None
        case.status, case.paused_at = DeskCaseStatus.PAUSED.value, clock.now()
    await fire_wakes(ws, timers)
    assert queue.enqueued == []
    await apply(ws, shipment_id, DetailsUpdated(changes=ShipmentUpdate(notes="edit")))
    assert await wakes(ws, case_id) == []
    outcome = await runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.PERSON)
    assert (outcome.turn_id, outcome.reason) == (None, "paused")


async def test_a_proposal_the_model_chose_points_at_the_selector_run(
    client: httpx.AsyncClient,
    ws: Workspace,
    runtime: DeskRuntime,
    probe: ProbeDesk,
    fake_llm: FakeLLMProvider,
) -> None:
    first, second = set_etd(ETD), set_etd(ETD + timedelta(days=1))

    def two_dates(snapshot, now):  # type: ignore[no-untyped-def]
        items, a = first(snapshot, now)
        _, b = second(snapshot, now)
        relabelled = b[0].model_copy(update={"label": "Propose the later ETD"})
        return items, [a[0], relabelled]

    probe.plan = two_dates
    fake_llm.push(PROBE_TASK, choose("later"))
    _, case_id = await opened(ws)
    outcome = await runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert outcome.selection_source is SelectionSource.MODEL
    [turn] = await turns_of(ws, case_id)
    approval = (
        await client.get(f"{API}/approvals/{outcome.results[0]['ref']}", headers=ws.headers())
    ).json()
    assert approval["ai_run_id"] == str(turn.ai_run_id)
    assert approval["desk_turn_id"] == str(turn.id)
