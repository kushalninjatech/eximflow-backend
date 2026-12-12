"""Cases over HTTP (BM-168): numbering and the response target, opening a case from an inbox
conversation, the status workflow, the overdue alert, links to trade records, tenant isolation and
permissions. Synthetic data."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.case import CaseSettings
from app.models.membership import Membership
from app.models.message import MessageThread
from app.models.notification import Notification
from app.models.outbox import Timer
from app.models.user import User
from app.services.timer_dispatch_service import TimerDispatchService
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import ctx
from tests.integration.payments.support import API, NOW, customer, if_match, ok, receivable

CASES = f"{API}/cases"
SETTINGS = f"{API}/settings/cases"


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):  # 2026-12-01 10:00 UTC
        yield


def payload(party_id: str, **kw: Any) -> dict[str, Any]:
    return {
        "party_id": party_id,
        "category": "documents",
        "priority": "normal",
        "subject": "Correct consignee on BL draft",
        **kw,
    }


async def make_case(
    client: httpx.AsyncClient, ws: Workspace, party_id: str, **kw: Any
) -> dict[str, Any]:
    return ok(await client.post(CASES, json=payload(party_id, **kw), headers=ws.headers()), 201)


async def move(
    client: httpx.AsyncClient, ws: Workspace, case: dict[str, Any], to: str, note: str | None = None
) -> httpx.Response:
    body: dict[str, Any] = {"to": to}
    if note is not None:
        body["resolution_note"] = note
    return await client.post(
        f"{CASES}/{case['id']}/transitions",
        json=body,
        headers=if_match(ws.headers(), case["version"]),
    )


async def thread_for(ws: Workspace, party_id: str | None, **kw: Any) -> uuid.UUID:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        thread = MessageThread(
            tenant_id=ws.tenant_id,
            channel="email",
            provider="gmail",
            subject="Wrong consignee on the draft BL",
            party_id=uuid.UUID(party_id) if party_id else None,
            **kw,
        )
        s.add(thread)
        await s.flush()
        return thread.id


async def member_id(ws: Workspace, name: str) -> str:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        # Users are global (not tenant data): scope the name to this workspace's members, or a
        # same-named member from another test file on the same worker database matches too.
        stmt = (
            select(User.id)
            .join(Membership, Membership.user_id == User.id)
            .where(User.full_name == name, Membership.tenant_id == ws.tenant_id)
        )
        return str((await s.execute(stmt)).scalar_one())


async def timers_of(ws: Workspace, case_id: str) -> list[Timer]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        stmt = select(Timer).where(Timer.subject_id == uuid.UUID(case_id)).order_by(Timer.due_at)
        return list((await s.execute(stmt)).scalars())


# ---------------------------------------------------------------- AC1


async def test_ac1_urgent_case_is_numbered_and_due_in_four_hours(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    party_id = await customer(client, ws)
    r = await client.post(
        CASES,
        json=payload(party_id, priority="urgent", category="payment"),
        headers={**ws.headers(), "Idempotency-Key": "case-1"},
    )
    made = ok(r, 201)
    assert r.headers["ETag"] == 'W/"1"'
    assert made["ref"] == "CASE-26-0001"
    assert (made["status"], made["source"], made["version"]) == ("open", "manual", 1)
    assert made["due_at"] == "2026-12-01T14:00:00Z"
    assert made["overdue"] is False
    assert made["party_name"].startswith("Rhein Chemie Synthetic GmbH")
    assert (made["owner_id"], made["owner_name"]) == (str(ws.owner_id), "Synthetic Owner")
    # The same key answers the same case: nothing new is numbered.
    again = ok(
        await client.post(
            CASES,
            json=payload(party_id, priority="urgent", category="payment"),
            headers={**ws.headers(), "Idempotency-Key": "case-1"},
        ),
        201,
    )
    assert again["id"] == made["id"]
    second = await make_case(client, ws, party_id)
    assert second["ref"] == "CASE-26-0002"
    # Normal: two days by default.
    assert second["due_at"] == "2026-12-03T10:00:00Z"


async def test_ac1_response_targets_are_a_workspace_setting(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    party_id = await customer(client, ws)
    got = ok(await client.get(SETTINGS, headers=ws.headers()))
    assert got["response_hours"] == {"urgent": 4, "high": 24, "normal": 48, "low": 120}
    put = await client.put(SETTINGS, json={"response_hours": {"urgent": 2}}, headers=ws.headers())
    assert ok(put)["response_hours"]["urgent"] == 2
    assert ok(put)["response_hours"]["high"] == 24
    made = await make_case(client, ws, party_id, priority="urgent")
    assert made["due_at"] == "2026-12-01T12:00:00Z"
    # Changing the priority recomputes the target from now and re-arms the timer.
    changed = ok(
        await client.patch(
            f"{CASES}/{made['id']}",
            json={"priority": "low"},
            headers=if_match(ws.headers(), made["version"]),
        )
    )
    assert changed["due_at"] == "2026-12-08T10:00:00Z"  # five working days: the weekend is skipped
    assert [(t.status) for t in await timers_of(ws, made["id"])].count("pending") == 1
    # Only people who manage settings may change targets; bad hours are refused.
    ops = await ws.add_member(Role.OPERATIONS)
    assert (
        await client.put(SETTINGS, json={"response_hours": {"low": 5}}, headers=ops)
    ).status_code == 403
    assert (await client.get(SETTINGS, headers=ops)).status_code == 200
    bad = await client.put(SETTINGS, json={"response_hours": {"low": 0}}, headers=ws.headers())
    assert bad.status_code == 422


async def test_ac1_response_time_counts_working_hours_only(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """Weekends and the country's public holidays do not count (ADR 0280); the workspace is in
    India, where 25 December is a holiday."""
    party_id = await customer(client, ws)
    friday = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
    with clock.frozen_at(friday):
        made = await make_case(client, ws, party_id, priority="high")
    # 14 hours are left on Friday; the other 10 fall on Monday.
    assert made["due_at"] == "2026-12-07T10:00:00Z"
    before_holiday = datetime(2026, 12, 24, 10, 0, tzinfo=UTC)
    with clock.frozen_at(before_holiday):
        made = await make_case(client, ws, party_id, priority="high")
    # Friday is a public holiday, then the weekend.
    assert made["due_at"] == "2026-12-28T10:00:00Z"


async def test_reading_settings_writes_nothing(client: httpx.AsyncClient, ws: Workspace) -> None:
    got = ok(await client.get(SETTINGS, headers=ws.headers()))
    assert got["response_hours"] == {"urgent": 4, "high": 24, "normal": 48, "low": 120}
    async with tenant_session(ctx(ws), ws.sessions) as s:
        assert (await s.execute(select(CaseSettings))).first() is None
    # The version a read hands out is the one the first save expects.
    saved = await client.put(
        SETTINGS,
        json={"response_hours": {"urgent": 3}},
        headers=if_match(ws.headers(), got["version"]),
    )
    assert ok(saved)["response_hours"]["urgent"] == 3


async def test_ac2_thread_case_is_found_across_entities(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """A thread's existing case is a conflict even when the caller's entity scope hides it."""
    from tests.integration.masters.support import dubai_entity, member_headers

    dxb = await dubai_entity(client, ws)
    party_id = await customer(client, ws)
    thread_id = await thread_for(ws, party_id)
    url = f"{API}/inbox/threads/{thread_id}/case"
    body = {"category": "documents", "priority": "high"}
    ok(await client.post(url, json=body, headers=ws.headers()), 201)  # in the home entity
    limited, membership = await member_headers(client, ws, Role.OPERATIONS)
    ok(
        await client.put(
            f"{API}/workspace/members/{membership}/entities",
            json={"entity_ids": [dxb["id"]]},
            headers=ws.headers(),
        )
    )
    again = await client.post(url, json=body, headers={**limited, "X-Entity-Id": dxb["id"]})
    assert again.status_code == 409
    assert again.json()["details"]["code"] == "thread_already_has_case"


# ---------------------------------------------------------------- AC2


async def test_ac2_case_from_an_inbox_thread(client: httpx.AsyncClient, ws: Workspace) -> None:
    party_id = await customer(client, ws)
    thread_id = await thread_for(ws, party_id)
    url = f"{API}/inbox/threads/{thread_id}/case"
    body = {"category": "documents", "priority": "high"}
    r = await client.post(url, json=body, headers=ws.headers())
    made = ok(r, 201)
    assert made["ref"] == "CASE-26-0001"
    assert made["source"] == "inbox"
    assert made["message_thread_id"] == str(thread_id)
    assert made["party_id"] == party_id
    assert made["subject"] == "Wrong consignee on the draft BL"
    assert made["due_at"] == "2026-12-02T10:00:00Z"
    assert [(link["subject_type"], link["subject_id"]) for link in made["links"]] == [
        ("message_thread", str(thread_id))
    ]
    assert made["links"][0]["ref"] == "Wrong consignee on the draft BL"

    # A second case on the same conversation is refused.
    again = await client.post(url, json={**body, "subject": "Another"}, headers=ws.headers())
    assert again.status_code == 409
    assert again.json()["details"]["code"] == "thread_already_has_case"

    # The conversation's own behaviour is untouched.
    async with tenant_session(ctx(ws), ws.sessions) as s:
        thread = (await s.execute(select(MessageThread))).scalar_one()
        assert (thread.version, thread.party_id) == (1, uuid.UUID(party_id))


async def test_ac2_thread_without_a_party_or_unknown_is_refused(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    thread_id = await thread_for(ws, None)
    body = {"category": "other"}
    r = await client.post(f"{API}/inbox/threads/{thread_id}/case", json=body, headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "no_party"
    r = await client.post(
        f"{API}/inbox/threads/{uuid.uuid4()}/case", json=body, headers=ws.headers()
    )
    assert r.status_code == 404


async def test_ac2_the_thread_link_stays(client: httpx.AsyncClient, ws: Workspace) -> None:
    party_id = await customer(client, ws)
    thread_id = await thread_for(ws, party_id)
    made = ok(
        await client.post(
            f"{API}/inbox/threads/{thread_id}/case",
            json={"category": "quality"},
            headers=ws.headers(),
        ),
        201,
    )
    r = await client.delete(
        f"{CASES}/{made['id']}/links/{made['links'][0]['id']}", headers=ws.headers()
    )
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "thread_link_fixed"


# ---------------------------------------------------------------- AC3


async def test_ac3_resolve_needs_a_note_and_transitions_follow_the_table(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    party_id = await customer(client, ws)
    case = await make_case(client, ws, party_id)

    no_note = await move(client, ws, case, "resolved")
    assert no_note.status_code == 422
    assert no_note.json()["details"]["code"] == "resolution_note_required"
    blank = await move(client, ws, case, "resolved", "   ")
    assert blank.status_code == 422

    # Not on the table: open -> closed, open -> reopened.
    for to in ("closed", "reopened"):
        r = await move(client, ws, case, to)
        assert r.status_code == 409, to
        assert r.json()["details"]["code"] == "transition_not_allowed"

    waiting = ok(await move(client, ws, case, "waiting_on_party"))
    assert waiting["status"] == "waiting_on_party"
    resolved = ok(await move(client, ws, waiting, "resolved", "Corrected BL sent and confirmed"))
    assert resolved["status"] == "resolved"
    assert resolved["resolution_note"] == "Corrected BL sent and confirmed"
    assert resolved["resolved_at"] == "2026-12-01T10:00:00Z"
    assert resolved["closed_at"] is None

    # An old ETag on a status that is not allowed still gets the meaningful 409, not a 412.
    stale = await client.post(
        f"{CASES}/{case['id']}/transitions",
        json={"to": "open"},
        headers=if_match(ws.headers(), 1),
    )
    assert stale.status_code == 409
    # An allowed move with an old ETag is a 412.
    old = await client.post(
        f"{CASES}/{case['id']}/transitions",
        json={"to": "closed"},
        headers=if_match(ws.headers(), 1),
    )
    assert old.status_code == 412

    reopened = ok(await move(client, ws, resolved, "reopened"))
    assert reopened["status"] == "reopened"
    assert reopened["resolved_at"] is None
    assert reopened["due_at"] == "2026-12-03T10:00:00Z"
    back = ok(await move(client, ws, reopened, "open"))
    done = ok(await move(client, ws, back, "resolved", "Fixed again"))
    closed = ok(await move(client, ws, done, "closed"))
    assert (closed["status"], closed["closed_at"]) == ("closed", "2026-12-01T10:00:00Z")

    # A closed case can't be edited or linked; reopening is the way back.
    edit = await client.patch(
        f"{CASES}/{case['id']}",
        json={"subject": "x"},
        headers=if_match(ws.headers(), closed["version"]),
    )
    assert edit.status_code == 409
    assert edit.json()["details"]["code"] == "case_closed"
    back_again = ok(await move(client, ws, closed, "reopened"))
    assert back_again["closed_at"] is None

    async with tenant_session(ctx(ws), ws.sessions) as s:
        events = (
            await s.execute(select(DomainEvent.type).order_by(DomainEvent.created_at))
        ).scalars()
        types = list(events)
        assert types.count("case.status_changed") == 7
        audits = (
            await s.execute(select(AuditLog).where(AuditLog.subject_type == "case"))
        ).scalars()
        assert len(list(audits)) == 8  # created + 7 moves


async def test_ac3_update_fields_owner_and_if_match(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    party_id = await customer(client, ws)
    case = await make_case(client, ws, party_id)
    ops = await ws.add_member(Role.OPERATIONS, name="Olga Ops")
    viewer = await ws.add_member(Role.VIEWER, name="Vera Viewer")
    url = f"{CASES}/{case['id']}"
    ok(
        await client.patch(
            url,
            json={"owner_id": await member_id(ws, "Vera Viewer")},
            headers=if_match(ws.headers(), 1),
        ),
        422,
    )
    r = await client.patch(
        url,
        json={"owner_id": str(uuid.uuid4())},
        headers=if_match(ws.headers(), 1),
    )
    assert r.status_code == 404
    changed = ok(
        await client.patch(
            url,
            json={
                "owner_id": await member_id(ws, "Olga Ops"),
                "category": "quality",
                "description": "Photos attached",
            },
            headers=if_match(ws.headers(), 1),
        )
    )
    assert (changed["owner_name"], changed["category"], changed["version"]) == (
        "Olga Ops",
        "quality",
        2,
    )
    assert (
        await client.patch(url, json={"subject": "x"}, headers=if_match(ws.headers(), 1))
    ).status_code == 412
    # Nothing changed: no new version.
    same = ok(
        await client.patch(
            url, json={"subject": case["subject"]}, headers=if_match(ws.headers(), 2)
        )
    )
    assert same["version"] == 2
    # The new owner can work the case; a viewer can read but not write.
    assert (await client.get(url, headers=ops)).status_code == 200
    assert (await client.get(url, headers=viewer)).status_code == 200
    assert (await client.post(CASES, json=payload(party_id), headers=viewer)).status_code == 403
    assert (
        await client.patch(url, json={"subject": "y"}, headers=if_match(viewer, 2))
    ).status_code == 403
    assert (
        await client.post(
            f"{url}/transitions", json={"to": "waiting_on_us"}, headers=if_match(viewer, 2)
        )
    ).status_code == 403


# ---------------------------------------------------------------- AC4


async def test_ac4_overdue_timer_alerts_the_owner_once(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    party_id = await customer(client, ws)
    case = await make_case(client, ws, party_id, priority="urgent")
    due = datetime(2026, 12, 1, 14, 0, tzinfo=UTC)
    assert [(t.kind, t.status, t.due_at) for t in await timers_of(ws, case["id"])] == [
        ("case.overdue", "pending", due)
    ]
    service = TimerDispatchService(ws.sessions)
    early = due - timedelta(minutes=1)
    with clock.frozen_at(early):
        assert (await service.fire_due(ctx(ws), now=early)).fired == 0
        listed = ok(await client.get(f"{CASES}?overdue=true", headers=ws.headers()))
        assert listed["items"] == []
    late = due + timedelta(minutes=1)
    with clock.frozen_at(late):
        assert (await service.fire_due(ctx(ws), now=late)).fired == 1
        assert (await service.fire_due(ctx(ws), now=late)).fired == 0
        listed = ok(await client.get(f"{CASES}?overdue=true", headers=ws.headers()))
        assert [(c["id"], c["overdue"]) for c in listed["items"]] == [(case["id"], True)]
        assert ok(await client.get(f"{CASES}?overdue=false", headers=ws.headers()))["items"] == []

    async with tenant_session(ctx(ws), ws.sessions) as s:
        notes = list((await s.execute(select(Notification))).scalars())
        assert [(n.recipient_id, n.subject_type, n.subject_id) for n in notes] == [
            (ws.owner_id, "case", uuid.UUID(case["id"]))
        ]
        assert case["ref"] in notes[0].title
        events = (
            await s.execute(select(DomainEvent.type).where(DomainEvent.type == "case.overdue"))
        ).scalars()
        assert len(list(events)) == 1

    # Resolving before the deadline cancels the timer: nothing fires.
    other = await make_case(client, ws, party_id, priority="urgent")
    with clock.frozen_at(due - timedelta(hours=1)):
        ok(await move(client, ws, other, "resolved", "Answered by phone"))
    assert [t.status for t in await timers_of(ws, other["id"])] == ["cancelled"]
    with clock.frozen_at(late + timedelta(days=1)):
        assert (await service.fire_due(ctx(ws), now=late + timedelta(days=1))).fired == 0


# ---------------------------------------------------------------- AC5


async def test_ac5_links_validate_existence(client: httpx.AsyncClient, ws: Workspace) -> None:
    rec = await receivable(client, ws)
    case = await make_case(client, ws, rec.customer_id)
    url = f"{CASES}/{case['id']}/links"
    linked = ok(
        await client.post(
            url,
            json={"subject_type": "sales_order", "subject_id": rec.so["id"]},
            headers=ws.headers(),
        ),
        201,
    )
    assert [(link["subject_type"], link["ref"]) for link in linked["links"]] == [
        ("sales_order", rec.so["ref"])
    ]
    assert linked["version"] == 2
    again = ok(
        await client.post(
            url,
            json={"subject_type": "sales_order", "subject_id": rec.so["id"]},
            headers=ws.headers(),
        ),
        201,
    )
    assert len(again["links"]) == 1
    assert again["version"] == 2
    both = ok(
        await client.post(
            url,
            json={"subject_type": "invoice", "subject_id": rec.invoice["id"]},
            headers=ws.headers(),
        ),
        201,
    )
    assert {link["subject_type"] for link in both["links"]} == {"sales_order", "invoice"}

    for kind, target in (
        ("shipment", str(uuid.uuid4())),
        ("sales_order", str(uuid.uuid4())),
        ("return", str(uuid.uuid4())),
        ("party", rec.customer_id),
        ("invoice", rec.so["id"]),
    ):
        r = await client.post(
            url, json={"subject_type": kind, "subject_id": target}, headers=ws.headers()
        )
        assert r.status_code == 422, kind
        assert r.json()["details"]["code"] == "link_subject_not_found"

    # At creation too, and nothing is created on failure.
    bad = await client.post(
        CASES,
        json=payload(
            rec.customer_id, links=[{"subject_type": "shipment", "subject_id": str(uuid.uuid4())}]
        ),
        headers=ws.headers(),
    )
    assert bad.status_code == 422
    with_links = await make_case(
        client,
        ws,
        rec.customer_id,
        links=[{"subject_type": "invoice", "subject_id": rec.invoice["id"]}],
    )
    assert with_links["ref"] == "CASE-26-0002"
    assert [link["ref"] for link in with_links["links"]] == [rec.invoice["ref"]]

    # Remove a link.
    removed = ok(await client.delete(f"{url}/{both['links'][0]['id']}", headers=ws.headers()))
    assert len(removed["links"]) == 1
    assert (await client.delete(f"{url}/{uuid.uuid4()}", headers=ws.headers())).status_code == 404


async def test_ac5_list_filters_and_paging(client: httpx.AsyncClient, ws: Workspace) -> None:
    a = await customer(client, ws)
    b = await customer(client, ws)
    first = await make_case(client, ws, a, priority="high", subject="Delayed payment query")
    await make_case(client, ws, b, priority="low", subject="Sample complaint")
    third = await make_case(client, ws, a, priority="high", category="quality")
    ok(await move(client, ws, third, "waiting_on_us"))

    def ids(page: dict[str, Any]) -> list[str]:
        return [c["id"] for c in page["items"]]

    allc = ok(await client.get(CASES, headers=ws.headers()))
    assert [c["ref"] for c in allc["items"]] == ["CASE-26-0003", "CASE-26-0002", "CASE-26-0001"]
    assert ids(ok(await client.get(f"{CASES}?party_id={a}", headers=ws.headers()))) == [
        third["id"],
        first["id"],
    ]
    assert ids(ok(await client.get(f"{CASES}?priority=low", headers=ws.headers()))) == [
        ids(allc)[1]
    ]
    assert ids(ok(await client.get(f"{CASES}?status=waiting_on_us", headers=ws.headers()))) == [
        third["id"]
    ]
    assert ids(ok(await client.get(f"{CASES}?q=payment", headers=ws.headers()))) == [first["id"]]
    assert ids(ok(await client.get(f"{CASES}?q=CASE-26-0002", headers=ws.headers()))) == [
        ids(allc)[1]
    ]
    owned = ok(await client.get(f"{CASES}?owner_id={ws.owner_id}", headers=ws.headers()))
    assert len(owned["items"]) == 3
    page = ok(await client.get(f"{CASES}?limit=2", headers=ws.headers()))
    assert len(page["items"]) == 2
    assert page["next_cursor"]
    rest = ok(
        await client.get(f"{CASES}?limit=2&cursor={page['next_cursor']}", headers=ws.headers())
    )
    assert ids(rest) == [first["id"]]
    assert rest["next_cursor"] is None
    # Archived cases are for people who may see them.
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.get(f"{CASES}?include_archived=true", headers=viewer)).status_code == 403


async def test_ac5_tenant_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    party_id = await customer(client, ws)
    case = await make_case(client, ws, party_id)
    theirs = other_ws.headers()
    assert (await client.get(f"{CASES}/{case['id']}", headers=theirs)).status_code == 404
    assert ok(await client.get(CASES, headers=theirs))["items"] == []
    assert (
        await client.patch(
            f"{CASES}/{case['id']}", json={"subject": "x"}, headers=if_match(theirs, 1)
        )
    ).status_code == 404
    assert (await move(client, other_ws, case, "waiting_on_us")).status_code == 404
    # Their own workspace numbers from 1 and can't use our party.
    foreign = await client.post(CASES, json=payload(party_id), headers=theirs)
    assert foreign.status_code == 404
    mine = await customer(client, other_ws)
    assert (await make_case(client, other_ws, mine))["ref"] == "CASE-26-0001"
    thread_id = await thread_for(ws, party_id)
    r = await client.post(
        f"{API}/inbox/threads/{thread_id}/case", json={"category": "other"}, headers=theirs
    )
    assert r.status_code == 404
    assert (await client.get(SETTINGS, headers=theirs)).status_code == 200


async def test_the_workflow_inputs_are_validated(client: httpx.AsyncClient, ws: Workspace) -> None:
    party_id = await customer(client, ws)
    for bad in (
        {"subject": ""},
        {"subject": "x" * 201},
        {"category": "nonsense"},
        {"priority": "asap"},
        {"extra": 1},
    ):
        r = await client.post(CASES, json=payload(party_id, **bad), headers=ws.headers())
        assert r.status_code == 422, bad
    unknown_party = await client.post(CASES, json=payload(str(uuid.uuid4())), headers=ws.headers())
    assert unknown_party.status_code == 404
    case = await make_case(client, ws, party_id)
    assert (await move(client, ws, case, "bogus")).status_code == 422
    assert (await client.get(f"{CASES}/{uuid.uuid4()}", headers=ws.headers())).status_code == 404


async def test_a_member_limited_to_an_entity_sees_only_its_cases(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    from tests.integration.masters.support import dubai_entity, member_headers

    dxb = await dubai_entity(client, ws)
    party_id = await customer(client, ws)
    home = await make_case(client, ws, party_id, subject="Home entity case")
    in_dubai = ok(
        await client.post(
            CASES,
            json=payload(party_id, subject="Dubai case"),
            headers={**ws.headers(), "X-Entity-Id": dxb["id"]},
        ),
        201,
    )
    finance, membership = await member_headers(client, ws, Role.OPERATIONS)
    ok(
        await client.put(
            f"{API}/workspace/members/{membership}/entities",
            json={"entity_ids": [dxb["id"]]},
            headers=ws.headers(),
        )
    )
    listed = ok(await client.get(CASES, headers=finance))
    assert [c["id"] for c in listed["items"]] == [in_dubai["id"]]
    assert (await client.get(f"{CASES}/{home['id']}", headers=finance)).status_code == 404
    assert (await client.get(f"{CASES}/{in_dubai['id']}", headers=finance)).status_code == 200
    assert len(ok(await client.get(CASES, headers=ws.headers()))["items"]) == 2
