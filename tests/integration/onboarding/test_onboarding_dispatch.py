"""Onboarding dispatcher (#682, ADR 0724): claim once, call the handler for the file's kind, store
the result and raw proposals with `file_id` evidence, add the cost, queue consolidation after the
last file; and the whole pipeline on the stub handlers of #663."""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.clients.queue.fake import FakeTaskQueue
from app.clients.storage.fake import FakeStorage
from app.core.constants import TaskQueueName
from app.core.onboarding_constants import (
    CONSOLIDATE_TASK,
    READ_FILE_TASK,
    FileReason,
    FileStatus,
    ProposalKind,
    ProposalSource,
    SourceKind,
)
from app.db.session import tenant_session
from app.services.onboarding.company_facts import propose_company_facts
from app.services.onboarding.dispatch import OnboardingDispatcher
from app.services.onboarding.handlers import (
    EvidenceItem,
    FileFacts,
    FileHandler,
    FileJob,
    HandlerResult,
    PageText,
    RawProposal,
)
from app.workers.onboarding import handler_deps
from tests.integration.conftest import Workspace
from tests.integration.onboarding.conftest import (
    API,
    CSV,
    PDF,
    PNG,
    events,
    new_batch,
    ok,
    rows,
    system_ctx,
    upload,
)

pytestmark = pytest.mark.integration

PARTY = RawProposal(
    kind=ProposalKind.PARTY,
    source=ProposalSource.AI,
    values={"legal_name": "Northwind Trading GmbH", "country": "DE", "roles": "customer"},
    evidence=(EvidenceItem(field="legal_name", quote="Northwind Trading GmbH", page=1),),
    field_confidence={"legal_name": 0.92, "country": 0.81},
)


class FakeDocuments:
    """A document handler returning one party (and, optionally, pages for company facts)."""

    def __init__(self, *, pages: tuple[PageText, ...] = (), fail: bool = False) -> None:
        self.jobs: list[FileJob] = []
        self.pages = pages
        self.fail = fail

    async def __call__(self, job: FileJob) -> HandlerResult:
        self.jobs.append(job)
        if self.fail:
            raise RuntimeError("synthetic handler failure")
        return HandlerResult(
            status=FileStatus.READ,
            proposals=(PARTY,),
            facts=FileFacts(doc_type="commercial_invoice", number="INV-2025-118", currency="USD"),
            pages=self.pages,
            page_count=1,
            ai_run_ids=(uuid.uuid4(),),
            cost_usd=Decimal("0.0123"),
        )


def dispatcher(
    ws: Workspace, storage: FakeStorage, queue: FakeTaskQueue, handler: FileHandler
) -> OnboardingDispatcher:
    return OnboardingDispatcher(
        ws.sessions,
        storage,
        queue,
        handlers={SourceKind.PDF: handler, SourceKind.IMAGE: handler},
    )


async def _uploaded(
    client: httpx.AsyncClient, ws: Workspace, files: list[tuple[str, bytes]]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    batch = await new_batch(client, ws)
    items = ok(await upload(client, ws, batch["id"], files), 201)["items"]
    return batch, items


def _consolidations(queue: FakeTaskQueue) -> list[Any]:
    return [t for t in queue.enqueued if t.task == CONSOLIDATE_TASK]


async def test_read_file_stores_result_and_raw_proposals(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage, queue: FakeTaskQueue
) -> None:
    tenant = (await rows(ws, "SELECT name FROM tenants WHERE id = :id", id=ws.tenant_id))[0][0]
    page = PageText(
        number=1,
        text="\n".join(
            [
                tenant,
                "COMMERCIAL INVOICE INV-2025-118",
                "Bank details",
                f"Beneficiary: {tenant}",
                "Bank name: Example Bank",
                "A/c No: 123456789012",
                "IFSC: EXMP0001234",
            ]
        ),
        has_text_layer=True,
    )
    expected_facts = propose_company_facts((page,), home_country="IN", company_names=(tenant,))
    handler = FakeDocuments(pages=(page,))
    batch, items = await _uploaded(client, ws, [("INV-2025-118.pdf", PDF)])
    file_id = uuid.UUID(items[0]["id"])

    status = await dispatcher(ws, storage, queue, handler).read(system_ctx(ws), file_id)
    assert status is FileStatus.READ

    job = handler.jobs[0]
    assert job.data == PDF
    assert job.source_kind is SourceKind.PDF
    assert job.home_country == "IN"
    assert tenant in job.company_names
    assert job.budget_left_usd == Decimal("5.0000")
    assert job.uploaded_by == ws.owner_id
    assert job.ctx.actor_type.value == "system"

    found = await rows(
        ws,
        "SELECT status, reason, doc_type, facts, page_count, proposals_count, cost_usd, "
        "read_at, array_length(ai_run_ids, 1) FROM onboarding_import_files WHERE id = :id",
        id=file_id,
    )
    status_, reason, doc_type, facts, page_count, count, cost, read_at, runs = found[0]
    assert (status_, reason, doc_type, page_count, runs) == (
        "read",
        None,
        "commercial_invoice",
        1,
        1,
    )
    assert facts == {"doc_type": "commercial_invoice", "number": "INV-2025-118", "currency": "USD"}
    assert count == 1 + len(expected_facts)
    assert cost == Decimal("0.012300")
    assert read_at is not None

    proposals = await rows(
        ws,
        "SELECT kind, status, source, file_id, evidence, confidence, field_confidence "
        "FROM onboarding_proposals WHERE onboarding_import_id = :id ORDER BY created_at, id",
        id=uuid.UUID(batch["id"]),
    )
    assert len(proposals) == 1 + len(expected_facts)
    party = next(p for p in proposals if p[0] == "party")
    assert party[1:4] == ("raw", "ai", file_id)
    assert party[4] == [
        {
            "file_id": str(file_id),
            "page": 1,
            "field": "legal_name",
            "quote": "Northwind Trading GmbH",
        }
    ]
    assert party[5] == Decimal("0.810")
    assert party[6] == {"legal_name": 0.92, "country": 0.81}
    assert all(p[1] == "raw" and p[3] == file_id for p in proposals)
    assert sum(p[0] == "company_bank_account" for p in proposals) == len(expected_facts)

    read = await events(ws, batch["id"], "onboarding_import.file_read")
    assert read == [
        {
            "file_id": str(file_id),
            "status": "read",
            "reason": None,
            "proposals": 1 + len(expected_facts),
        }
    ]


async def test_redelivery_is_a_no_op(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage, queue: FakeTaskQueue
) -> None:
    handler = FakeDocuments()
    _, items = await _uploaded(client, ws, [("a.pdf", PDF)])
    file_id = uuid.UUID(items[0]["id"])
    d = dispatcher(ws, storage, queue, handler)
    assert await d.read(system_ctx(ws), file_id) is FileStatus.READ
    assert await d.read(system_ctx(ws), file_id) is None
    assert len(handler.jobs) == 1
    assert len(_consolidations(queue)) == 1
    count = await rows(
        ws, "SELECT count(*) FROM onboarding_proposals WHERE file_id = :id", id=file_id
    )
    assert count[0][0] == 1


async def test_handler_error_fails_the_file(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage, queue: FakeTaskQueue
) -> None:
    batch, items = await _uploaded(client, ws, [("a.pdf", PDF)])
    file_id = uuid.UUID(items[0]["id"])
    status = await dispatcher(ws, storage, queue, FakeDocuments(fail=True)).read(
        system_ctx(ws), file_id
    )
    assert status is FileStatus.FAILED
    files = ok(await client.get(f"{API}/{batch['id']}/files", headers=ws.headers()))["items"]
    assert (files[0]["status"], files[0]["reason"]) == ("failed", "read_failed")
    assert files[0]["message"]
    assert (await events(ws, batch["id"], "onboarding_import.file_read"))[0]["reason"] == (
        "read_failed"
    )
    # Still the last file: consolidation is queued.
    assert len(_consolidations(queue)) == 1


async def test_last_file_triggers_consolidation(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage, queue: FakeTaskQueue
) -> None:
    batch, items = await _uploaded(client, ws, [("a.pdf", PDF), ("b.png", PNG)])
    d = dispatcher(ws, storage, queue, FakeDocuments())
    await d.read(system_ctx(ws), uuid.UUID(items[0]["id"]))
    assert _consolidations(queue) == []
    await d.read(system_ctx(ws), uuid.UUID(items[1]["id"]))
    tasks = _consolidations(queue)
    assert len(tasks) == 1
    assert tasks[0].payload == {"onboarding_import_id": batch["id"]}
    assert tasks[0].queue is TaskQueueName.AI_FAST

    summary = await d.consolidate(tasks[0].ctx, uuid.UUID(batch["id"]))
    # Real consolidation (#689): the same buyer read from both files is one proposal, seen twice.
    assert summary.proposed == 1
    assert summary.merged == 2
    ready = await events(ws, batch["id"], "onboarding_import.ready")
    assert ready == [{"proposed": 1, "merged": 2, "duplicates": 0, "invalid": 0}]
    got = ok(await client.get(f"{API}/{batch['id']}", headers=ws.headers()))
    assert got["proposals"]["proposed"] == 1
    assert got["proposals_by_kind"]["party"]["proposed"] == 1
    [(occurrences,)] = await rows(
        ws,
        "SELECT occurrences FROM onboarding_proposals WHERE onboarding_import_id = :id "
        "AND status = 'proposed'",
        id=uuid.UUID(batch["id"]),
    )
    assert occurrences == 2
    assert got["last_consolidated_at"] is not None


async def test_cost_added_to_batch(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage, queue: FakeTaskQueue
) -> None:
    batch, items = await _uploaded(client, ws, [("a.pdf", PDF), ("b.png", PNG)])
    handler = FakeDocuments()
    d = dispatcher(ws, storage, queue, handler)
    await d.read(system_ctx(ws), uuid.UUID(items[0]["id"]))
    got = ok(await client.get(f"{API}/{batch['id']}", headers=ws.headers()))
    assert got["cost_usd"] == "0.0123"
    await d.read(system_ctx(ws), uuid.UUID(items[1]["id"]))
    stored = await rows(
        ws, "SELECT cost_usd FROM onboarding_imports WHERE id = :id", id=uuid.UUID(batch["id"])
    )
    assert stored[0][0] == Decimal("0.024600")
    # The second file saw what the first had spent.
    assert handler.jobs[1].budget_left_usd == Decimal("4.9877")


async def test_stale_reading_file_is_reclaimed(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage, queue: FakeTaskQueue
) -> None:
    _, items = await _uploaded(client, ws, [("a.pdf", PDF), ("b.png", PNG)])
    first, second = (uuid.UUID(i["id"]) for i in items)
    await rows(
        ws,
        "UPDATE onboarding_import_files SET status = 'reading', attempts = 1, "
        "updated_at = now() - interval '2 hours' WHERE id = :id RETURNING id",
        id=first,
    )
    await rows(
        ws,
        "UPDATE onboarding_import_files SET status = 'reading', attempts = 3, "
        "updated_at = now() - interval '2 hours' WHERE id = :id RETURNING id",
        id=second,
    )
    handler = FakeDocuments()
    d = dispatcher(ws, storage, queue, handler)
    assert await d.read(system_ctx(ws), first) is FileStatus.READ
    assert await d.read(system_ctx(ws), second) is FileStatus.FAILED
    assert len(handler.jobs) == 1
    found = await rows(
        ws,
        "SELECT status, reason, attempts FROM onboarding_import_files WHERE id = :id",
        id=second,
    )
    assert found[0] == ("failed", FileReason.READ_FAILED.value, 3)
    assert len(_consolidations(queue)) == 1


async def test_stub_pipeline_end_to_end(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage, queue: FakeTaskQueue
) -> None:
    batch, items = await _uploaded(client, ws, [("INV-2025-118.pdf", PDF), ("buyers.csv", CSV)])
    d = OnboardingDispatcher(
        ws.sessions, storage, queue, deps=lambda: handler_deps(ws.sessions, storage)
    )
    done = 0
    while done < len(queue.enqueued):
        task = queue.enqueued[done]
        done += 1
        if task.task == READ_FILE_TASK:
            await d.read(task.ctx, uuid.UUID(str(task.payload["file_id"])))
        elif task.task == CONSOLIDATE_TASK:
            await d.consolidate(task.ctx, uuid.UUID(str(task.payload["onboarding_import_id"])))
    assert len(_consolidations(queue)) == 1

    files = ok(await client.get(f"{API}/{batch['id']}/files", headers=ws.headers()))["items"]
    # The real handlers (#684, #687): the synthetic PDF has no pages to render; the CSV is read.
    assert [(f["status"], f["reason"]) for f in files] == [
        ("failed", "render_failed"),
        ("read", None),
    ]
    got = ok(await client.get(f"{API}/{batch['id']}", headers=ws.headers()))
    assert got["reading"] is False
    assert got["last_consolidated_at"] is not None
    assert (got["files"]["failed"], got["files"]["read"], got["files"]["queued"]) == (1, 1, 0)
    assert len(await events(ws, batch["id"], "onboarding_import.ready")) == 1
    assert [i["id"] for i in items] == [f["id"] for f in files]


async def test_stale_give_up_waits_for_the_batch_lock(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage, queue: FakeTaskQueue
) -> None:
    """Failing a stale file takes the batch lock first, like a finishing worker does, so the
    two can't both miss that the batch is done."""
    batch, items = await _uploaded(client, ws, [("a.pdf", PDF)])
    file_id = uuid.UUID(items[0]["id"])
    await rows(
        ws,
        "UPDATE onboarding_import_files SET status = 'reading', attempts = 3, "
        "updated_at = now() - interval '2 hours' WHERE id = :id RETURNING id",
        id=file_id,
    )
    d = dispatcher(ws, storage, queue, FakeDocuments())
    async with tenant_session(system_ctx(ws), ws.sessions) as held:
        await held.execute(
            text("SELECT id FROM onboarding_imports WHERE id = :id FOR UPDATE"),
            {"id": uuid.UUID(batch["id"])},
        )
        task = asyncio.create_task(d.read(system_ctx(ws), file_id))
        await asyncio.sleep(1.0)
        assert not task.done()
    assert await asyncio.wait_for(task, timeout=30) is FileStatus.FAILED
    assert len(_consolidations(queue)) == 1


async def test_reclaimed_attempt_drops_the_older_result(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage, queue: FakeTaskQueue
) -> None:
    """A worker whose file was reclaimed (stale) and read again by a redelivery doesn't write its
    late result: no duplicate raw proposals, no double cost."""
    batch, items = await _uploaded(client, ws, [("a.pdf", PDF)])
    file_id = uuid.UUID(items[0]["id"])
    second = FakeDocuments()
    redelivered = dispatcher(ws, storage, queue, second)

    class SlowFirst(FakeDocuments):
        async def __call__(self, job: FileJob) -> HandlerResult:
            # While this attempt runs, it goes stale and the task is delivered again.
            await rows(
                ws,
                "UPDATE onboarding_import_files SET updated_at = now() - interval '2 hours' "
                "WHERE id = :id RETURNING id",
                id=file_id,
            )
            assert await redelivered.read(system_ctx(ws), file_id) is FileStatus.READ
            return await super().__call__(job)

    first = SlowFirst()
    assert await dispatcher(ws, storage, queue, first).read(system_ctx(ws), file_id) is (
        FileStatus.READ
    )
    assert len(first.jobs) == 1
    assert len(second.jobs) == 1
    count = await rows(
        ws, "SELECT count(*) FROM onboarding_proposals WHERE file_id = :id", id=file_id
    )
    assert count[0][0] == 1
    stored = await rows(
        ws,
        "SELECT i.cost_usd, f.attempts, f.proposals_count FROM onboarding_imports i "
        "JOIN onboarding_import_files f ON f.onboarding_import_id = i.id WHERE f.id = :id",
        id=file_id,
    )
    assert stored[0] == (Decimal("0.012300"), 2, 1)
    assert len(await events(ws, batch["id"], "onboarding_import.file_read")) == 1
