"""Where each meter is counted and its key (ADR 0214): every emitter, wired or stub, builds a key
from ids only, starting with its meter, and the quantity in the meter's unit."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from app.core.ai_usage import Meter, key_meter
from app.services import ai_usage_emitters as emit

RUN, DOC, ID = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


class FakeMeter:
    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    async def period(self, at: datetime | None = None) -> date:
        return date(2027, 2, 1)

    async def record(self, meter: Meter, quantity: Decimal | int, key: str, **kw: Any) -> str:
        assert key_meter(key) is meter
        self.records.append({"meter": meter, "quantity": quantity, "key": key, **kw})
        return key


async def test_pages_read_counts_the_run_once_by_its_id() -> None:
    m = FakeMeter()
    await emit.document_pages_read(m, run_id=RUN, document_id=DOC, pages=3, ai_run_ids=[ID])  # type: ignore[arg-type]
    [r] = m.records
    assert r["key"] == f"document_pages_read:extraction_run:{RUN}"
    assert (r["quantity"], r["subject_id"], r["ai_run_ids"]) == (3, DOC, [ID])
    assert await emit.document_pages_read(m, run_id=RUN, document_id=DOC, pages=0) is None  # type: ignore[arg-type]
    assert len(m.records) == 1


async def test_message_and_question_and_action_keys() -> None:
    m = FakeMeter()
    await emit.message_analysed(m, message_id=ID, thread_id=DOC, ai_run_ids=[str(RUN), "bad"])  # type: ignore[arg-type]
    await emit.assistant_question(m, answer_id=ID, conversation_id=DOC)  # type: ignore[arg-type]
    await emit.autonomous_action(m, outbox_item_id=ID, approval_id=None, automation="follow_ups")  # type: ignore[arg-type]
    keys = [r["key"] for r in m.records]
    assert keys == [
        f"messages_analysed:message:{ID}",
        f"assistant_questions:purser_answer:{ID}",
        f"autonomous_actions:outbox:{ID}",
    ]
    assert m.records[0]["ai_run_ids"] == [RUN]  # an unparsable run id is dropped
    assert m.records[2]["subject_type"] == "outbox"


async def test_containers_count_once_each_per_month_without_their_numbers() -> None:
    m = FakeMeter()
    await emit.tracked_containers(
        m,  # type: ignore[arg-type]
        shipment_id=DOC,
        containers=["CSQU3054383", " csqu3054383 ", "", "MSKU1234565"],
    )
    assert len(m.records) == 2
    assert all(r["key"].endswith(":2027-02") for r in m.records)
    assert all("CSQU" not in r["key"] and "MSKU" not in r["key"] for r in m.records)


async def test_stub_emitters_for_later_waves() -> None:
    m = FakeMeter()
    at = datetime(2027, 2, 10, tzinfo=UTC)
    await emit.ai_draft(m, draft_id=ID)  # type: ignore[arg-type]
    await emit.voice_minutes(m, transcript_id=ID, seconds=61)  # type: ignore[arg-type]
    await emit.ai_managed_record(
        m, record_type="shipment", record_id=DOC, desk="logistics_desk", at=at
    )  # type: ignore[arg-type]
    await emit.external_agent_call(m, call_id=ID, source="mcp")  # type: ignore[arg-type]
    assert [r["meter"] for r in m.records] == [
        Meter.AI_DRAFTS,
        Meter.VOICE_MINUTES,
        Meter.AI_MANAGED_RECORDS,
        Meter.EXTERNAL_AGENT_CALLS,
    ]
    assert m.records[1]["quantity"] == Decimal("1.1")
    assert m.records[2]["key"] == f"ai_managed_records:shipment:{DOC}:2027-02"
    assert m.records[2]["feature"] == "logistics_desk"
    assert m.records[3]["key"] == f"external_agent_calls:mcp:{ID}"
