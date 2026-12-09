"""Legalisation tracking over HTTP (ADR 0361, DOC-15): default steps from the buyer's rules, step
order and the derived job status, fees, the needed-by reminder through the real timer machinery,
document and steps validation, concurrency, permissions and tenant isolation. Synthetic data."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.core import clock
from app.core.ai_features import AIFeature
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.legalisation import LegalisationJob, LegalisationJobDocument, LegalisationStepRow
from app.models.outbox import Timer
from app.models.task import Task
from app.repositories.unit_of_work import UnitOfWork
from app.services.legalisation_service import handle_legalisation_needed_by
from app.services.timer_dispatch_service import TimerDispatchService
from app.services.timer_handlers import TimerJob, default_registry
from tests.ai_switches import turn_off
from tests.integration.conftest import Workspace
from tests.integration.documents.conftest import uploaded
from tests.integration.payments.money_support import ctx
from tests.integration.payments.support import API, NOW, if_match, ok, party, post, shipment
from tests.synthetic_documents import pdf

PARTIES = f"{API}/parties"
SHIPMENTS = f"{API}/shipments"


@pytest.fixture(autouse=True)
async def _desks_off(ws: Workspace) -> None:
    """The desks are on by default (ADR 0456) and add their own wake timers; these tests count
    the timers that fire, so they run with the documentation and logistics desks off."""
    for feature in (AIFeature.DOCUMENTATION_DESK, AIFeature.LOGISTICS_DESK):
        await turn_off(ws.sessions, ws.tenant_id, feature)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):  # 2026-12-01 10:00 UTC
        yield


def at(day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=UTC)


def url(sid: str, job_id: str | None = None, step_id: str | None = None) -> str:
    out = f"{SHIPMENTS}/{sid}/legalisations"
    if job_id:
        out += f"/{job_id}"
    if step_id:
        out += f"/steps/{step_id}"
    return out


def code(r: httpx.Response) -> str:
    return str(r.json()["details"]["code"])


async def rule(
    client: httpx.AsyncClient, ws: Workspace, customer: str, doc_type: str, legalisation: str
) -> None:
    r = await client.post(
        f"{PARTIES}/{customer}/document-requirements",
        json={
            "document_type_code": doc_type,
            "needed_by_stage": "docs",
            "legalisation": legalisation,
        },
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text


async def a_document(
    client: httpx.AsyncClient, ws: Workspace, sid: str, doc_type: str = "CI"
) -> str:
    doc = await uploaded(
        client,
        ws,
        pdf([[f"{doc_type} {uuid.uuid4().hex}"]]),
        document_type_code=doc_type,
        shipment_id=sid,
        doc_number=f"{doc_type}-{uuid.uuid4().hex[:6]}",
    )
    return str(doc["id"])


class Case:
    """A buyer in the UAE whose rules want the CI legalised by the embassy and the COO by the
    chamber of commerce; a shipment to AE with a CI and a COO."""

    def __init__(self, sid: str, customer: str, ci: str, coo: str) -> None:
        self.sid, self.customer, self.ci, self.coo = sid, customer, ci, coo


async def case(client: httpx.AsyncClient, ws: Workspace, **rules: str) -> Case:
    customer = await party(client, ws, "Gulf Trading Synthetic", ["customer"], country="AE")
    for doc_type, how in (rules or {"CI": "embassy", "COO": "chamber_of_commerce"}).items():
        await rule(client, ws, customer, doc_type, how)
    ship = await shipment(client, ws, customer, None, destination_country="AE")
    sid = str(ship["id"])
    return Case(
        sid,
        customer,
        await a_document(client, ws, sid, "CI"),
        await a_document(client, ws, sid, "COO"),
    )


async def start(
    client: httpx.AsyncClient, ws: Workspace, c: Case, docs: list[str] | None = None, **kw: Any
) -> dict[str, Any]:
    body = {"document_ids": docs or [c.ci], **kw}
    return await post(
        client, url(c.sid), body, {**ws.headers(), "Idempotency-Key": uuid.uuid4().hex}
    )


async def step(
    client: httpx.AsyncClient,
    ws: Workspace,
    c: Case,
    job: dict[str, Any],
    position: int,
    changes: dict[str, Any],
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    step_id = job["steps"][position - 1]["id"]
    return await client.patch(
        url(c.sid, job["id"], step_id),
        json=changes,
        headers=if_match(headers or ws.headers(), job["version"]),
    )


async def timers(ws: Workspace, job_id: str) -> list[Timer]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        rows = await s.execute(
            select(Timer).where(Timer.subject_id == uuid.UUID(job_id)).order_by(Timer.due_at)
        )
        return list(rows.scalars().all())


async def tasks(ws: Workspace, shipment_id: str) -> list[Task]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        rows = await s.execute(
            select(Task)
            .where(
                Task.shipment_id == uuid.UUID(shipment_id), Task.dedupe_key.like("legalisation:%")
            )
            .order_by(Task.created_at)
        )
        return list(rows.scalars().all())


# ---------------------------------------------------------------- AC1


async def test_ac1_default_chain_from_buyer_rule(client: httpx.AsyncClient, ws: Workspace) -> None:
    c = await case(client, ws)
    headers = {**ws.headers(), "Idempotency-Key": "leg-1"}
    payload = {"document_ids": [c.ci, c.coo], "needed_by": "2026-12-20"}
    r = await client.post(url(c.sid), json=payload, headers=headers)
    job = ok(r, 201)
    assert r.headers["ETag"] == 'W/"1"'
    assert job["status"] == "pending"
    assert job["destination_country"] == "AE"
    assert job["needed_by"] == "2026-12-20"
    # The CI wants the embassy, the COO the chamber: merged in document order, no repeats.
    assert [(s["position"], s["kind"], s["status"]) for s in job["steps"]] == [
        (1, "chamber_of_commerce", "pending"),
        (2, "ministry_of_foreign_affairs", "pending"),
        (3, "embassy", "pending"),
    ]
    assert {d["document_type_code"] for d in job["documents"]} == {"CI", "COO"}
    assert all(d["doc_number"] for d in job["documents"])
    assert job["fees_total"] is None

    again = ok(await client.post(url(c.sid), json=payload, headers=headers), 201)
    assert again["id"] == job["id"]
    listed = await client.get(url(c.sid), headers=ws.headers())
    assert listed.status_code == 200, listed.text
    assert [j["id"] for j in listed.json()] == [job["id"]]


async def test_ac1_each_buyer_rule_gives_its_chain(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    expected = {
        "chamber_of_commerce": ["chamber_of_commerce"],
        "embassy": ["chamber_of_commerce", "ministry_of_foreign_affairs", "embassy"],
        "consulate": ["chamber_of_commerce", "ministry_of_foreign_affairs", "consulate"],
        "apostille": ["notary", "apostille"],
        "notary": ["notary"],
    }
    for how, kinds in expected.items():
        c = await case(client, ws, CI=how)
        job = await start(client, ws, c)
        assert [s["kind"] for s in job["steps"]] == kinds, how


async def test_ac1_steps_given_win_and_no_rule_means_no_default(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    c = await case(client, ws)
    own = await start(
        client,
        ws,
        c,
        steps=[{"kind": "notary", "authority_name": "Notary Public Synthetic"}, {"kind": "other"}],
        destination_country="sa",
    )
    assert [(s["kind"], s["authority_name"]) for s in own["steps"]] == [
        ("notary", "Notary Public Synthetic"),
        ("other", None),
    ]
    assert own["destination_country"] == "SA"
    # A document type the buyer has no rule for: nothing to default from.
    packing = await a_document(client, ws, c.sid, "PL")
    r = await client.post(url(c.sid), json={"document_ids": [packing]}, headers=ws.headers())
    assert r.status_code == 422, r.text
    assert code(r) == "legalisation_steps_required"


# ---------------------------------------------------------------- AC2


async def test_ac2_step_order_and_status(client: httpx.AsyncClient, ws: Workspace) -> None:
    c = await case(client, ws)
    job = await start(client, ws, c)

    # Step 2 before step 1 is done.
    r = await step(client, ws, c, job, 2, {"status": "submitted"})
    assert r.status_code == 422, r.text
    assert code(r) == "step_transition_invalid"
    # A step goes through submitted to done, not straight to done.
    r = await step(client, ws, c, job, 1, {"status": "done"})
    assert (r.status_code, code(r)) == (422, "step_transition_invalid")

    job = ok(await step(client, ws, c, job, 1, {"status": "submitted"}))
    assert (job["status"], job["steps"][0]["submitted_on"]) == ("in_progress", "2026-12-01")
    assert job["version"] == 2
    # Still not allowed: step 1 is submitted, not done.
    r = await step(client, ws, c, job, 2, {"status": "submitted"})
    assert (r.status_code, code(r)) == (422, "step_transition_invalid")

    # Rejecting needs a reason; with one the job is blocked.
    r = await step(client, ws, c, job, 1, {"status": "rejected"})
    assert (r.status_code, code(r)) == (422, "reason_required")
    r = await step(client, ws, c, job, 1, {"status": "rejected", "reason": "   "})
    assert (r.status_code, code(r)) == (422, "reason_required")
    job = ok(await step(client, ws, c, job, 1, {"status": "rejected", "reason": "Stamp missing"}))
    assert job["status"] == "blocked"
    assert job["steps"][0]["reason"] == "Stamp missing"

    # Submitted again after fixing: the reason goes, the job moves on.
    job = ok(await step(client, ws, c, job, 1, {"status": "submitted"}))
    assert (job["status"], job["steps"][0]["reason"]) == ("in_progress", None)
    job = ok(await step(client, ws, c, job, 1, {"status": "done", "done_on": "2026-12-03"}))
    assert job["steps"][0]["done_on"] == "2026-12-03"
    # A finish before the submission is refused.
    r = await step(client, ws, c, job, 2, {"status": "submitted", "submitted_on": "2026-12-04"})
    job = ok(r)
    r = await step(client, ws, c, job, 2, {"status": "done", "done_on": "2026-12-02"})
    assert (r.status_code, code(r)) == (422, "step_dates_invalid")
    job = ok(
        await step(
            client,
            ws,
            c,
            job,
            2,
            {"status": "done", "reference": "MOFA-12", "done_on": "2026-12-05"},
        )
    )
    assert job["steps"][1]["done_on"] == "2026-12-05"
    # Step 1 can't be reopened while step 2 has moved on.
    r = await step(client, ws, c, job, 1, {"status": "submitted"})
    assert (r.status_code, code(r)) == (422, "step_transition_invalid")

    job = ok(await step(client, ws, c, job, 3, {"status": "submitted"}))
    assert job["status"] == "in_progress"
    job = ok(await step(client, ws, c, job, 3, {"status": "done"}))
    assert job["status"] == "done"
    assert [s["status"] for s in job["steps"]] == ["done", "done", "done"]
    assert job["steps"][1]["reference"] == "MOFA-12"


# ---------------------------------------------------------------- AC3


async def test_ac3_fees_total(client: httpx.AsyncClient, ws: Workspace) -> None:
    c = await case(client, ws)
    job = await start(client, ws, c)
    job = ok(
        await step(
            client,
            ws,
            c,
            job,
            1,
            {"fee": {"amount": "1500.00", "currency": "inr"}, "reference": "COC-7781"},
        )
    )
    assert job["steps"][0]["fee"] == {"amount": "1500.0000", "currency": "INR"}
    assert job["fees_total"] == {"amount": "1500.0000", "currency": "INR"}
    job = ok(await step(client, ws, c, job, 2, {"fee": {"amount": "250.50", "currency": "INR"}}))
    assert job["fees_total"] == {"amount": "1750.5000", "currency": "INR"}
    # A second currency: no single total.
    job = ok(await step(client, ws, c, job, 3, {"fee": {"amount": "40", "currency": "USD"}}))
    assert job["fees_total"] is None
    assert job["steps"][2]["fee"] == {"amount": "40.0000", "currency": "USD"}
    # Clearing the odd one out brings the total back.
    job = ok(await step(client, ws, c, job, 3, {"fee": None}))
    assert job["steps"][2]["fee"] is None
    assert job["fees_total"] == {"amount": "1750.5000", "currency": "INR"}

    r = await step(client, ws, c, job, 3, {"fee": {"amount": "10", "currency": "ZZZ"}})
    assert (r.status_code, code(r)) == (422, "legalisation_currency")
    r = await step(client, ws, c, job, 3, {"fee": {"amount": "10.005", "currency": "INR"}})
    assert (r.status_code, code(r)) == (422, "legalisation_fee")
    r = await step(client, ws, c, job, 3, {"fee": {"amount": "-1", "currency": "INR"}})
    assert r.status_code == 422


# ---------------------------------------------------------------- AC4


async def test_ac4_needed_by_timer_task(client: httpx.AsyncClient, ws: Workspace) -> None:
    c = await case(client, ws)
    job = await start(client, ws, c, needed_by="2026-12-11")  # 10 days away
    [timer] = await timers(ws, job["id"])
    assert (timer.kind, timer.status, timer.due_at) == ("legalisation.needed_by", "pending", at(8))
    assert timer.dedupe_key == f"legalisation:{job['id']}:needed_by:2026-12-11"
    service = TimerDispatchService(ws.sessions)
    with clock.frozen_at(at(7, 23)):
        assert (await service.fire_due(ctx(ws), now=at(7, 23))).fired == 0
    with clock.frozen_at(at(8, 1)):
        assert (await service.fire_due(ctx(ws), now=at(8, 1))).fired == 1
        assert (await service.fire_due(ctx(ws), now=at(8, 1))).fired == 0
    [task] = await tasks(ws, c.sid)
    assert task.dedupe_key == timer.dedupe_key
    assert task.title.startswith("Legalisation for ")
    assert task.title.endswith("is needed by 11 Dec 2026")
    assert task.due_at == at(11)
    assert (task.record_type, task.source) == ("shipment", "timer")
    assert "3 of 3" in (task.detail or "")

    # Redelivery (the timer row after a crash before commit) adds nothing.
    fired = (await timers(ws, job["id"]))[0]
    redelivered = TimerJob(
        id=fired.id,
        kind=fired.kind,
        subject_type=fired.subject_type,
        subject_id=fired.subject_id,
        due_at=fired.due_at,
        payload=dict(fired.payload),
        dedupe_key=fired.dedupe_key,
    )
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await handle_legalisation_needed_by(ctx(ws), UnitOfWork(s), redelivered)
    assert len(await tasks(ws, c.sid)) == 1
    async with tenant_session(ctx(ws), ws.sessions) as s:
        events = (
            await s.execute(select(DomainEvent).where(DomainEvent.type == "legalisation.reminder"))
        ).scalars()
        assert len(list(events)) == 1


async def test_ac4_a_done_job_or_a_moved_date_raises_no_task(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    c = await case(client, ws, CI="notary")
    done = await start(client, ws, c, needed_by="2026-12-11")
    moved = await start(client, ws, c, needed_by="2026-12-11")
    never = await start(client, ws, c)
    assert await timers(ws, never["id"]) == []

    done = ok(await step(client, ws, c, done, 1, {"status": "submitted"}))
    done = ok(await step(client, ws, c, done, 1, {"status": "done"}))
    assert done["status"] == "done"
    assert [t.status for t in await timers(ws, done["id"])] == ["cancelled"]

    # The date moves: the old reminder is cancelled, a new one is armed.
    r = await client.patch(
        url(c.sid, moved["id"]), json={"needed_by": "2026-12-30"}, headers=if_match(ws.headers(), 1)
    )
    ok(r)
    assert [(t.status, t.due_at) for t in await timers(ws, moved["id"])] == [
        ("cancelled", at(8)),
        ("pending", at(27)),
    ]
    with clock.frozen_at(at(9)):
        result = await TimerDispatchService(ws.sessions).fire_due(ctx(ws), now=at(9))
    assert result.fired == 0
    assert await tasks(ws, c.sid) == []
    # Without a needed-by date the reminder goes away.
    r = await client.patch(
        url(c.sid, moved["id"]), json={"needed_by": None}, headers=if_match(ws.headers(), 2)
    )
    ok(r)
    assert {t.status for t in await timers(ws, moved["id"])} == {"cancelled"}


async def test_ac4_a_job_needed_in_two_days_is_reminded_now(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    c = await case(client, ws)
    job = await start(client, ws, c, needed_by="2026-12-03")
    [timer] = await timers(ws, job["id"])
    assert timer.due_at == NOW
    late = await start(client, ws, c, needed_by="2026-11-30")
    assert await timers(ws, late["id"]) == []


async def test_ac4_the_registry_handles_the_new_timer_kind() -> None:
    assert "legalisation.needed_by" in default_registry().kinds()


# ---------------------------------------------------------------- AC5


async def test_ac5_validation(client: httpx.AsyncClient, ws: Workspace) -> None:
    c = await case(client, ws)
    other = await case(client, ws)
    r = await client.post(url(c.sid), json={"document_ids": [other.ci]}, headers=ws.headers())
    assert r.status_code == 422, r.text
    assert code(r) == "legalisation_document_foreign"
    assert r.json()["details"]["document_ids"] == [other.ci]
    r = await client.post(
        url(c.sid), json={"document_ids": [c.ci, str(uuid.uuid4())]}, headers=ws.headers()
    )
    assert code(r) == "legalisation_document_foreign"
    assert (
        await client.post(url(c.sid), json={"document_ids": []}, headers=ws.headers())
    ).status_code == 422
    assert (
        await client.post(
            url(c.sid),
            json={"document_ids": [c.ci], "steps": [{"kind": "visa"}]},
            headers=ws.headers(),
        )
    ).status_code == 422

    job = await start(client, ws, c)
    # Documents can be swapped; a foreign one still can't.
    r = await client.patch(
        url(c.sid, job["id"]), json={"document_ids": [other.coo]}, headers=if_match(ws.headers(), 1)
    )
    assert code(r) == "legalisation_document_foreign"
    swapped = ok(
        await client.patch(
            url(c.sid, job["id"]),
            json={"document_ids": [c.coo]},
            headers=if_match(ws.headers(), 1),
        )
    )
    assert [d["document_type_code"] for d in swapped["documents"]] == ["COO"]
    assert swapped["version"] == 2

    # Steps are replaced while every step is pending, and locked once one moved.
    replaced = ok(
        await client.patch(
            url(c.sid, job["id"]),
            json={
                "steps": [
                    {"kind": "apostille"},
                    {"kind": "consulate", "authority_name": "Consulate"},
                ]
            },
            headers=if_match(ws.headers(), 2),
        )
    )
    assert [s["kind"] for s in replaced["steps"]] == ["apostille", "consulate"]
    assert [s["position"] for s in replaced["steps"]] == [1, 2]
    moved = ok(await step(client, ws, c, replaced, 1, {"status": "submitted"}))
    r = await client.patch(
        url(c.sid, job["id"]),
        json={"steps": [{"kind": "notary"}]},
        headers=if_match(ws.headers(), moved["version"]),
    )
    assert r.status_code == 422, r.text
    assert code(r) == "steps_locked"
    # State answers before the version: a stale ETag still gets the meaningful error.
    r = await client.patch(
        url(c.sid, job["id"]),
        json={"steps": [{"kind": "notary"}]},
        headers=if_match(ws.headers(), 1),
    )
    assert code(r) == "steps_locked"
    # A step that isn't on the job, and a job on another shipment.
    r = await client.patch(
        url(c.sid, job["id"], str(uuid.uuid4())),
        json={"status": "submitted"},
        headers=if_match(ws.headers(), moved["version"]),
    )
    assert r.status_code == 404
    r = await client.patch(
        url(other.sid, job["id"]),
        json={"note": "x"},
        headers=if_match(ws.headers(), moved["version"]),
    )
    assert r.status_code == 404
    # A no-op edit changes nothing.
    same = ok(
        await client.patch(
            url(c.sid, job["id"]),
            json={"note": None},
            headers=if_match(ws.headers(), moved["version"]),
        )
    )
    assert same["version"] == moved["version"]


# ---------------------------------------------------------------- AC6


async def test_ac6_concurrency_tenant_permissions(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    c = await case(client, ws)
    job = await start(client, ws, c, needed_by="2026-12-20")

    # If-Match: required, and a stale one is refused.
    r = await client.patch(url(c.sid, job["id"]), json={"note": "a"}, headers=ws.headers())
    assert r.status_code == 428
    fresh = ok(
        await client.patch(
            url(c.sid, job["id"]),
            json={"note": "Courier to the chamber on Monday"},
            headers=if_match(ws.headers(), 1),
        )
    )
    assert fresh["version"] == 2
    assert fresh["note"] == "Courier to the chamber on Monday"
    stale = await client.patch(
        url(c.sid, job["id"]), json={"note": "b"}, headers=if_match(ws.headers(), 1)
    )
    assert stale.status_code == 412
    assert (await step(client, ws, c, job, 1, {"status": "submitted"})).status_code == 412  # job v1
    r = await client.patch(
        url(c.sid, job["id"], job["steps"][0]["id"]),
        json={"status": "submitted"},
        headers=ws.headers(),
    )
    assert r.status_code == 428
    assert (await client.delete(url(c.sid, job["id"]), headers=ws.headers())).status_code == 428
    assert (
        await client.delete(url(c.sid, job["id"]), headers=if_match(ws.headers(), 1))
    ).status_code == 412

    # Roles: a viewer reads but writes nothing.
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.get(url(c.sid), headers=viewer)).status_code == 200
    assert (
        await client.post(url(c.sid), json={"document_ids": [c.ci]}, headers=viewer)
    ).status_code == 403
    assert (
        await client.patch(url(c.sid, job["id"]), json={"note": "v"}, headers=if_match(viewer, 2))
    ).status_code == 403
    assert (
        await client.patch(
            url(c.sid, job["id"], job["steps"][0]["id"]),
            json={"status": "submitted"},
            headers=if_match(viewer, 2),
        )
    ).status_code == 403
    assert (
        await client.delete(url(c.sid, job["id"]), headers=if_match(viewer, 2))
    ).status_code == 403
    # No sign-in at all.
    assert (await client.get(url(c.sid))).status_code == 401

    # Another workspace sees nothing of it.
    theirs = other_ws.headers()
    assert (await client.get(url(c.sid), headers=theirs)).status_code == 404
    assert (
        await client.post(url(c.sid), json={"document_ids": [c.ci]}, headers=theirs)
    ).status_code == 404
    assert (
        await client.patch(url(c.sid, job["id"]), json={"note": "x"}, headers=if_match(theirs, 2))
    ).status_code == 404
    assert (
        await client.delete(url(c.sid, job["id"]), headers=if_match(theirs, 2))
    ).status_code == 404
    unknown = str(uuid.uuid4())
    assert (await client.get(url(unknown), headers=ws.headers())).status_code == 404

    # Archive: gone from the list, its reminder cancelled, audited.
    assert (
        await client.delete(url(c.sid, job["id"]), headers=if_match(ws.headers(), 2))
    ).status_code == 204
    assert (await client.get(url(c.sid), headers=ws.headers())).json() == []
    assert {t.status for t in await timers(ws, job["id"])} == {"cancelled"}
    r = await client.patch(
        url(c.sid, job["id"]), json={"note": "x"}, headers=if_match(ws.headers(), 3)
    )
    assert r.status_code == 404
    async with tenant_session(ctx(ws), ws.sessions) as s:
        actions = (
            await s.execute(
                select(AuditLog.action)
                .where(AuditLog.subject_id == uuid.UUID(job["id"]))
                .order_by(AuditLog.created_at)
            )
        ).scalars()
        assert list(actions) == ["create", "update", "archive"]
        types = (
            await s.execute(
                select(DomainEvent.type).where(DomainEvent.subject_id == uuid.UUID(job["id"]))
            )
        ).scalars()
        assert {"legalisation.created", "legalisation.updated", "legalisation.archived"} <= set(
            types
        )
        links = (await s.execute(select(LegalisationJobDocument))).scalars()
        assert len(list(links)) == 1  # the link stays with the archived job


async def test_ac6_rows_of_one_workspace_are_invisible_to_another(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    c = await case(client, ws)
    await start(client, ws, c)
    async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
        for model in (LegalisationJob, LegalisationJobDocument, LegalisationStepRow):
            assert (await s.execute(select(model))).first() is None


# ---------------------------------------------------------------- review round


async def test_a_pending_step_cannot_be_rejected(client: httpx.AsyncClient, ws: Workspace) -> None:
    c = await case(client, ws)
    job = await start(client, ws, c)
    r = await step(client, ws, c, job, 3, {"status": "rejected", "reason": "Never seen"})
    assert (r.status_code, code(r)) == (422, "step_transition_invalid")
    r = await step(client, ws, c, job, 1, {"status": "rejected", "reason": "Never seen"})
    assert (r.status_code, code(r)) == (422, "step_transition_invalid")
    job = ok(await step(client, ws, c, job, 1, {"status": "submitted"}))
    r = await step(client, ws, c, job, 1, {"status": "rejected", "reason": "Stamp missing"})
    assert ok(r)["status"] == "blocked"


async def test_replacing_steps_with_the_same_chain_keeps_the_rows(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    c = await case(client, ws)
    job = await start(client, ws, c)
    same = [{"kind": s["kind"], "authority_name": s["authority_name"]} for s in job["steps"]]
    r = await client.patch(
        url(c.sid, job["id"]), json={"steps": same}, headers=if_match(ws.headers(), job["version"])
    )
    again = ok(r)
    assert again["version"] == job["version"]
    assert [s["id"] for s in again["steps"]] == [s["id"] for s in job["steps"]]


async def test_a_done_job_marks_the_requirement_legalised(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    c = await case(client, ws, CI="notary")
    r = await client.get(f"{SHIPMENTS}/{c.sid}/requirements", headers=ws.headers())
    assert r.status_code == 200, r.text

    def ci_row(body: dict[str, Any]) -> dict[str, Any]:
        return next(d for d in body["documents"] if d["document_type_code"] == "CI")

    assert not (ci_row(r.json())["buyer_instructions"] or {}).get("legalised")
    job = await start(client, ws, c)
    job = ok(await step(client, ws, c, job, 1, {"status": "submitted"}))
    job = ok(await step(client, ws, c, job, 1, {"status": "done"}))
    assert job["status"] == "done"
    r = await client.get(f"{SHIPMENTS}/{c.sid}/requirements", headers=ws.headers())
    assert ci_row(r.json())["buyer_instructions"]["legalised"] is True
    job = ok(await step(client, ws, c, job, 1, {"status": "submitted"}))
    r = await client.get(f"{SHIPMENTS}/{c.sid}/requirements", headers=ws.headers())
    assert ci_row(r.json())["buyer_instructions"]["legalised"] is False
