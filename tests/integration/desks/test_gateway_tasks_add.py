"""`tasks.add` (#673): a desk asks a person for something on an invoice or an enquiry
(`requirement`) through `AIGateway`, at the version its snapshot read, idempotent by the turn's
dedupe key. Shipments keep `shipment.task_add`; other record types and unlisted desks get 403."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select, text

from app.core.desk_constants import DeskKey
from app.core.exceptions import BadRequestError, NotFoundError
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.task import Task
from app.services.ai_gateway import (
    AIActor,
    AIGateway,
    CommandNotAllowedError,
    GatewayResult,
    StaleRecordError,
    VersionBook,
)
from tests.integration.conftest import Workspace
from tests.integration.desks.support import system
from tests.integration.orders_support import party, requirement
from tests.integration.payments.support import receivable
from tests.integration.shipments.helpers import create_shipment

COMMAND = "tasks.add"
TABLES = {"invoice": "invoices", "requirement": "requirements"}


def actor() -> AIActor:
    return AIActor(desk=DeskKey.COLLECTIONS, case_id=uuid.uuid4(), turn_id=uuid.uuid4())


def dedupe(who: AIActor) -> str:
    return f"{who.dedupe_prefix}ask:1"


def ask(subject_type: str, subject_id: uuid.UUID, **task: Any) -> dict[str, Any]:
    return {
        "subject_type": subject_type,
        "subject_id": str(subject_id),
        "task": {
            "title": "Decide on the 45.00 USD short payment on INV-26-0042",
            "detail": "Received 18,355.00 of 18,400.00.",
            "due_at": "2026-12-12T12:00:00Z",
            "assignee_type": "human",
            "assignee_user_id": None,
            **task,
        },
    }


async def a_record(client: httpx.AsyncClient, ws: Workspace, kind: str) -> uuid.UUID:
    """A synthetic issued invoice, or a synthetic enquiry."""
    if kind == "invoice":
        return uuid.UUID((await receivable(client, ws)).invoice["id"])
    customer = await party(
        client, ws, f"Rhein Chemie Synthetic {uuid.uuid4().hex[:6]}", ["customer"]
    )
    return uuid.UUID((await requirement(client, ws, customer))["id"])


async def version_of(ws: Workspace, kind: str, record_id: uuid.UUID) -> int:
    async with tenant_session(system(ws), ws.sessions) as s:
        sql = text(f"SELECT version FROM {TABLES[kind]} WHERE id = :id")
        return int((await s.execute(sql, {"id": record_id})).scalar_one())


async def submit(
    ws: Workspace,
    who: AIActor,
    args: dict[str, Any],
    versions: VersionBook,
    *,
    allowed: frozenset[str] | None = frozenset({COMMAND}),
    dedupe_key: str | None = None,
) -> GatewayResult:
    async with tenant_session(system(ws), ws.sessions) as s:
        return await AIGateway(ws.tenant_id, s).submit(
            who, COMMAND, args, versions=versions, allowed=allowed, dedupe_key=dedupe_key
        )


async def tasks_keyed(ws: Workspace, key: str) -> list[Task]:
    async with tenant_session(system(ws), ws.sessions) as s:
        return list((await s.execute(select(Task).where(Task.dedupe_key == key))).scalars())


async def writes_on(ws: Workspace, task_id: uuid.UUID) -> tuple[list[AuditLog], list[DomainEvent]]:
    async with tenant_session(system(ws), ws.sessions) as s:
        audits = (
            await s.execute(
                select(AuditLog).where(
                    AuditLog.subject_type == "task", AuditLog.subject_id == task_id
                )
            )
        ).scalars()
        events = (
            await s.execute(
                select(DomainEvent).where(
                    DomainEvent.subject_type == "task", DomainEvent.subject_id == task_id
                )
            )
        ).scalars()
        return list(audits), list(events)


async def refusals(ws: Workspace, who: AIActor) -> list[AuditLog]:
    async with tenant_session(system(ws), ws.sessions) as s:
        stmt = select(AuditLog).where(
            AuditLog.subject_type == "ai_command", AuditLog.subject_id == who.case_id
        )
        return list((await s.execute(stmt)).scalars())


async def task_count(ws: Workspace) -> int:
    async with tenant_session(system(ws), ws.sessions) as s:
        return int((await s.execute(select(func.count()).select_from(Task))).scalar_one())


# ---------------------------------------------------------------- AC1


@pytest.mark.parametrize("kind", ["invoice", "requirement"])
async def test_ac1_adds_a_task_on_the_record(
    client: httpx.AsyncClient, ws: Workspace, kind: str
) -> None:
    record_id = await a_record(client, ws, kind)
    version = await version_of(ws, kind, record_id)
    who = actor()
    key = dedupe(who)

    result = await submit(
        ws, who, ask(kind, record_id), VersionBook([(kind, record_id, version)]), dedupe_key=key
    )

    assert result.command == COMMAND
    assert result.changed is True
    assert (result.subject_type, result.subject_id) == (kind, record_id)
    assert result.version == version
    assert await version_of(ws, kind, record_id) == version  # the task is its own row
    [task] = await tasks_keyed(ws, key)
    assert result.ref_id == task.id
    assert (task.record_type, task.record_id) == (kind, record_id)
    assert task.shipment_id is None
    assert task.source == "ai"
    assert task.assignee_type == "human"
    assert task.assignee_user_id is None
    assert task.status == "open"
    assert task.remind_at is None
    assert task.title == "Decide on the 45.00 USD short payment on INV-26-0042"
    audits, events = await writes_on(ws, task.id)
    assert [(a.action, a.actor_type) for a in audits] == [("create", "ai")]
    assert audits[0].request_id is not None
    assert audits[0].request_id.startswith("ai:collections_desk:")
    assert [e.type for e in events] == ["task.created"]
    assert events[0].actor_type == "ai"
    assert events[0].payload["record_type"] == kind
    assert events[0].payload["record_id"] == str(record_id)


# ---------------------------------------------------------------- AC2


async def test_ac2_same_dedupe_key_is_a_no_op(client: httpx.AsyncClient, ws: Workspace) -> None:
    record_id = await a_record(client, ws, "invoice")
    version = await version_of(ws, "invoice", record_id)
    who = actor()
    key = dedupe(who)
    first = await submit(
        ws,
        who,
        ask("invoice", record_id),
        VersionBook([("invoice", record_id, version)]),
        dedupe_key=key,
    )
    assert first.changed is True

    again = await submit(
        ws,
        who,
        ask("invoice", record_id, title="Asked again"),
        VersionBook([("invoice", record_id, version)]),
        dedupe_key=key,
    )

    assert again.changed is False
    assert again.ref_id == first.ref_id
    assert again.version == version
    [task] = await tasks_keyed(ws, key)
    assert task.title != "Asked again"
    assert first.ref_id is not None
    audits, events = await writes_on(ws, first.ref_id)
    assert len(audits) == 1
    assert len(events) == 1


# ---------------------------------------------------------------- AC3


async def test_ac3_stale_record_writes_nothing(client: httpx.AsyncClient, ws: Workspace) -> None:
    record_id = await a_record(client, ws, "invoice")
    version = await version_of(ws, "invoice", record_id)
    who = actor()
    key = dedupe(who)
    before = await task_count(ws)

    with pytest.raises(StaleRecordError) as caught:
        await submit(
            ws,
            who,
            ask("invoice", record_id),
            # The snapshot read an older version: the invoice changed since.
            VersionBook([("invoice", record_id, version - 1)]),
            dedupe_key=key,
        )

    assert caught.value.http_status == 409
    assert caught.value.details is not None
    assert caught.value.details["code"] == "stale_record"
    assert await tasks_keyed(ws, key) == []
    assert await task_count(ws) == before
    assert await version_of(ws, "invoice", record_id) == version


# ---------------------------------------------------------------- AC4 (permission)


async def test_ac4_refuses_other_record_types_and_unlisted_desks(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    shipment = await create_shipment(ws)
    invoice_id = await a_record(client, ws, "invoice")
    version = await version_of(ws, "invoice", invoice_id)
    before = await task_count(ws)

    # A shipment (and any type outside invoice/requirement) is refused by the command.
    for subject_type, subject_id, at in (
        ("shipment", shipment.id, shipment.version),
        ("sales_order", uuid.uuid4(), 1),
    ):
        who = actor()
        async with tenant_session(system(ws), ws.sessions) as s:
            with pytest.raises(CommandNotAllowedError) as caught:
                await AIGateway(ws.tenant_id, s).submit(
                    who,
                    COMMAND,
                    ask(subject_type, subject_id),
                    versions=VersionBook([(subject_type, subject_id, at)]),
                    allowed=frozenset({COMMAND}),
                    dedupe_key=dedupe(who),
                )
        assert caught.value.http_status == 403
        assert caught.value.details is not None
        assert caught.value.details["code"] == "ai_command_not_allowed"
        assert caught.value.details["reason"] == "record_type_not_allowed"
        rows = await refusals(ws, who)
        assert [(r.action, r.changes["reason"]["to"]) for r in rows] == [
            ("reject", "record_type_not_allowed")
        ], subject_type

    # A desk whose allow-list doesn't carry the command is refused by the gateway.
    who = actor()
    async with tenant_session(system(ws), ws.sessions) as s:
        with pytest.raises(CommandNotAllowedError) as unlisted:
            await AIGateway(ws.tenant_id, s).submit(
                who,
                COMMAND,
                ask("invoice", invoice_id),
                versions=VersionBook([("invoice", invoice_id, version)]),
                allowed=frozenset({"shipment.task_add"}),
                dedupe_key=dedupe(who),
            )
    assert unlisted.value.http_status == 403
    assert unlisted.value.reason == "not_allowed"
    rows = await refusals(ws, who)
    assert [(r.action, r.changes["reason"]["to"]) for r in rows] == [("reject", "not_allowed")]
    assert await task_count(ws) == before


# ---------------------------------------------------------------- AC5 (tenant isolation)


async def test_ac5_other_tenants_record_is_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    invoice_id = await a_record(client, ws, "invoice")
    version = await version_of(ws, "invoice", invoice_id)
    who = actor()
    key = dedupe(who)
    before_a, before_b = await task_count(ws), await task_count(other_ws)

    with pytest.raises(NotFoundError) as caught:
        await submit(
            other_ws,
            who,
            ask("invoice", invoice_id),
            VersionBook([("invoice", invoice_id, version)]),
            dedupe_key=key,
        )

    assert caught.value.http_status == 404
    assert caught.value.details is not None
    assert caught.value.details["code"] == "not_found"
    assert await tasks_keyed(ws, key) == []
    assert await tasks_keyed(other_ws, key) == []
    assert (await task_count(ws), await task_count(other_ws)) == (before_a, before_b)


# ---------------------------------------------------------------- bad input


async def test_bad_input_is_400_and_writes_nothing(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    record_id = await a_record(client, ws, "requirement")
    version = await version_of(ws, "requirement", record_id)
    book = VersionBook([("requirement", record_id, version)])
    before = await task_count(ws)
    who = actor()
    cases: list[tuple[dict[str, Any], str | None, str]] = [
        (ask("requirement", record_id), None, "dedupe_key_required"),
        (ask("requirement", record_id, due_at="2026-12-12T12:00:00"), dedupe(who), "bad_command"),
        (ask("requirement", record_id, title="  "), dedupe(who), "bad_command"),
        (
            ask("requirement", record_id, assignee_user_id=str(uuid.uuid4())),
            dedupe(who),
            "bad_command",
        ),
    ]
    for args, key, code in cases:
        with pytest.raises(BadRequestError) as caught:
            await submit(ws, who, args, book, dedupe_key=key)
        assert caught.value.http_status == 400
        assert caught.value.details is not None
        assert caught.value.details["code"] == code, args
    assert await task_count(ws) == before


# ---------------------------------------------------------------- repeats


async def test_concurrent_repeats_add_one_task(client: httpx.AsyncClient, ws: Workspace) -> None:
    """Two submits of one key at once: the record lock makes the second wait and find the first
    task (no `uq_tasks_dedupe_key` violation, no 500)."""
    record_id = await a_record(client, ws, "invoice")
    version = await version_of(ws, "invoice", record_id)
    who = actor()
    key = dedupe(who)

    results = await asyncio.gather(
        *(
            submit(
                ws,
                who,
                ask("invoice", record_id),
                VersionBook([("invoice", record_id, version)]),
                dedupe_key=key,
            )
            for _ in range(2)
        )
    )

    assert sorted(r.changed for r in results) == [False, True]
    [task] = await tasks_keyed(ws, key)
    assert {r.ref_id for r in results} == {task.id}
    audits, events = await writes_on(ws, task.id)
    assert (len(audits), len(events)) == (1, 1)


async def test_a_key_used_on_another_record_is_refused(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    invoice_id = await a_record(client, ws, "invoice")
    requirement_id = await a_record(client, ws, "requirement")
    book = VersionBook(
        [
            ("invoice", invoice_id, await version_of(ws, "invoice", invoice_id)),
            ("requirement", requirement_id, await version_of(ws, "requirement", requirement_id)),
        ]
    )
    who = actor()
    key = dedupe(who)
    first = await submit(ws, who, ask("invoice", invoice_id), book, dedupe_key=key)

    async with tenant_session(system(ws), ws.sessions) as s:
        # Inside the transaction, as `DeskRuntime` does: the refusal's audit row commits.
        with pytest.raises(CommandNotAllowedError) as caught:
            await AIGateway(ws.tenant_id, s).submit(
                who,
                COMMAND,
                ask("requirement", requirement_id),
                versions=book,
                allowed=frozenset({COMMAND}),
                dedupe_key=key,
            )

    assert caught.value.http_status == 403
    assert caught.value.reason == "dedupe_key_other_record"
    rows = await refusals(ws, who)
    assert [(r.action, r.changes["reason"]["to"]) for r in rows] == [
        ("reject", "dedupe_key_other_record")
    ]
    [task] = await tasks_keyed(ws, key)
    assert task.id == first.ref_id
    assert (task.record_type, task.record_id) == ("invoice", invoice_id)
