"""AI suggestions over the service and HTTP (#179, ADR 0080 amendment): evidence is required, accept
runs the applier the twin registered (in the same transaction) and marks the row accepted,
dismiss keeps the reason, a decided suggestion can't be decided again, no status means "clear"
or "final", tenant isolation (RLS) and permissions, and `compliance_assist` in `/ai/features`.
Synthetic data."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.core.constants import ActorType, Role
from app.core.exceptions import PreconditionFailedError, UnprocessableError
from app.core.http import parse_if_match
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.db.session import DbSession, tenant_session
from app.models.ai_suggestion import AISuggestionStatus
from app.models.audit import AuditLog, DomainEvent
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.ai_suggestion import AISuggestionRepository
from app.schemas.ai_suggestion import AISuggestionCreate, AISuggestionRead
from app.services.ai_suggestion_service import (
    AISuggestionService,
    register_applier,
    unregister_applier,
)
from tests.integration.conftest import Workspace

API = "/api/v1"
URL = f"{API}/ai/suggestions"
SUBJECT = "party"  # a known subject kind; the test applier stands in for a twin's
EVIDENCE: list[dict[str, Any]] = [
    {
        "source_type": "document",
        "source_id": str(uuid.UUID(int=1)),
        "quote": "HS 0904.11",
        "locator": {"page": 1},
    }
]
FINANCE_SUBJECT = "invoice"


def system(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


def payload(**kw: Any) -> AISuggestionCreate:
    data: dict[str, Any] = {
        "subject_type": SUBJECT,
        "subject_id": uuid.uuid4(),
        "field": "hs_code",
        "suggested_value": "0904.11",
        "evidence": EVIDENCE,
        "confidence": Decimal("0.9123"),
        "job": "export_control_suggest",
    }
    data.update(kw)
    return AISuggestionCreate.model_validate(data)


async def create(ws: Workspace, **kw: Any) -> AISuggestionRead:
    async with tenant_session(system(ws), ws.sessions) as s:
        service = AISuggestionService(
            system(ws),
            s,
            suggestions=AISuggestionRepository(s),
            audit=AuditRepository(s),
            events=EventRepository(s),
        )
        return await service.create(payload(**kw))


class Applier:
    """A twin's applier: records each call and writes an event in the caller's transaction. With
    `version` set it checks `If-Match` against it, as a versioned record's applier does."""

    def __init__(self) -> None:
        self.calls: list[tuple[uuid.UUID, str | None]] = []
        self.version: int | None = None

    async def __call__(
        self,
        session: DbSession,
        ctx: TenantContext,
        suggestion: AISuggestionRead,
        *,
        if_match: str | None,
    ) -> None:
        self.calls.append((suggestion.id, if_match))
        await EventRepository(session).append(
            ctx,
            type="test.applied",
            subject_type=suggestion.subject_type,
            subject_id=suggestion.subject_id,
            payload={"value": suggestion.suggested_value},
        )
        if self.version is not None and parse_if_match(if_match) != self.version:
            raise PreconditionFailedError("stale")


@pytest.fixture
def applier() -> Iterator[Applier]:
    a = Applier()
    register_applier(SUBJECT, a, decide=Permission.MASTER_WRITE, read=Permission.MASTER_READ)
    try:
        yield a
    finally:
        unregister_applier(SUBJECT)


def ok(r: httpx.Response, code: int = 200) -> dict[str, Any]:
    assert r.status_code == code, r.text
    data: dict[str, Any] = r.json()
    return data


def code_of(r: httpx.Response) -> str:
    body = r.json()
    return str((body.get("details") or {}).get("code") or body.get("code"))


async def events(ws: Workspace, type_: str) -> list[DomainEvent]:
    async with tenant_session(system(ws), ws.sessions) as s:
        return list(
            (await s.execute(select(DomainEvent).where(DomainEvent.type == type_))).scalars()
        )


# ---------------------------------------------------------------- AC1: evidence is required


@pytest.mark.parametrize(
    ("evidence", "code"),
    [([], "ai_suggestion_evidence_required"), ([{}], "ai_suggestion_evidence_invalid")],
)
async def test_a_suggestion_without_evidence_is_refused(
    ws: Workspace, evidence: list[dict[str, Any]], code: str
) -> None:
    with pytest.raises(UnprocessableError) as caught:
        await create(ws, evidence=evidence)
    assert caught.value.details == {"code": code}
    async with tenant_session(system(ws), ws.sessions) as s:
        assert (await s.execute(text("SELECT count(*) FROM ai_suggestions"))).scalar_one() == 0


async def test_the_database_refuses_empty_evidence_too(ws: Workspace) -> None:
    with pytest.raises(DBAPIError):
        async with tenant_session(system(ws), ws.sessions) as s:
            await s.execute(
                text(
                    "INSERT INTO ai_suggestions (id, tenant_id, subject_type, subject_id,"
                    " suggested_value, evidence, confidence, job) VALUES (gen_random_uuid(), :t,"
                    " 'party', gen_random_uuid(), '\"x\"', '[]', 0.5, 'job')"
                ),
                {"t": ws.tenant_id},
            )


@pytest.mark.parametrize(
    ("kw", "code"),
    [
        ({"confidence": Decimal("1.01")}, "ai_suggestion_confidence_invalid"),
        ({"confidence": Decimal("-0.1")}, "ai_suggestion_confidence_invalid"),
        ({"subject_type": "spaceship"}, "ai_suggestion_subject_unknown"),
        ({"evidence": [{"quote": "no source"}]}, "ai_suggestion_evidence_invalid"),
        ({"evidence": [{"source_id": "doc-1"}]}, "ai_suggestion_evidence_invalid"),
        ({"evidence": [{"source_id": "doc-1", "locator": {}}]}, "ai_suggestion_evidence_invalid"),
    ],
)
async def test_other_bad_suggestions_are_refused(
    ws: Workspace, kw: dict[str, Any], code: str
) -> None:
    with pytest.raises(UnprocessableError) as caught:
        await create(ws, **kw)
    assert (caught.value.details or {})["code"] == code


async def test_create_is_open_and_supersedes_the_open_one_for_the_same_field(
    ws: Workspace,
) -> None:
    subject = uuid.uuid4()
    first = await create(ws, subject_id=subject)
    other_field = await create(ws, subject_id=subject, field="eccn")
    second = await create(ws, subject_id=subject)
    assert first.status is AISuggestionStatus.OPEN
    assert second.confidence == Decimal("0.9123")
    async with tenant_session(system(ws), ws.sessions) as s:
        rows = dict((await s.execute(text("SELECT id, status FROM ai_suggestions"))).tuples().all())
    assert rows == {first.id: "superseded", other_field.id: "open", second.id: "open"}
    [created] = [e for e in await events(ws, "ai_suggestion.created") if e.payload["superseded"]]
    assert created.payload["superseded"] == [str(first.id)]


# ---------------------------------------------------------------- AC2: accept and dismiss


async def test_accept_calls_the_applier_and_marks_accepted(
    client: httpx.AsyncClient, ws: Workspace, applier: Applier
) -> None:
    s = await create(ws)
    body = ok(await client.post(f"{URL}/{s.id}/accept", headers=ws.headers()))
    assert body["status"] == "accepted"
    assert body["decided_by"] is not None
    assert body["decided_at"] is not None
    assert applier.calls == [(s.id, None)]
    # The applier wrote in the same transaction; history on the record says who accepted.
    assert len(await events(ws, "test.applied")) == 1
    assert len(await events(ws, "ai_suggestion.accepted")) == 1
    async with tenant_session(system(ws), ws.sessions) as session:
        [audit] = (
            await session.execute(select(AuditLog).where(AuditLog.subject_id == s.subject_id))
        ).scalars()
    assert audit.action == "approve"
    assert audit.changes["ai_suggestion_id"] == str(s.id)


async def test_double_accept_is_409_and_never_reaches_the_record_twice(
    client: httpx.AsyncClient, ws: Workspace, applier: Applier
) -> None:
    s = await create(ws)
    ok(await client.post(f"{URL}/{s.id}/accept", headers=ws.headers()))
    r = await client.post(f"{URL}/{s.id}/accept", headers=ws.headers())
    assert r.status_code == 409
    assert code_of(r) == "ai_suggestion_already_decided"
    r = await client.post(f"{URL}/{s.id}/dismiss", headers=ws.headers(), json={})
    assert r.status_code == 409
    assert len(applier.calls) == 1


async def test_accept_passes_if_match_and_a_refusal_leaves_it_open(
    client: httpx.AsyncClient, ws: Workspace, applier: Applier
) -> None:
    applier.version = 3
    s = await create(ws)
    r = await client.post(f"{URL}/{s.id}/accept", headers={**ws.headers(), "If-Match": 'W/"2"'})
    assert r.status_code == 412
    # Nothing the applier wrote survived, and the suggestion is still open.
    assert await events(ws, "test.applied") == []
    [row] = ok(
        await client.get(URL, headers=ws.headers(), params={"subject_id": str(s.subject_id)})
    )["items"]
    assert row["status"] == "open"
    body = ok(
        await client.post(f"{URL}/{s.id}/accept", headers={**ws.headers(), "If-Match": 'W/"3"'})
    )
    assert body["status"] == "accepted"
    assert applier.calls[-1] == (s.id, 'W/"3"')


async def test_accept_without_an_applier_is_409(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await create(ws, subject_type="shipment")
    r = await client.post(f"{URL}/{s.id}/accept", headers=ws.headers())
    assert r.status_code == 409
    assert code_of(r) == "ai_suggestion_no_applier"


async def test_dismiss_records_the_reason_and_changes_nothing(
    client: httpx.AsyncClient, ws: Workspace, applier: Applier
) -> None:
    s = await create(ws)
    body = ok(
        await client.post(
            f"{URL}/{s.id}/dismiss", headers=ws.headers(), json={"reason": "  wrong chapter  "}
        )
    )
    assert body["status"] == "dismissed"
    assert body["decision_reason"] == "wrong chapter"
    assert body["status_label"] == "Dismissed"
    assert applier.calls == []
    [event] = await events(ws, "ai_suggestion.dismissed")
    assert event.payload["reason"] == "wrong chapter"
    # Without a body, too.
    other = await create(ws)
    assert (
        ok(await client.post(f"{URL}/{other.id}/dismiss", headers=ws.headers()))["decision_reason"]
        is None
    )


async def test_unknown_suggestion_is_404(client: httpx.AsyncClient, ws: Workspace) -> None:
    for verb in ("accept", "dismiss"):
        r = await client.post(f"{URL}/{uuid.uuid4()}/{verb}", headers=ws.headers())
        assert r.status_code == 404
        assert code_of(r) == "ai_suggestion_not_found"


async def test_dismiss_reason_is_validated(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await create(ws)
    r = await client.post(f"{URL}/{s.id}/dismiss", headers=ws.headers(), json={"reason": "x" * 501})
    assert r.status_code == 422
    r = await client.post(f"{URL}/{s.id}/dismiss", headers=ws.headers(), json={"verdict": "clear"})
    assert r.status_code == 422


# ---------------------------------------------------------------- AC3: no "clear" or "final"


def test_no_status_means_clear_or_final() -> None:
    assert {s.value for s in AISuggestionStatus} == {"open", "accepted", "dismissed", "superseded"}
    forbidden = {"clear", "cleared", "final", "approved", "resolved", "confirmed"}
    assert not {s.value for s in AISuggestionStatus} & forbidden
    schema = AISuggestionRead.model_json_schema()
    statuses = set(schema["$defs"]["AISuggestionStatus"]["enum"])
    assert statuses == {s.value for s in AISuggestionStatus}
    assert not {f for f in schema["properties"] if any(w in f for w in forbidden)}


async def test_the_database_refuses_a_clear_status(ws: Workspace) -> None:
    s = await create(ws)
    with pytest.raises(DBAPIError):
        async with tenant_session(system(ws), ws.sessions) as session:
            await session.execute(
                text(
                    # decided_at stays NULL, so only the status CHECK can refuse this.
                    "UPDATE ai_suggestions SET status = 'cleared' WHERE id = :i"
                ),
                {"i": s.id},
            )


# ---------------------------------------------------------------- AC4: list, isolation, roles


async def test_list_filters_and_pages(client: httpx.AsyncClient, ws: Workspace) -> None:
    subject = uuid.uuid4()
    a = await create(ws, subject_id=subject, field="hs_code")
    b = await create(ws, subject_id=subject, field="eccn")
    await create(ws)
    ok(await client.post(f"{URL}/{a.id}/dismiss", headers=ws.headers()))
    page = ok(
        await client.get(
            URL, headers=ws.headers(), params={"subject_type": SUBJECT, "subject_id": str(subject)}
        )
    )
    assert [i["id"] for i in page["items"]] == [str(b.id), str(a.id)]  # newest first
    assert page["items"][0]["evidence"] == EVIDENCE
    opened = ok(
        await client.get(
            URL, headers=ws.headers(), params={"subject_id": str(subject), "status": "open"}
        )
    )
    assert [i["id"] for i in opened["items"]] == [str(b.id)]
    first = ok(await client.get(URL, headers=ws.headers(), params={"limit": 2}))
    assert len(first["items"]) == 2
    assert first["next_cursor"]
    rest = ok(await client.get(URL, headers=ws.headers(), params={"cursor": first["next_cursor"]}))
    assert len(rest["items"]) == 1
    assert (
        await client.get(URL, headers=ws.headers(), params={"status": "clear"})
    ).status_code == 422


async def test_tenant_isolation_on_routes(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, applier: Applier
) -> None:
    mine = await create(ws)
    theirs = await create(other_ws)
    listed = ok(await client.get(URL, headers=ws.headers()))
    assert [i["id"] for i in listed["items"]] == [str(mine.id)]
    for verb in ("accept", "dismiss"):
        r = await client.post(f"{URL}/{theirs.id}/{verb}", headers=ws.headers())
        assert r.status_code == 404
    assert applier.calls == []
    async with tenant_session(system(other_ws), other_ws.sessions) as s:
        status = (
            await s.execute(
                text("SELECT status FROM ai_suggestions WHERE id = :i"), {"i": theirs.id}
            )
        ).scalar_one()
    assert status == "open"


@pytest.mark.parametrize("role", [Role.VIEWER, Role.FINANCE])
async def test_403_without_the_subject_types_decide_permission(
    client: httpx.AsyncClient, ws: Workspace, applier: Applier, role: Role
) -> None:
    s = await create(ws)
    headers = await ws.add_member(role)
    for verb in ("accept", "dismiss"):
        r = await client.post(f"{URL}/{s.id}/{verb}", headers=headers)
        assert r.status_code == 403, (role, verb)
    # Reading needs only the subject type's read permission (`master:read` for parties here).
    assert ok(await client.get(URL, headers=headers))["items"]
    assert applier.calls == []


async def test_operations_can_decide(
    client: httpx.AsyncClient, ws: Workspace, applier: Applier
) -> None:
    s = await create(ws)
    headers = await ws.add_member(Role.OPERATIONS)
    assert ok(await client.post(f"{URL}/{s.id}/accept", headers=headers))["status"] == "accepted"


@pytest.fixture
def finance_applier() -> Iterator[Applier]:
    a = Applier()
    register_applier(
        FINANCE_SUBJECT, a, decide=Permission.FINANCE_WRITE, read=Permission.FINANCE_READ
    )
    try:
        yield a
    finally:
        unregister_applier(FINANCE_SUBJECT)


async def test_finance_decides_a_finance_subject_and_operations_cannot(
    client: httpx.AsyncClient, ws: Workspace, finance_applier: Applier
) -> None:
    s = await create(ws, subject_type=FINANCE_SUBJECT, field="amount", suggested_value="100.00")
    operations = await ws.add_member(Role.OPERATIONS)
    for verb in ("accept", "dismiss"):
        r = await client.post(f"{URL}/{s.id}/{verb}", headers=operations)
        # Operations can't read invoices either, so the suggestion doesn't exist for them.
        assert r.status_code == 404, (verb, r.text)
    assert ok(await client.get(URL, headers=operations))["items"] == []
    finance = await ws.add_member(Role.FINANCE)
    body = ok(await client.post(f"{URL}/{s.id}/accept", headers=finance))
    assert body["status"] == "accepted"
    assert finance_applier.calls == [(s.id, None)]


async def test_read_but_not_decide_is_403(
    client: httpx.AsyncClient, ws: Workspace, finance_applier: Applier
) -> None:
    # A rule whose read permission operations holds but whose decide permission it doesn't.
    unregister_applier(FINANCE_SUBJECT)
    register_applier(
        FINANCE_SUBJECT,
        finance_applier,
        decide=Permission.FINANCE_WRITE,
        read=Permission.TRADE_READ,
    )
    s = await create(ws, subject_type=FINANCE_SUBJECT)
    operations = await ws.add_member(Role.OPERATIONS)
    r = await client.post(f"{URL}/{s.id}/accept", headers=operations)
    assert r.status_code == 403
    assert code_of(r) == "ai_suggestion_forbidden"
    assert finance_applier.calls == []


async def test_a_viewer_doesnt_see_subject_types_they_cant_read(
    client: httpx.AsyncClient, ws: Workspace, applier: Applier, finance_applier: Applier
) -> None:
    party = await create(ws)
    await create(ws, subject_type=FINANCE_SUBJECT)
    viewer = await ws.add_member(Role.VIEWER)
    listed = ok(await client.get(URL, headers=viewer))
    assert [i["id"] for i in listed["items"]] == [str(party.id)]
    filtered = ok(await client.get(URL, headers=viewer, params={"subject_type": FINANCE_SUBJECT}))
    assert filtered["items"] == []
    # The owner sees both.
    assert len(ok(await client.get(URL, headers=ws.headers()))["items"]) == 2


# ---------------------------------------------------------------- AC5: the switch


async def test_compliance_assist_is_in_ai_features(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    body = ok(await client.get(f"{API}/ai/features", headers=ws.headers()))
    [feature] = [f for f in body["features"] if f["key"] == "compliance_assist"]
    assert feature["enabled"] is True
    assert feature["manual"]
    r = await client.put(
        f"{API}/ai/features/compliance_assist", headers=ws.headers(), json={"enabled": False}
    )
    assert r.status_code == 200, r.text
    body = ok(await client.get(f"{API}/ai/features", headers=ws.headers()))
    [feature] = [f for f in body["features"] if f["key"] == "compliance_assist"]
    assert feature["enabled"] is False
    assert feature["reason"] == "feature_off_for_workspace"
