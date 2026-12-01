"""Learning from feedback (M11 acceptance): three similar corrections produce exactly one proposed
memory with the corrections as evidence; repeated discrepancy fixes propose a rule suggestion."""

from __future__ import annotations

import uuid

import httpx
from sqlalchemy import select

from app.clients.queue.fake import FakeTaskQueue
from app.core import clock
from app.db.session import tenant_session
from app.models.check import CheckRun, Discrepancy
from app.models.document import Document, DocumentField, FieldCorrection
from app.models.memory import MemoryItem
from app.models.rule_pack import RuleSuggestion
from app.services.memory_jobs import MEMORY_TENANT_TASK, fan_out_memory_jobs, run_memory_jobs
from tests.integration.conftest import Workspace
from tests.integration.purser.conftest import Demo, ask, system_ctx
from tests.purser_support import PurserRouter, call, say


async def edited_draft(
    client: httpx.AsyncClient, ws: Workspace, demo: Demo, pr: PurserRouter, n: int
) -> None:
    pr.script(
        call(
            (
                "draft_message",
                {
                    "party_id": str(demo.busan),
                    "subject": f"EXP-03{n:02d} documents",
                    "body": f"Dear Sir, the documents for shipment {n} are attached.",
                    "reason": "Send documents",
                },
            )
        ),
        say("Drafted."),
    )
    _, msg = await ask(client, ws, f"Send the documents for shipment {n}")
    [approval_id] = msg["approval_ids"]
    r = await client.post(
        f"/api/v1/approvals/{approval_id}/approve",
        json={"edits": {"body": f"Dear Mr Kim, the documents for shipment {n} are attached."}},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "edited_and_approved"


async def memories(ws: Workspace) -> list[MemoryItem]:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        return list((await s.execute(select(MemoryItem))).scalars())


async def test_three_similar_corrections_propose_exactly_one_memory_with_evidence(
    client: httpx.AsyncClient, ws: Workspace, demo: Demo, pr: PurserRouter
) -> None:
    for n in range(2):
        await edited_draft(client, ws, demo, pr, n)
    report = await run_memory_jobs(ws.sessions, ws.tenant_id, index=None)
    assert report.learning.memories_proposed == 0
    assert await memories(ws) == []

    await edited_draft(client, ws, demo, pr, 2)
    report = await run_memory_jobs(ws.sessions, ws.tenant_id, index=None)
    assert report.learning.memories_proposed == 1
    [item] = await memories(ws)
    assert item.status == "proposed"
    assert item.source == "learning"
    assert item.scope == "party"
    assert item.scope_id == demo.busan
    assert "from 3 of your corrections" not in item.text  # text edits name the change
    assert "“Sir,” to “Mr Kim,”" in item.text
    assert "3 of your corrections" in item.text
    assert len(item.provenance) == 3
    assert {p["kind"] for p in item.provenance} == {"approval_edit"}
    assert item.structured["count"] == 3

    # Re-running never proposes the same pattern again.
    again = await run_memory_jobs(ws.sessions, ws.tenant_id, index=None)
    assert again.learning.memories_proposed == 0
    assert len(await memories(ws)) == 1


async def add_bl_correction(ws: Workspace, demo: Demo, value: str) -> None:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        doc = Document(
            tenant_id=ws.tenant_id,
            lineage_id=uuid.uuid4(),
            document_type_code="BL_DRAFT",
            source="received",
            status="in_review",
            shipment_id=demo.delayed,
            storage_key=f"t/{uuid.uuid4()}",
            sha256="1" * 64,
            mime_type="application/pdf",
            size_bytes=10,
            original_filename="bl.pdf",
        )
        s.add(doc)
        await s.flush()
        field = DocumentField(
            tenant_id=ws.tenant_id,
            document_id=doc.id,
            field_key="notify.text",
            value_text=value,
            status="corrected",
        )
        s.add(field)
        await s.flush()
        s.add(
            FieldCorrection(
                tenant_id=ws.tenant_id,
                document_id=doc.id,
                document_field_id=field.id,
                field_key="notify.text",
                kind="correct",
                previous_value="Busan Textile Co",
                new_value=value,
            )
        )


async def test_repeated_field_corrections_learn_the_notify_party(ws: Workspace, demo: Demo) -> None:
    for _ in range(3):
        await add_bl_correction(ws, demo, "Shah & Co. CHA (synthetic)")
    report = await run_memory_jobs(ws.sessions, ws.tenant_id, index=None)
    assert report.learning.memories_proposed == 1
    [item] = await memories(ws)
    assert item.text == (
        "Busan Textile (synthetic) wants Shah & Co. CHA (synthetic) as notify party "
        "— from 3 of your corrections"
    )
    assert {p["kind"] for p in item.provenance} == {"field_correction"}


async def add_fixed_discrepancy(ws: Workspace, shipment: uuid.UUID) -> None:
    now = clock.now()
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        run = CheckRun(
            tenant_id=ws.tenant_id,
            shipment_id=shipment,
            as_of=now.date(),
            started_at=now,
            finished_at=now,
            rules_source="starter",
            inputs={},
            input_sha256="2" * 64,
        )
        s.add(run)
        await s.flush()
        s.add(
            Discrepancy(
                tenant_id=ws.tenant_id,
                shipment_id=shipment,
                check_run_id=run.id,
                last_check_run_id=run.id,
                rule_key="consignee.match",
                rule_name="Consignee matches the LC",
                field_key="consignee.name",
                operator="exact",
                severity="blocking",
                subject_source="bl_draft",
                sources=[],
                explanation="Mismatch",
                fingerprint=uuid.uuid4().hex,
                status="fixed",
            )
        )


async def test_repeated_discrepancy_fixes_propose_one_rule_suggestion(
    client: httpx.AsyncClient, ws: Workspace, demo: Demo
) -> None:
    from tests.integration.purser.conftest import _shipment

    shipments = [demo.delayed, demo.at_risk, await _shipment(ws, demo.busan, "EXP-0390")]
    for sid in shipments:
        await add_fixed_discrepancy(ws, sid)
    report = await run_memory_jobs(ws.sessions, ws.tenant_id, index=None)
    assert report.learning.rule_suggestions_proposed == 1
    again = await run_memory_jobs(ws.sessions, ws.tenant_id, index=None)
    assert again.learning.rule_suggestions_proposed == 0
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        [sug] = list((await s.execute(select(RuleSuggestion))).scalars())
    assert sug.source == "feedback"
    assert sug.status == "proposed"
    assert sug.proposed_rule["rule_key"] == "learned.consignee.match.kr"
    assert sug.proposed_rule["document_type_code"] == "BL_DRAFT"
    assert len(sug.evidence) == 3


async def test_nightly_scan_fans_out_one_task_per_active_tenant(
    ws: Workspace, other_ws: Workspace
) -> None:
    queue = FakeTaskQueue()
    count = await fan_out_memory_jobs(ws.sessions, queue)
    assert count >= 2
    tenants = {str(c.ctx.tenant_id) for c in queue.enqueued if c.task == MEMORY_TENANT_TASK}
    assert {str(ws.tenant_id), str(other_ws.tenant_id)} <= tenants
