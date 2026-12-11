"""Where each AI meter is counted, and its idempotency key (ADR 0214).

One function per meter, each called with a `UsageMeter` bound to the transaction that finishes
the counted work. The key names the work, never its content, so a redelivered task (or a second
worker resuming the same run) counts nothing twice:

| Meter | Counted in | Key |
|---|---|---|
| `document_pages_read` | `ExtractionRunner._finish` (succeeded / needs review) | run id |
| `messages_analysed` | `IntakeGraph._persist` (any card but deferred) | message id |
| `assistant_questions` | `PurserService._store_answer` (complete answers) | answer id |
| `autonomous_actions` | `OutboxDispatcher` when an automatic item is sent | outbox item id |
| `tracked_containers` | `TrackingService.ingest` once Live tracking applies data | shipment + container + period |
| `ai_drafts` | stub: AG2 "Draft with AI" / AI-worded proposals | draft id |
| `voice_minutes` | stub: AG3 transcription succeeded | transcript id |
| `ai_managed_records` | stub: AG2 desks, a record with a case open ≥ 1 day | record + period |
| `external_agent_calls` | stub: AG4 MCP tool call served / A2A task handled | call id |

Shadow runs, evals, regulatory watch and deferred or failed runs are never counted (ADR 0210 §9):
callers emit only on the outcomes listed above.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from datetime import datetime
from decimal import Decimal

from app.core.ai_usage import Meter, minutes_from_seconds, opaque, usage_key
from app.schemas.ai_usage import UsageRecorded
from app.services.ai_usage_service import UsageMeter

# ---------------------------------------------------------------- wired in AG1


async def document_pages_read(
    meter: UsageMeter,
    *,
    run_id: uuid.UUID,
    document_id: uuid.UUID,
    pages: int,
    ai_run_ids: Sequence[uuid.UUID] = (),
) -> UsageRecorded | None:
    """An extraction run finished its pages (succeeded or needs review). A document without
    pages read (nothing to read) counts nothing."""
    if pages <= 0:
        return None
    return await meter.record(
        Meter.DOCUMENT_PAGES_READ,
        pages,
        usage_key(Meter.DOCUMENT_PAGES_READ, "extraction_run", run_id),
        feature="document_reading",
        subject_type="document",
        subject_id=document_id,
        ai_run_ids=ai_run_ids,
    )


async def message_analysed(
    meter: UsageMeter,
    *,
    message_id: uuid.UUID,
    thread_id: uuid.UUID,
    ai_run_ids: Iterable[str] = (),
) -> UsageRecorded:
    """A Smart inbox card was written for a message (completed, held or needs review)."""
    return await meter.record(
        Meter.MESSAGES_ANALYSED,
        1,
        usage_key(Meter.MESSAGES_ANALYSED, "message", message_id),
        feature="smart_inbox",
        subject_type="message_thread",
        subject_id=thread_id,
        ai_run_ids=_uuids(ai_run_ids),
    )


async def assistant_question(
    meter: UsageMeter,
    *,
    answer_id: uuid.UUID,
    conversation_id: uuid.UUID,
    ai_run_ids: Sequence[uuid.UUID] = (),
) -> UsageRecorded:
    """A Purser turn completed (web today; WhatsApp in AG3 and MCP in AG4 call this too)."""
    return await meter.record(
        Meter.ASSISTANT_QUESTIONS,
        1,
        usage_key(Meter.ASSISTANT_QUESTIONS, "purser_answer", answer_id),
        feature="purser",
        subject_type="purser_conversation",
        subject_id=conversation_id,
        ai_run_ids=ai_run_ids,
    )


async def autonomous_action(
    meter: UsageMeter,
    *,
    outbox_item_id: uuid.UUID,
    approval_id: uuid.UUID | None,
    automation: str | None,
) -> UsageRecorded:
    """An automatic approval was dispatched: its undo window had passed, so it was not undone."""
    return await meter.record(
        Meter.AUTONOMOUS_ACTIONS,
        1,
        usage_key(Meter.AUTONOMOUS_ACTIONS, "outbox", outbox_item_id),
        feature=automation,
        subject_type="approval" if approval_id else "outbox",
        subject_id=approval_id or outbox_item_id,
    )


async def tracked_containers(
    meter: UsageMeter,
    *,
    shipment_id: uuid.UUID,
    containers: Iterable[str],
    at: datetime | None = None,
) -> list[UsageRecorded]:
    """Live tracking applied carrier data to these containers: one container-month each, however
    many updates arrive in the month and through however many subscriptions. Container numbers
    enter the key only as opaque tokens."""
    period = await meter.period(at)
    out: list[UsageRecorded] = []
    for number in sorted({c.strip().upper() for c in containers if c and c.strip()}):
        out.append(
            await meter.record(
                Meter.TRACKED_CONTAINERS,
                1,
                usage_key(Meter.TRACKED_CONTAINERS, shipment_id, opaque(number), period),
                feature="live_tracking",
                subject_type="shipment",
                subject_id=shipment_id,
                occurred_at=at,
            )
        )
    return out


# ---------------------------------------------------------------- stubs for AG2-AG4


async def ai_draft(
    meter: UsageMeter,
    *,
    draft_id: uuid.UUID,
    feature: str = "form_drafts",
    subject_type: str | None = None,
    subject_id: uuid.UUID | None = None,
    ai_run_ids: Sequence[uuid.UUID] = (),
) -> UsageRecorded:
    """AG2: "Draft with AI" returned a form, or an AI-worded message or document was proposed
    (one per draft, not per retry of the same draft)."""
    return await meter.record(
        Meter.AI_DRAFTS,
        1,
        usage_key(Meter.AI_DRAFTS, "draft", draft_id),
        feature=feature,
        subject_type=subject_type,
        subject_id=subject_id,
        ai_run_ids=ai_run_ids,
    )


async def voice_minutes(
    meter: UsageMeter,
    *,
    transcript_id: uuid.UUID,
    seconds: Decimal | int,
    subject_type: str | None = None,
    subject_id: uuid.UUID | None = None,
    ai_run_ids: Sequence[uuid.UUID] = (),
) -> UsageRecorded:
    """AG3: a transcription succeeded; minutes rounded up to 0.1."""
    return await meter.record(
        Meter.VOICE_MINUTES,
        minutes_from_seconds(seconds),
        usage_key(Meter.VOICE_MINUTES, "transcript", transcript_id),
        feature="voice_notes",
        subject_type=subject_type,
        subject_id=subject_id,
        ai_run_ids=ai_run_ids,
    )


async def ai_managed_record(
    meter: UsageMeter,
    *,
    record_type: str,
    record_id: uuid.UUID,
    desk: str,
    at: datetime | None = None,
) -> UsageRecorded:
    """AG2: the record has had a desk case open for at least a day this month (the desk runtime
    calls this from its daily wake; one record-month however many desks and wakes)."""
    period = await meter.period(at)
    return await meter.record(
        Meter.AI_MANAGED_RECORDS,
        1,
        usage_key(Meter.AI_MANAGED_RECORDS, record_type, record_id, period),
        feature=desk,
        subject_type=record_type,
        subject_id=record_id,
        occurred_at=at,
    )


async def external_agent_call(
    meter: UsageMeter,
    *,
    call_id: uuid.UUID,
    source: str,
    subject_type: str | None = None,
    subject_id: uuid.UUID | None = None,
) -> UsageRecorded:
    """AG4: an MCP tool call was served (`source="mcp"`) or an A2A task handled (`"a2a"`)."""
    return await meter.record(
        Meter.EXTERNAL_AGENT_CALLS,
        1,
        usage_key(Meter.EXTERNAL_AGENT_CALLS, source, call_id),
        feature="external_agents",
        subject_type=subject_type,
        subject_id=subject_id,
    )


def _uuids(values: Iterable[str]) -> list[uuid.UUID]:
    out: list[uuid.UUID] = []
    for v in values:
        try:
            out.append(uuid.UUID(str(v)))
        except ValueError:
            continue
    return out


# --- #662 template from a sample
async def template_sample(
    meter: UsageMeter,
    *,
    run_id: uuid.UUID,
    template_id: uuid.UUID,
    ai_run_ids: Sequence[uuid.UUID] = (),
) -> UsageRecorded:
    """A designer template was drafted from a sample (one per run, like `ai_draft`; a failed
    run is not counted)."""
    return await meter.record(
        Meter.AI_DRAFTS,
        1,
        usage_key(Meter.AI_DRAFTS, "template_sample", run_id),
        feature="form_drafts",
        subject_type="document_template",
        subject_id=template_id,
        ai_run_ids=ai_run_ids,
    )


# --- end #662
