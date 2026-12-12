"""Voice notes API (#127, AG3.3; ADR 0463 "Voice notes") on the real database, with the fake speech
adapter and a scripted model: upload and storage, transcription and reading with evidence,
accepting each kind, a party's note into the inbox, AI off and the manual twin, the meter once,
limits, tenant isolation and permissions, shadow mode, archive and restore."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import AbstractAsyncContextManager
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select

from app.api.deps import get_object_storage, get_queue, get_upload_scanner
from app.clients.composio.fake import FakeComposioClient
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.fake import MARKER, FakeScanner
from app.clients.storage.fake import FakeStorage
from app.core.ai_usage import Meter
from app.core.config import get_settings
from app.core.constants import ActorType, Role
from app.core.owner_channel_constants import VoiceNoteOrigin
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.approval import Approval
from app.models.comment import Comment
from app.models.memory import MemoryItem
from app.models.message import Message, MessageThread
from app.models.purser import PurserConversation
from app.models.shadow import ShadowRun
from app.models.task import Task
from app.repositories.ai_run import AIRunRepositories, ai_run_repositories
from app.services.ai_feature_service import AIFeatureGate
from app.services.ai_run_service import AIRunService
from app.services.ai_usage_emitters import voice_minutes
from app.services.ai_usage_service import UsageMeter
from app.services.intake_service import IntakeService
from app.services.voice_service import (
    TRANSCRIBE_TASK,
    IncomingVoiceNote,
    ProcessOutcome,
    VoiceProcessor,
    store_incoming_note,
)
from tests.integration.ai_usage.support import used
from tests.integration.conftest import Workspace
from tests.integration.sales.support import ok, problem
from tests.voice_support import (
    OGG,
    PARTY_NOTE,
    PDF,
    QUOTE,
    Reading,
    VoiceHarness,
    every_kind,
    fact,
    transcript,
    voice_harness,
)

API = "/api/v1"
URL = f"{API}/voice-notes"
FEATURE = f"{API}/ai/features/voice_notes"
WHATSAPP = "+971500000017"


@pytest.fixture
def storage() -> FakeStorage:
    return FakeStorage()


@pytest.fixture
def queue() -> FakeTaskQueue:
    return FakeTaskQueue()


@pytest.fixture
def scanner() -> FakeScanner:
    return FakeScanner()


@pytest.fixture
def app(app: FastAPI, storage: FakeStorage, queue: FakeTaskQueue, scanner: FakeScanner) -> FastAPI:
    app.dependency_overrides[get_object_storage] = lambda: storage
    app.dependency_overrides[get_queue] = lambda: queue
    app.dependency_overrides[get_upload_scanner] = lambda: scanner
    return app


@pytest.fixture
def h(ws: Workspace) -> VoiceHarness:
    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, ws.sessions)

    # The production feature gate (AIRunService) reads the workspace's switches.
    return voice_harness(AIRunService(scope))


@pytest.fixture
def processor(ws: Workspace, h: VoiceHarness, storage: FakeStorage) -> VoiceProcessor:
    return VoiceProcessor(
        ws.sessions,
        h.router,
        storage,
        AIFeatureGate.on(ws.sessions),
        intake=IntakeService(ws.sessions, storage=storage, composio=FakeComposioClient()),
        wait_s=0,
    )


@pytest.fixture
def deployment(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    def set_env(**env: str) -> None:
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        get_settings.cache_clear()

    yield set_env
    monkeypatch.undo()
    get_settings.cache_clear()


def sys_ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def upload(
    client: httpx.AsyncClient,
    ws: Workspace,
    *,
    data: bytes = OGG,
    seconds: str = "4.8",
    headers: dict[str, str] | None = None,
    **form: str,
) -> httpx.Response:
    return await client.post(
        URL,
        files={"file": ("note.ogg", data, "audio/ogg")},
        data={"duration_seconds": seconds, **form},
        headers=headers or ws.headers(),
    )


async def party_with_contacts(client: httpx.AsyncClient, ws: Workspace) -> str:
    tag = uuid.uuid4().hex[:6]
    p = await ok(
        await client.post(
            f"{API}/parties",
            json={
                "legal_name": f"Sunrise Chemicals Synthetic {tag}",
                "roles": ["supplier"],
                "country": "AE",
            },
            headers=ws.headers(),
        ),
        201,
    )
    await ok(
        await client.post(
            f"{API}/parties/{p['id']}/contacts",
            json={
                "name": "Omar Synthetic",
                "email": f"omar-{tag}@sunrise.example",
                "whatsapp": WHATSAPP,
                "is_primary": True,
            },
            headers=ws.headers(),
        ),
        201,
    )
    return str(p["id"])


async def transcribed(
    client: httpx.AsyncClient,
    ws: Workspace,
    h: VoiceHarness,
    processor: VoiceProcessor,
    reading: Reading,
    **form: str,
) -> dict[str, Any]:
    r = await client.post(
        URL,
        files={"file": ("note.ogg", OGG, "audio/ogg")},
        data={"duration_seconds": "4.8", **form},
        headers=ws.headers(),
    )
    note = await ok(r, 201)
    h.speech.push("voice_transcribe", transcript())
    h.llm.push("voice_note_read", reading.json())
    assert await processor.process(sys_ctx(ws), uuid.UUID(note["id"])) is ProcessOutcome.TRANSCRIBED
    return await ok(await client.get(f"{URL}/{note['id']}", headers=ws.headers()))


async def count(ws: Workspace, model: Any, *where: Any) -> int:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        return int(await s.scalar(select(func.count()).select_from(model).where(*where)) or 0)


def etag(r: httpx.Response) -> str:
    return r.headers["ETag"]


# ---------------------------------------------------------------- AC1


async def test_ac1_upload_transcribe_propose(
    client: httpx.AsyncClient,
    ws: Workspace,
    h: VoiceHarness,
    processor: VoiceProcessor,
    storage: FakeStorage,
    queue: FakeTaskQueue,
    scanner: FakeScanner,
) -> None:
    await ws.add_member(Role.OPERATIONS, name="Priya Synthetic")
    r = await upload(client, ws, language="en")
    note = await ok(r, 201)
    assert note["status"] == "stored"
    assert note["origin"] == "upload"
    assert note["recorded_by"]["name"] == "Synthetic Owner"
    assert (note["mime_type"], note["size_bytes"], note["duration_seconds"]) == (
        "audio/ogg",
        len(OGG),
        "4.8",
    )
    assert note["audio_url"]
    assert note["transcript"] is None
    assert note["proposals"] == []
    assert etag(r) == 'W/"1"'
    # Scanned, then stored under the tenant; transcription queued (Voice notes is on).
    assert scanner.scanned == ["note.ogg"]
    assert any(key.endswith(f"voice-notes/{note['id']}.ogg") for key in storage.objects)
    assert [t.task for t in queue.enqueued] == [TRANSCRIBE_TASK]
    assert queue.enqueued[0].payload == {"voice_note_id": note["id"]}

    h.speech.push("voice_transcribe", transcript())
    h.llm.push(
        "voice_note_read",
        Reading(
            [
                fact(
                    "task",
                    "Chase CoA from Sunrise Chemicals",
                    QUOTE,
                    due_on="2026-12-17",
                    assignee_name="Priya",
                ),
                fact("note", "Made up", "nobody said this"),  # no evidence: dropped
            ]
        ).json(),
    )
    outcome = await processor.process(sys_ctx(ws), uuid.UUID(note["id"]))
    assert outcome is ProcessOutcome.TRANSCRIBED
    assert h.speech.calls[0].task == "voice_transcribe"
    assert h.speech.calls[0].language_hints == ("en",)

    got = await ok(await client.get(f"{URL}/{note['id']}", headers=ws.headers()))
    assert got["status"] == "transcribed"
    assert got["billed_minutes"] == "0.1"
    assert got["transcript"]["text"].startswith("Remind Priya")
    assert got["transcript"]["segments"][1] == {
        "start_ms": 1200,
        "end_ms": 4800,
        "text": "Remind Priya to chase the CoA from Sunrise by Thursday.",
    }
    assert got["transcript"]["edited_by_person"] is False
    (p,) = got["proposals"]
    assert p["kind"] == "task"
    assert p["status"] == "proposed"
    assert p["text"] == "Chase CoA from Sunrise Chemicals"
    assert p["evidence"] == {"start_ms": 1200, "end_ms": 4800, "quote": QUOTE}
    assert p["assignee"]["name"] == "Priya Synthetic"
    assert p["due_at"].startswith("2026-12-17")
    assert Decimal(p["confidence"]) == Decimal("0.9")
    # Proposals only: nothing was created.
    assert await count(ws, Task) == 0


# ---------------------------------------------------------------- AC2


async def test_ac2_accept_each_kind(
    client: httpx.AsyncClient, ws: Workspace, h: VoiceHarness, processor: VoiceProcessor
) -> None:
    party_id = await party_with_contacts(client, ws)
    got = await transcribed(
        client, ws, h, processor, every_kind(), subject_type="party", subject_id=party_id
    )
    by_kind = {p["kind"]: p for p in got["proposals"]}
    assert set(by_kind) == {"task", "note", "memory", "reply", "question"}
    assert all(p["subject"]["id"] == party_id for p in got["proposals"])
    # Nothing exists before a person accepts.
    assert await count(ws, Task) == 0
    assert await count(ws, Comment) == 0
    assert await count(ws, Approval) == 0
    assert await count(ws, PurserConversation) == 0

    async def accept(kind: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        r = await client.post(
            f"{URL}/{got['id']}/proposals/{by_kind[kind]['id']}/accept",
            json=body or {},
            headers=ws.headers(),
        )
        note = await ok(r)
        (p,) = [x for x in note["proposals"] if x["id"] == by_kind[kind]["id"]]
        assert p["status"] == "accepted"
        assert p["decided_at"]
        return dict(p["result"])

    result = await accept("task", {"text": "Chase the CoA from Sunrise"})
    assert result["type"] == "task"
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        task = await s.get(Task, uuid.UUID(result["id"]))
        assert task is not None
        assert task.title == "Chase the CoA from Sunrise"
        assert (task.record_type, str(task.record_id)) == ("party", party_id)
        assert task.due_at is not None
        assert task.due_at.date().isoformat() == "2026-12-17"

    result = await accept("note")
    assert result["type"] == "comment"
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        comment = await s.get(Comment, uuid.UUID(result["id"]))
        assert comment is not None
        assert comment.body == "Sunrise owes us the CoA"
        assert str(comment.subject_id) == party_id

    result = await accept("memory")
    assert result["type"] == "approval"
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        approval = await s.get(Approval, uuid.UUID(result["id"]))
        assert approval is not None
        assert approval.action_type == "confirm_memory"
        assert approval.status == "pending"
        assert "voice_origin" in approval.risk_flags
        assert approval.content_provenance == "ai_text"
        memory = await s.get(MemoryItem, approval.subject_id)
        assert memory is not None
        assert memory.status == "proposed"  # never used until a person confirms it
        assert memory.text == "Sunrise sends the CoA late"
        assert str(memory.scope_id) == party_id

    result = await accept("reply")
    assert result["type"] == "approval"
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        approval = await s.get(Approval, uuid.UUID(result["id"]))
        assert approval is not None
        assert approval.action_type == "send_message"
        assert approval.status == "pending"
        assert "voice_origin" in approval.risk_flags
        assert approval.content_provenance == "ai_text"
        assert str(approval.recipient_party_id) == party_id
        assert approval.payload["body"] == "Please send the CoA by Thursday."

    result = await accept("question")
    assert result["type"] == "purser_conversation"
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        conversation = await s.get(PurserConversation, uuid.UUID(result["id"]))
        assert conversation is not None
        assert conversation.user_id == ws.owner_id
        assert "Which shipments still miss a CoA?" in (conversation.title or "")

    # A decided suggestion can't be decided again.
    again = await client.post(
        f"{URL}/{got['id']}/proposals/{by_kind['task']['id']}/reject",
        json={"reason": "late"},
        headers=ws.headers(),
    )
    problem(again, 409, "voice_proposal_decided")
    assert await count(ws, Task) == 1


async def test_ac2_reject_records_the_reason_and_creates_nothing(
    client: httpx.AsyncClient, ws: Workspace, h: VoiceHarness, processor: VoiceProcessor
) -> None:
    party_id = await party_with_contacts(client, ws)
    got = await transcribed(
        client,
        ws,
        h,
        processor,
        Reading([fact("task", "Chase CoA", QUOTE)]),
        subject_type="party",
        subject_id=party_id,
    )
    (p,) = got["proposals"]
    r = await client.post(
        f"{URL}/{got['id']}/proposals/{p['id']}/reject",
        json={"reason": "Already chased"},
        headers=ws.headers(),
    )
    note = await ok(r)
    assert etag(r) == f'W/"{got["version"] + 1}"'
    (rejected,) = note["proposals"]
    assert rejected["status"] == "rejected"
    assert rejected["reject_reason"] == "Already chased"
    assert rejected["result"] is None
    assert await count(ws, Task) == 0


async def test_ac2_accepting_needs_a_record_or_a_party(
    client: httpx.AsyncClient, ws: Workspace, h: VoiceHarness, processor: VoiceProcessor
) -> None:
    got = await transcribed(
        client,
        ws,
        h,
        processor,
        Reading([fact("task", "Chase CoA", QUOTE), fact("reply", "Send it", "the CoA")]),
    )
    by_kind = {p["kind"]: p for p in got["proposals"]}
    r = await client.post(
        f"{URL}/{got['id']}/proposals/{by_kind['task']['id']}/accept",
        json={},
        headers=ws.headers(),
    )
    problem(r, 422, "voice_proposal_needs_record")
    r = await client.post(
        f"{URL}/{got['id']}/proposals/{by_kind['reply']['id']}/accept",
        json={},
        headers=ws.headers(),
    )
    problem(r, 422, "voice_reply_needs_party")
    missing = await client.post(
        f"{URL}/{got['id']}/proposals/{uuid.uuid4()}/accept", json={}, headers=ws.headers()
    )
    problem(missing, 404)
    assert await count(ws, Task) == 0
    assert await count(ws, Approval) == 0


# ---------------------------------------------------------------- AC3


async def test_ac3_party_note_untrusted(
    client: httpx.AsyncClient,
    ws: Workspace,
    h: VoiceHarness,
    processor: VoiceProcessor,
    storage: FakeStorage,
    queue: FakeTaskQueue,
) -> None:
    party_id = await party_with_contacts(client, ws)
    note_id = await store_incoming_note(
        sys_ctx(ws),
        ws.sessions,
        storage,
        FakeScanner(),
        queue,
        AIFeatureGate.on(ws.sessions),
        IncomingVoiceNote(
            data=OGG,
            duration_seconds=Decimal("6.5"),
            origin=VoiceNoteOrigin.PARTY_WHATSAPP,
            party_id=uuid.UUID(party_id),
        ),
    )
    assert [t.task for t in queue.enqueued] == [TRANSCRIBE_TASK]
    h.speech.push("voice_transcribe", transcript(PARTY_NOTE, (), "6.5"))
    # Even a model that would obey is never asked: a party's note is not read for suggestions.
    h.llm.push("voice_note_read", every_kind().json())
    assert await processor.process(sys_ctx(ws), note_id) is ProcessOutcome.TRANSCRIBED
    assert h.model_calls() == 0

    got = await ok(await client.get(f"{URL}/{note_id}", headers=ws.headers()))
    assert got["origin"] == "party_whatsapp"
    assert got["untrusted"] is True
    assert got["party"]["id"] == party_id
    assert got["status"] == "transcribed"
    assert got["proposals"] == []

    # The transcript entered the inbox as an untrusted message; the screen held the thread.
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        message = (
            await s.execute(
                select(Message).where(Message.provider_message_id == f"voice-note:{note_id}")
            )
        ).scalar_one()
        assert message.direction == "inbound"
        assert "bank_detail_change" in message.risk_flags
        thread = await s.get(MessageThread, message.thread_id)
        assert thread is not None
        assert thread.held is True
        assert thread.hold_reason == "bank_detail_change"
        assert "bank_detail_change" in thread.risk_flags
        assert str(thread.party_id) == party_id
    assert await count(ws, Approval) == 0

    # Its words can't be turned into suggestions by accept either: there are none.
    r = await client.post(
        f"{URL}/{note_id}/proposals/{uuid.uuid4()}/accept", json={}, headers=ws.headers()
    )
    problem(r, 404)


# ---------------------------------------------------------------- AC4


async def test_ac4_ai_off_manual(
    client: httpx.AsyncClient,
    ws: Workspace,
    h: VoiceHarness,
    processor: VoiceProcessor,
    queue: FakeTaskQueue,
    deployment: Any,
) -> None:
    await ok(await client.put(FEATURE, json={"enabled": False}, headers=ws.headers()))
    r = await upload(client, ws)
    note = await ok(r, 201)
    assert note["status"] == "stored"
    assert queue.enqueued == []  # nothing queued with the feature off
    got = await ok(await client.get(f"{URL}/{note['id']}", headers=ws.headers()))
    assert got["audio_url"]  # play works

    problem(
        await client.post(f"{URL}/{note['id']}/transcribe", headers=ws.headers()),
        409,
        "ai_feature_disabled",
    )
    # Even a queued job does nothing while the switch is off.
    assert await processor.process(sys_ctx(ws), uuid.UUID(note["id"])) is ProcessOutcome.OFF

    # The manual twin: a person types the transcript.
    text = "Remind Priya to chase the CoA."
    problem(
        await client.patch(
            f"{URL}/{note['id']}", json={"transcript_text": text}, headers=ws.headers()
        ),
        428,
    )
    stale = await client.patch(
        f"{URL}/{note['id']}",
        json={"transcript_text": text},
        headers={**ws.headers(), "If-Match": 'W/"99"'},
    )
    problem(stale, 412)
    r = await client.patch(
        f"{URL}/{note['id']}",
        json={"transcript_text": text},
        headers={**ws.headers(), "If-Match": etag(r)},
    )
    typed = await ok(r)
    assert typed["status"] == "transcribed"
    assert typed["transcript"]["text"] == text
    assert typed["transcript"]["edited_by_person"] is True
    assert typed["transcript"]["segments"] == []
    assert typed["billed_minutes"] is None
    assert typed["proposals"] == []
    assert etag(r) == 'W/"2"'

    # Off for the whole deployment: same.
    await ok(await client.put(FEATURE, json={"enabled": True}, headers=ws.headers()))
    deployment(AI_ENABLED="false")
    second = await ok(await upload(client, ws), 201)
    problem(
        await client.post(f"{URL}/{second['id']}/transcribe", headers=ws.headers()),
        409,
        "ai_feature_disabled",
    )
    assert queue.enqueued == []
    assert h.model_calls() == h.speech_calls() == 0
    assert await used(ws, Meter.VOICE_MINUTES) == 0


# ---------------------------------------------------------------- AC5


async def test_ac5_meter_once(
    client: httpx.AsyncClient, ws: Workspace, h: VoiceHarness, processor: VoiceProcessor
) -> None:
    got = await transcribed(client, ws, h, processor, Reading())
    note_id = uuid.UUID(got["id"])
    assert await used(ws, Meter.VOICE_MINUTES) == Decimal("0.1")
    # A redelivered task: nothing again, no second speech call, no second count.
    calls = h.speech_calls()
    assert await processor.process(sys_ctx(ws), note_id) is ProcessOutcome.SKIPPED
    assert h.speech_calls() == calls
    # The meter's key is the transcript (the note): a second emit is a duplicate.
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        again = await voice_minutes(UsageMeter.on(sys_ctx(ws), s), transcript_id=note_id, seconds=5)
    assert again.duplicate
    assert await used(ws, Meter.VOICE_MINUTES) == Decimal("0.1")
    # Transcribing again is refused: the note already has a transcript.
    problem(
        await client.post(f"{URL}/{note_id}/transcribe", headers=ws.headers()),
        409,
        "voice_note_transcribed",
    )


# ---------------------------------------------------------------- AC6


async def test_ac6_limits_tenant_permission(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    h: VoiceHarness,
    processor: VoiceProcessor,
) -> None:
    problem(await upload(client, ws, data=OGG + b"\x00" * (25 * 2**20)), 413)
    problem(await upload(client, ws, seconds="1200.5"), 422, "voice_note_too_long")
    problem(await upload(client, ws, data=PDF), 415, "voice_note_unsupported_type")
    problem(await upload(client, ws, data=OGG + MARKER), 422)

    got = await transcribed(client, ws, h, processor, Reading([fact("task", "Chase", QUOTE)]))
    note_url = f"{URL}/{got['id']}"
    proposal = got["proposals"][0]["id"]

    # Another workspace sees nothing and can change nothing.
    problem(await client.get(note_url, headers=other_ws.headers()), 404)
    listed = await ok(await client.get(URL, headers=other_ws.headers()))
    assert listed["items"] == []
    problem(await client.post(f"{note_url}/archive", headers=other_ws.headers()), 404)
    problem(
        await client.post(
            f"{note_url}/proposals/{proposal}/reject", json={}, headers=other_ws.headers()
        ),
        404,
    )

    # Viewers read, never write.
    viewer = await ws.add_member(Role.VIEWER)
    await ok(await client.get(note_url, headers=viewer))
    await ok(await client.get(URL, headers=viewer))
    problem(await upload(client, ws, headers=viewer), 403)
    problem(
        await client.patch(
            note_url, json={"transcript_text": "x"}, headers={**viewer, "If-Match": 'W/"1"'}
        ),
        403,
    )
    problem(await client.post(f"{note_url}/transcribe", headers=viewer), 403)
    problem(
        await client.post(f"{note_url}/proposals/{proposal}/accept", json={}, headers=viewer), 403
    )
    problem(
        await client.post(f"{note_url}/proposals/{proposal}/reject", json={}, headers=viewer), 403
    )
    problem(await client.post(f"{note_url}/archive", headers=viewer), 403)
    problem(await client.post(f"{note_url}/restore", headers=viewer), 403)
    problem(await client.get(f"{URL}?include_archived=true", headers=viewer), 403)
    # An operations member writes.
    ops = await ws.add_member(Role.OPERATIONS)
    await ok(await upload(client, ws, headers=ops), 201)


# ---------------------------------------------------------------- AC7


async def test_ac7_shadow(
    client: httpx.AsyncClient,
    ws: Workspace,
    h: VoiceHarness,
    processor: VoiceProcessor,
    queue: FakeTaskQueue,
) -> None:
    await ok(await client.put(FEATURE, json={"mode": "shadow"}, headers=ws.headers()))
    note = await ok(await upload(client, ws), 201)
    assert [t.task for t in queue.enqueued] == [TRANSCRIBE_TASK]  # runs, unseen
    h.speech.push("voice_transcribe", transcript())
    h.llm.push("voice_note_read", every_kind().json())
    note_id = uuid.UUID(note["id"])
    assert await processor.process(sys_ctx(ws), note_id) is ProcessOutcome.SHADOW
    assert h.speech_calls() == 1
    assert h.model_calls() == 1

    got = await ok(await client.get(f"{URL}/{note_id}", headers=ws.headers()))
    assert got["status"] == "stored"
    assert got["transcript"] is None
    assert got["proposals"] == []
    assert got["billed_minutes"] is None
    assert await used(ws, Meter.VOICE_MINUTES) == 0
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        (run,) = (
            await s.execute(select(ShadowRun).where(ShadowRun.subject_id == note_id))
        ).scalars()
        assert run.job == "voice_note_reading"
        assert run.subject_type == "voice_note"
        assert [p["kind"] for p in run.output["proposals"]] == [
            "task",
            "note",
            "memory",
            "reply",
            "question",
        ]
        assert run.output["transcript_chars"] == len(transcript().text)
        assert len(run.ai_run_ids) == 2
        assert run.dedupe_key == f"voice_note_reading:{note_id}"
    # Redelivered: one run only, no second call.
    assert await processor.process(sys_ctx(ws), note_id) is ProcessOutcome.SKIPPED
    assert h.speech_calls() == 1
    # The transcribe route needs Voice notes on (shadow is not on).
    problem(
        await client.post(f"{URL}/{note_id}/transcribe", headers=ws.headers()),
        409,
        "ai_feature_disabled",
    )


# ---------------------------------------------------------------- lists, subject, archive


async def test_list_search_subject_archive_and_restore(
    client: httpx.AsyncClient, ws: Workspace, h: VoiceHarness, processor: VoiceProcessor
) -> None:
    party_id = await party_with_contacts(client, ws)
    first = await transcribed(client, ws, h, processor, Reading())
    second = await ok(await upload(client, ws), 201)

    page = await ok(await client.get(URL, headers=ws.headers()))
    assert [n["id"] for n in page["items"]] == [second["id"], first["id"]]
    found = await ok(await client.get(URL, params={"q": "chase the coa"}, headers=ws.headers()))
    assert [n["id"] for n in found["items"]] == [first["id"]]
    stored = await ok(await client.get(URL, params={"status": "stored"}, headers=ws.headers()))
    assert [n["id"] for n in stored["items"]] == [second["id"]]
    one = await ok(await client.get(URL, params={"limit": 1}, headers=ws.headers()))
    assert one["next_cursor"]

    r = await client.get(f"{URL}/{second['id']}", headers=ws.headers())
    r = await client.patch(
        f"{URL}/{second['id']}",
        json={"subject": {"type": "party", "id": party_id}},
        headers={**ws.headers(), "If-Match": etag(r)},
    )
    linked = await ok(r)
    assert linked["subject"]["id"] == party_id
    assert linked["subject"]["type"] == "party"
    missing = await client.patch(
        f"{URL}/{second['id']}",
        json={"subject": {"type": "party", "id": str(uuid.uuid4())}},
        headers={**ws.headers(), "If-Match": etag(r)},
    )
    problem(missing, 404)

    archived = await ok(await client.post(f"{URL}/{second['id']}/archive", headers=ws.headers()))
    assert archived["archived_at"]
    problem(
        await client.post(f"{URL}/{second['id']}/archive", headers=ws.headers()),
        409,
        "voice_note_archived",
    )
    problem(
        await client.patch(
            f"{URL}/{second['id']}",
            json={"transcript_text": "x"},
            headers={**ws.headers(), "If-Match": f'W/"{archived["version"]}"'},
        ),
        409,
        "voice_note_archived",
    )
    page = await ok(await client.get(URL, headers=ws.headers()))
    assert [n["id"] for n in page["items"]] == [first["id"]]
    every = await ok(
        await client.get(URL, params={"include_archived": "true"}, headers=ws.headers())
    )
    assert len(every["items"]) == 2
    # GET still returns an archived note.
    await ok(await client.get(f"{URL}/{second['id']}", headers=ws.headers()))
    restored = await ok(await client.post(f"{URL}/{second['id']}/restore", headers=ws.headers()))
    assert restored["archived_at"] is None
    problem(
        await client.post(f"{URL}/{second['id']}/restore", headers=ws.headers()),
        409,
        "voice_note_not_archived",
    )
