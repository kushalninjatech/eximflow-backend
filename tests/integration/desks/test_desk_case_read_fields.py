"""What the desk case screen reads without joining other endpoints (AI-03, AI-11; ADR 0451):
record references, turns today, who paused, each plan step's state, the finished steps and the
flat turn selections; batched (no N+1) and tenant-safe. Cases are driven through real turns of
the probe desk."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy import event, select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.desks.base import CaseRef, LinkSpec
from app.ai.desks.candidates import CandidateType, OpenItem
from app.ai.desks.runtime import DeskRuntime
from app.ai.desks.snapshot import Snapshot
from app.clients.llm.fake import FakeLLMProvider
from app.core import clock
from app.core.constants import MembershipStatus, Role
from app.core.desk_constants import MAX_TURNS_PER_DAY, TurnStatus, TurnTrigger
from app.db.session import tenant_session
from app.models.approval import Approval
from app.models.desk import DeskCase, DeskTurn
from app.models.membership import Membership
from app.models.task import Task
from tests.desk_support import (
    PROBE_TASK,
    ProbeDesk,
    ask_and_wait,
    choose,
    five_steps,
    one_task,
    set_etd,
)
from tests.integration.conftest import Workspace
from tests.integration.desks.support import ai_tasks, case_of, system, turns_of
from tests.integration.payments.support import receivable
from tests.integration.shipments.helpers import create_shipment

API = "/api/v1"
URL = f"{API}/desk-cases"
ETD = clock.now().replace(microsecond=0) + timedelta(days=10)


def when(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


async def new_case(ws: Workspace) -> tuple[uuid.UUID, str, uuid.UUID]:
    """A synthetic shipment (creating it opens the probe desk's case): id, ref, case id."""
    shipment = await create_shipment(ws)
    case = await case_of(ws, shipment.id)
    assert case is not None
    return shipment.id, shipment.ref, case.id


async def turn(ws: Workspace, runtime: DeskRuntime, case_id: uuid.UUID) -> None:
    outcome = await runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert outcome.status is not None


async def read(client: httpx.AsyncClient, ws: Workspace, case_id: uuid.UUID) -> dict[str, Any]:
    r = await client.get(f"{URL}/{case_id}", headers=ws.headers())
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def by_key(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {i["key"]: i for i in items}


async def add_turns(ws: Workspace, case_id: uuid.UUID, *rows: tuple[datetime, TurnStatus]) -> None:
    async with tenant_session(system(ws), ws.sessions) as s:
        for n, (at, status) in enumerate(rows):
            s.add(
                DeskTurn(
                    id=uuid.uuid4(),
                    created_at=at,
                    tenant_id=ws.tenant_id,
                    case_id=case_id,
                    desk="logistics",
                    seq=100 + n,
                    trigger="timer",
                    status=status.value,
                    started_at=at,
                    finished_at=at,
                    cost_usd=Decimal(0),
                )
            )


# ---------------------------------------------------------------- AC1 record references


async def test_case_reads_record_refs_and_hides_unreadable_kinds(
    client: httpx.AsyncClient, ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk
) -> None:
    owed = await receivable(client, ws)
    so_id, invoice_id = uuid.UUID(owed.so["id"]), uuid.UUID(owed.invoice["id"])
    missing_so, unknown = uuid.uuid4(), uuid.uuid4()

    def links(case: CaseRef) -> list[LinkSpec]:
        return [
            LinkSpec("sales_order", so_id),
            LinkSpec("invoice", invoice_id),
            LinkSpec("sales_order", missing_so),
            LinkSpec("widget_record", unknown),
        ]

    probe._links = links
    probe.plan = one_task()
    shipment_id, shipment_ref, case_id = await new_case(ws)
    await turn(ws, runtime, case_id)
    case = await read(client, ws, case_id)
    assert (case["subject_ref"], case["subject_label"]) == (shipment_ref, None)
    seen = {(link["subject_type"], link["subject_id"]): link for link in case["links"]}
    assert len(seen) == 5
    assert (seen[("shipment", str(shipment_id))]["ref"], seen[("shipment", str(shipment_id))]["label"]) == (shipment_ref, None)  # fmt: skip
    so_link = seen[("sales_order", str(so_id))]
    assert (so_link["ref"], so_link["label"], so_link["role"]) == (
        owed.so["ref"],
        owed.so["pi_number"],
        "linked",
    )
    assert owed.so["pi_number"]
    assert seen[("invoice", str(invoice_id))]["ref"] == owed.invoice["ref"]
    # A record that isn't there, or a kind the registry doesn't know: listed, no reference.
    for key in (("sales_order", str(missing_so)), ("widget_record", str(unknown))):
        assert (seen[key]["ref"], seen[key]["label"]) == (None, None)

    # Operations can read shipments and orders but not invoices (finance:read).
    ops = await ws.add_member(Role.OPERATIONS)
    for r in (
        await client.get(f"{URL}/{case_id}", headers=ops),
        await client.get(URL, params={"subject_id": str(shipment_id)}, headers=ops),
    ):
        assert r.status_code == 200, r.text
        body = r.json()
        as_ops = body["items"][0] if "items" in body else body
        assert as_ops["subject_ref"] == shipment_ref
        links_ops = {(x["subject_type"], x["subject_id"]): x for x in as_ops["links"]}
        assert len(links_ops) == 5
        hidden = links_ops[("invoice", str(invoice_id))]
        assert (hidden["ref"], hidden["label"], hidden["role"]) == (None, None, "linked")
        assert links_ops[("sales_order", str(so_id))]["ref"] == owed.so["ref"]


# ---------------------------------------------------------------- AC2 turns today, who paused


async def test_turns_today_and_who_paused(
    client: httpx.AsyncClient, ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk
) -> None:
    _, _, case_id = await new_case(ws)
    today = clock.now().replace(hour=0, minute=0, second=0, microsecond=0)
    await add_turns(
        ws,
        case_id,
        (today + timedelta(seconds=1), TurnStatus.COMPLETED),
        (today + timedelta(seconds=2), TurnStatus.FAILED),
        (today + timedelta(seconds=3), TurnStatus.NEEDS_REVIEW),
        (today + timedelta(seconds=4), TurnStatus.SKIPPED),
        (today - timedelta(hours=1), TurnStatus.COMPLETED),
        (today - timedelta(hours=20), TurnStatus.COMPLETED),
    )
    case = await read(client, ws, case_id)
    assert (case["turns_today"], case["turns_per_day"]) == (3, MAX_TURNS_PER_DAY)
    assert case["turns_per_day"] == 12
    assert (case["paused_by"], case["paused_by_name"]) == (None, None)

    priya = await ws.add_member(Role.OPERATIONS, name="Priya Shah")
    r = await client.post(f"{URL}/{case_id}/pause", json={}, headers=priya)
    assert r.status_code == 200, r.text
    assert r.json()["paused_by_name"] == "Priya Shah"
    paused = await read(client, ws, case_id)
    assert paused["paused_by_name"] == "Priya Shah"
    listed = (await client.get(URL, headers=ws.headers())).json()["items"]
    assert [c["paused_by_name"] for c in listed] == ["Priya Shah"]
    # No longer an active member: no name (the id stays).
    async with tenant_session(system(ws), ws.sessions) as s:
        await s.execute(
            update(Membership)
            .where(Membership.user_id == uuid.UUID(paused["paused_by"]))
            .values(status=MembershipStatus.DISABLED.value)
        )
    gone = await read(client, ws, case_id)
    assert (gone["paused_by"], gone["paused_by_name"]) == (paused["paused_by"], None)


# ---------------------------------------------------------------- AC3 waiting for you


async def test_items_waiting_on_a_person(
    client: httpx.AsyncClient, ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk
) -> None:
    probe.plan = set_etd(ETD)
    _, _, proposing = await new_case(ws)
    await turn(ws, runtime, proposing)
    [etd] = (await read(client, ws, proposing))["open_items"]
    [result] = (await turns_of(ws, proposing))[-1].results
    assert etd["key"] == "etd"
    assert (etd["state"], etd["state_label"]) == ("waiting_for_you", "Waiting for you")
    assert (etd["approval_id"], etd["task_id"]) == (result["ref"], None)
    assert (etd["proposed_by_desk"], etd["decided_by_name"]) == (True, None)
    assert (etd["scheduled_for"], etd["done_at"]) == (None, None)
    assert etd["next_action"]["kind"] == "propose_approval"
    assert etd["next_action"]["label"] == "Propose the ETD"
    approval = (await client.get(f"{API}/approvals/{result['ref']}", headers=ws.headers())).json()
    assert (approval["status"], approval["route"]) == ("pending", "require_approval")

    probe.plan = one_task()
    shipment_id, _, asking = await new_case(ws)
    await turn(ws, runtime, asking)
    [task] = await ai_tasks(ws, shipment_id)
    [booking] = (await read(client, ws, asking))["open_items"]
    assert (booking["state"], booking["state_label"]) == ("waiting_for_you", "Waiting for you")
    assert (booking["task_id"], booking["approval_id"]) == (str(task.id), None)
    assert booking["proposed_by_desk"] is True
    # The person does it: the item is no longer waiting for them.
    async with tenant_session(system(ws), ws.sessions) as s:
        await s.execute(update(Task).where(Task.id == task.id).values(status="done"))
    [booking] = (await read(client, ws, asking))["open_items"]
    assert booking["state"] == "in_progress"  # the command ran ("done") on the newest turn
    assert booking["task_id"] == str(task.id)


# ---------------------------------------------------------------- AC4 scheduled


async def test_a_wait_until_tomorrow_is_scheduled(
    client: httpx.AsyncClient, ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk
) -> None:
    tomorrow = clock.now().replace(microsecond=0) + timedelta(days=1)
    probe.plan = ask_and_wait(tomorrow)
    shipment_id, _, case_id = await new_case(ws)
    await turn(ws, runtime, case_id)
    [task] = await ai_tasks(ws, shipment_id)
    items = by_key((await read(client, ws, case_id))["open_items"])
    later = items["later"]
    assert (later["state"], later["state_label"]) == ("scheduled", "Scheduled")
    assert when(later["scheduled_for"]) == tomorrow
    assert later["next_action"]["kind"] == "wait"
    assert later["next_action"]["label"] == "Wait for the carrier"
    assert (later["approval_id"], later["task_id"], later["proposed_by_desk"]) == (
        None,
        None,
        False,
    )
    ask = items["ask"]
    assert (ask["state"], ask["task_id"], ask["scheduled_for"]) == (
        "waiting_for_you",
        str(task.id),
        None,
    )
    assert ask["next_action"]["kind"] == "ask_person"
    # A skipped newest turn: the state still comes from the newest completed one.
    await add_turns(ws, case_id, (clock.now() + timedelta(seconds=1), TurnStatus.SKIPPED))
    assert by_key((await read(client, ws, case_id))["open_items"])["later"]["state"] == "scheduled"


# ---------------------------------------------------------------- AC5 done steps


async def test_a_finished_step_moves_to_done_with_who_approved(
    client: httpx.AsyncClient, ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk
) -> None:
    probe.plan = set_etd(ETD)
    _, _, case_id = await new_case(ws)
    await turn(ws, runtime, case_id)
    [etd] = (await read(client, ws, case_id))["open_items"]
    assert (await read(client, ws, case_id))["done_items"] == []
    approval_id = etd["approval_id"]
    r = await client.post(f"{API}/approvals/{approval_id}/approve", json={}, headers=ws.headers())
    assert r.status_code == 200, r.text
    # Approved, not yet re-planned: under way.
    assert (await read(client, ws, case_id))["open_items"][0]["state"] == "in_progress"

    # The next turn's plan no longer has the step (the ETD is set): it is done.
    await turn(ws, runtime, case_id)
    finishing = (await turns_of(ws, case_id))[-1]
    case = await read(client, ws, case_id)
    assert case["open_items"] == []
    [done] = case["done_items"]
    assert done["key"] == "etd"
    assert (done["state"], done["state_label"]) == ("done", "Done")
    assert when(done["done_at"]) == finishing.finished_at
    assert (done["approval_id"], done["proposed_by_desk"]) == (approval_id, True)
    assert done["decided_by_name"] == "Synthetic Owner"
    assert (done["next_action"], done["scheduled_for"]) == (None, None)
    assert done["title"] == "ETD from the booking confirmation"
    async with tenant_session(system(ws), ws.sessions) as s:
        row = await s.get(DeskCase, case_id)
        assert row is not None
        assert row.done_items[0]["done_turn_id"] == str(finishing.id)
    before = case

    # A failed turn and the daily cap change neither list.
    def broken(snapshot: object, now: object) -> Any:
        raise RuntimeError("synthetic desk bug")

    probe.plan = broken
    outcome = await runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert outcome.status is TurnStatus.FAILED
    after_failure = await read(client, ws, case_id)
    assert (after_failure["open_items"], after_failure["done_items"]) == (
        before["open_items"],
        before["done_items"],
    )
    probe.plan = set_etd(ETD + timedelta(days=1))  # would plan the step again
    now = clock.now()
    await add_turns(ws, case_id, *[(now, TurnStatus.COMPLETED)] * MAX_TURNS_PER_DAY)
    outcome = await runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert (outcome.status, outcome.reason) == (TurnStatus.SKIPPED, "daily_cap")
    capped = await read(client, ws, case_id)
    assert (capped["open_items"], capped["done_items"]) == (
        before["open_items"],
        before["done_items"],
    )


async def test_a_step_that_comes_back_leaves_done(
    client: httpx.AsyncClient, ws: Workspace, runtime: DeskRuntime, probe: ProbeDesk
) -> None:
    probe.plan = ask_and_wait(clock.now() + timedelta(days=1))
    _, _, case_id = await new_case(ws)
    await turn(ws, runtime, case_id)

    def booking_only(
        snapshot: Snapshot, now: datetime
    ) -> tuple[list[OpenItem], list[CandidateType]]:
        return [OpenItem(key="booking", title="Booking to check")], []

    probe.plan = booking_only  # "ask" and "later" leave the plan; "booking" is new
    await turn(ws, runtime, case_id)
    case = await read(client, ws, case_id)
    assert [i["key"] for i in case["open_items"]] == ["booking"]
    assert sorted(d["key"] for d in case["done_items"]) == ["ask", "later"]
    assert all(d["state"] == "done" for d in case["done_items"])
    probe.plan = ask_and_wait(clock.now() + timedelta(days=2))  # they come back
    await turn(ws, runtime, case_id)
    case = await read(client, ws, case_id)
    assert sorted(i["key"] for i in case["open_items"]) == ["ask", "later"]
    assert [d["key"] for d in case["done_items"]] == ["booking"]


# ---------------------------------------------------------------- AC6 turn selections


async def test_turns_list_flat_selections(
    client: httpx.AsyncClient,
    ws: Workspace,
    runtime: DeskRuntime,
    probe: ProbeDesk,
    fake_llm: FakeLLMProvider,
) -> None:
    tomorrow = clock.now().replace(microsecond=0) + timedelta(days=1)
    probe.plan = ask_and_wait(tomorrow)
    _, _, case_id = await new_case(ws)
    await turn(ws, runtime, case_id)
    [stored] = await turns_of(ws, case_id)
    r = await client.get(f"{URL}/{case_id}/turns", headers=ws.headers())
    assert r.status_code == 200, r.text
    [read_turn] = r.json()["items"]
    assert (read_turn["desk"], read_turn["items_count"], read_turn["used_model"]) == (
        "logistics",
        2,
        False,
    )
    selections = read_turn["selections"]
    # Stored order (the selection's, here default order: the step with a deadline first).
    assert [x["candidate_id"] for x in selections] == [
        x["candidate_id"] for x in (stored.selection or {})["selected"]
    ]
    picks = {x["item_key"]: x for x in selections}
    assert len(selections) == 2
    ask, later = picks["ask"], picks["later"]
    results = {res["item_key"]: res for res in stored.results}
    assert ask == {
        "candidate_id": results["ask"]["candidate_id"],
        "item_key": "ask",
        "kind": "ask_person",
        "label": "Ask a person",
        "reason_code": "default_order",
        "defer_until": None,
        "outcome": "done",
        "outcome_label": "Done",
        "approval_id": None,
        "task_id": results["ask"]["ref"],
    }
    assert ask["task_id"] is not None
    assert (later["kind"], later["outcome"], later["outcome_label"]) == (
        "wait",
        "waiting",
        "Waiting",
    )
    assert (later["approval_id"], later["task_id"], later["label"]) == (
        None,
        None,
        "Wait for the carrier",
    )
    # A proposal: the approval id.
    probe.plan = set_etd(ETD)
    _, _, proposing = await new_case(ws)
    await turn(ws, runtime, proposing)
    [proposal] = (await client.get(f"{URL}/{proposing}/turns", headers=ws.headers())).json()[
        "items"
    ]
    [chosen] = proposal["selections"]
    assert (chosen["kind"], chosen["outcome"]) == ("propose_approval", "proposed")
    assert chosen["approval_id"] == proposal["results"][0]["ref"]
    assert chosen["task_id"] is None
    # The selector chose: `used_model`.
    probe.plan = five_steps
    fake_llm.push(PROBE_TASK, choose("plan B"))
    _, _, choosing = await new_case(ws)
    await turn(ws, runtime, choosing)
    [modelled] = (await client.get(f"{URL}/{choosing}/turns", headers=ws.headers())).json()["items"]
    assert modelled["used_model"] is True
    [picked] = modelled["selections"]
    assert (picked["item_key"], picked["kind"], picked["reason_code"]) == (
        "step_1",
        "submit_command",
        "most_urgent",
    )
    assert picked["label"] == "Add the step 1 task, plan B"


# ---------------------------------------------------------------- AC7 no N+1


@contextmanager
def counting(engine: AsyncEngine) -> Iterator[list[str]]:
    statements: list[str] = []

    def record(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)


async def test_case_list_query_count_is_flat(
    client: httpx.AsyncClient,
    ws: Workspace,
    runtime: DeskRuntime,
    probe: ProbeDesk,
    api_engine: AsyncEngine,
) -> None:
    owed = await receivable(client, ws)
    so_id, invoice_id = uuid.UUID(owed.so["id"]), uuid.UUID(owed.invoice["id"])
    probe._links = lambda case: [
        LinkSpec("sales_order", so_id),
        LinkSpec("invoice", invoice_id),
    ]

    async def seed(n: int) -> None:
        for i in range(n):
            probe.plan = set_etd(ETD) if i % 3 == 0 else ask_and_wait(ETD) if i % 3 == 1 else one_task()  # fmt: skip
            _, _, case_id = await new_case(ws)
            await turn(ws, runtime, case_id)
            if i % 3 == 0:
                [etd] = (await read(client, ws, case_id))["open_items"]
                r = await client.post(
                    f"{API}/approvals/{etd['approval_id']}/approve", json={}, headers=ws.headers()
                )
                assert r.status_code == 200, r.text
                await turn(ws, runtime, case_id)  # the step moves to done
            if i == 1:
                r = await client.post(f"{URL}/{case_id}/pause", json={}, headers=ws.headers())
                assert r.status_code == 200, r.text

    async def listed() -> tuple[int, list[dict[str, Any]]]:
        await client.get(URL, headers=ws.headers())  # warm (auth caches)
        with counting(api_engine) as statements:
            r = await client.get(URL, params={"limit": 50}, headers=ws.headers())
        assert r.status_code == 200, r.text
        return len(statements), r.json()["items"]

    await seed(3)
    few, items = await listed()
    assert len(items) == 3
    await seed(9)
    many, items = await listed()
    assert len(items) == 12
    assert many == few
    # The page really carries everything that was batched.
    assert sum(1 for c in items if c["done_items"]) == 4
    assert sum(1 for c in items if c["paused_by_name"]) == 2
    assert all(c["subject_ref"] for c in items)
    assert all(
        {x["subject_type"]: x["ref"] for x in c["links"]}["invoice"] == owed.invoice["ref"]
        for c in items
    )
    states = {i["state"] for c in items for i in c["open_items"]}
    assert {"waiting_for_you", "scheduled"} <= states
    assert all(d["decided_by_name"] == "Synthetic Owner" for c in items for d in c["done_items"])


async def test_an_empty_page_runs_no_extra_queries(
    client: httpx.AsyncClient, ws: Workspace, api_engine: AsyncEngine
) -> None:
    await client.get(URL, headers=ws.headers())
    with counting(api_engine) as statements:
        r = await client.get(URL, headers=ws.headers())
    assert r.json()["items"] == []
    assert not any("desk_turns" in s or "approvals" in s or "tasks" in s for s in statements)


# ---------------------------------------------------------------- AC8 isolation


async def test_other_cases_and_workspaces_never_leak_into_items(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    runtime: DeskRuntime,
    probe: ProbeDesk,
) -> None:
    # Two cases in this workspace with the same item key, each with its own task.
    probe.plan = one_task()
    first_shipment, _, first = await new_case(ws)
    await turn(ws, runtime, first)
    second_shipment, _, second = await new_case(ws)
    await turn(ws, runtime, second)
    [first_task] = await ai_tasks(ws, first_shipment)
    [second_task] = await ai_tasks(ws, second_shipment)
    # A third case's approval, moved onto the first case but keyed to its own case.
    probe.plan = set_etd(ETD)
    _, _, third = await new_case(ws)
    await turn(ws, runtime, third)
    [moved] = (await turns_of(ws, third))[-1].results
    async with tenant_session(system(ws), ws.sessions) as s:
        await s.execute(
            update(Approval)
            .where(Approval.id == uuid.UUID(str(moved["ref"])))
            .values(
                desk_case_id=first,
                dedupe_key=f"desk:{third}:booking:propose_approval:aaaaaaaaaaaa",
            )
        )
    # Tenant B: a case of its own, an approval re-pointed at this workspace's case and item,
    # and a newer open task keyed to this workspace's case and item.
    probe.plan = set_etd(ETD)
    b_shipment = await create_shipment(other_ws)
    b_case = await case_of(other_ws, b_shipment.id)
    assert b_case is not None
    await runtime.run_turn(system(other_ws), b_case.id, trigger=TurnTrigger.TIMER)
    [b_result] = (await turns_of(other_ws, b_case.id))[-1].results
    async with tenant_session(system(other_ws), other_ws.sessions) as s:
        await s.execute(
            update(Approval)
            .where(Approval.id == uuid.UUID(str(b_result["ref"])))
            .values(
                desk_case_id=first,
                dedupe_key=f"desk:{first}:booking:propose_approval:bbbbbbbbbbbb",
                status="approved",
                decided_by=other_ws.owner_id,
            )
        )
        s.add(
            Task(
                tenant_id=other_ws.tenant_id,
                shipment_id=b_shipment.id,
                title="Synthetic task of another workspace",
                status="open",
                dedupe_key=f"desk:{first}:booking:ask_person:cccccccccccc",
                created_at=clock.now() + timedelta(hours=1),
            )
        )
    # This workspace: a decision and a pause recorded under tenant B's user.
    probe.plan = set_etd(ETD)
    _, _, decided = await new_case(ws)
    await turn(ws, runtime, decided)
    [decided_result] = (await turns_of(ws, decided))[-1].results
    async with tenant_session(system(ws), ws.sessions) as s:
        await s.execute(
            update(Approval)
            .where(Approval.id == uuid.UUID(str(decided_result["ref"])))
            .values(status="approved", decided_by=other_ws.owner_id, decided_at=clock.now())
        )
        await s.execute(
            update(DeskCase)
            .where(DeskCase.id == first)
            .values(status="paused", paused_at=clock.now(), paused_by=other_ws.owner_id)
        )

    [booking] = (await read(client, ws, first))["open_items"]
    assert (booking["task_id"], booking["approval_id"]) == (str(first_task.id), None)
    assert booking["state"] == "waiting_for_you"
    assert booking["decided_by_name"] is None
    [booking_2] = (await read(client, ws, second))["open_items"]
    assert (booking_2["task_id"], booking_2["approval_id"]) == (str(second_task.id), None)
    first_case = await read(client, ws, first)
    assert (first_case["paused_by"], first_case["paused_by_name"]) == (
        str(other_ws.owner_id),
        None,
    )
    [etd] = (await read(client, ws, decided))["open_items"]
    assert (etd["approval_id"], etd["state"]) == (decided_result["ref"], "in_progress")
    assert etd["decided_by_name"] is None
    # The third case lost its approval to the move; it doesn't come back through the key.
    [third_etd] = (await read(client, ws, third))["open_items"]
    assert (third_etd["approval_id"], third_etd["proposed_by_desk"]) == (None, False)
    # Tenant B still can't see this workspace's cases, and its own reads its own data only.
    assert (await client.get(f"{URL}/{first}", headers=other_ws.headers())).status_code == 404
    [b_etd] = (await read(client, other_ws, b_case.id))["open_items"]
    assert b_etd["approval_id"] is None
    names = [
        c["paused_by_name"] for c in (await client.get(URL, headers=ws.headers())).json()["items"]
    ]
    assert "Synthetic Owner" not in names
    async with tenant_session(system(ws), ws.sessions) as s:
        visible = (await s.execute(select(Task.id).where(Task.dedupe_key.like(f"desk:{first}:%")))).scalars().all()  # fmt: skip
    assert list(visible) == [first_task.id]
