"""An approved Purser quotation draft creates the quotation (#632, ADR 0063).

Purser's draft is a `change_buyer_commitment` approval (never automatic). Once a person approves it,
the outbox handler creates a **draft** quotation in the approval's legal entity (#631), else the
workspace default, linked back by `source_approval_id`; it is idempotent, and refuses visibly with
a specific code when the approver can't work in that entity any more or the draft can't become a
valid quotation. Other buyer commitments still fail with `no_handler`.

Entity A is the workspace's default; entity B is created through the API. `member_a` and
`member_b` are admins limited to A and B. Approvals are proposed through `ApprovalService.propose`
with the payload `_draft_quotation` builds (no model call)."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy import text

from app.clients.messaging.fake import FakeMessagingSender
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.core import clock, copy
from app.core.approval_constants import ActionType, AutomationKey
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.repositories.approval import ApprovalRepositories
from app.schemas.approval import ProposalCreate
from app.services.approval_service import ApprovalService, ApprovalSettings
from app.services.outbox_dispatcher import OutboxDispatcher
from app.services.purser.quotation_handler import handle_purser_quotation
from tests.integration.conftest import Workspace
from tests.integration.orders_support import QT, line, party, product, sent_quotation
from tests.integration.platform_access.support import create_role, member_with_role

API = "/api/v1"
ENTITIES = f"{API}/entities"


def ok(r: httpx.Response, code: int = 200) -> Any:
    assert r.status_code == code, r.text
    return r.json()


def _system(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def _sql(ws: Workspace, sql: str, **params: Any) -> list[Any]:
    async with tenant_session(_system(ws), ws.sessions) as s:
        result = await s.execute(text(sql), params)
        return list(result.all()) if sql.lstrip().upper().startswith("SELECT") else []


@dataclass(frozen=True)
class Member:
    headers: dict[str, str]
    user_id: uuid.UUID
    membership_id: str


async def _member(client: httpx.AsyncClient, ws: Workspace, name: str, *entity_ids: str) -> Member:
    """A new admin (holds `approvals:decide`) limited to `entity_ids`."""
    headers = await ws.add_member(Role.ADMIN, name=name)
    me = ok(await client.get(f"{API}/me", headers=headers))
    rows: Any = ok(await client.get(f"{API}/workspace/members", headers=ws.headers()))
    member = next(m for m in rows if m["user_id"] == me["user_id"])
    await _limit(client, ws, member["membership_id"], *entity_ids)
    # Money decisions need an approval limit for anyone but the owner.
    await _sql(
        ws,
        "UPDATE memberships SET approval_limit_amount = 100000, approval_limit_currency = 'USD' "
        "WHERE id = :id",
        id=uuid.UUID(member["membership_id"]),
    )
    return Member(headers, uuid.UUID(me["user_id"]), member["membership_id"])


async def _limit(
    client: httpx.AsyncClient, ws: Workspace, membership_id: str, *entity_ids: str
) -> None:
    limited = ok(
        await client.put(
            f"{API}/workspace/members/{membership_id}/entities",
            json={"entity_ids": list(entity_ids)},
            headers=ws.headers(),
        )
    )
    assert limited["restricted"] is True


@dataclass(frozen=True)
class World:
    ws: Workspace
    a: str
    b: str
    customer: str
    product: str
    product_name: str
    price_ref: str
    member_a: Member
    member_b: Member


async def _world(client: httpx.AsyncClient, ws: Workspace) -> World:
    listed = ok(await client.get(ENTITIES, headers=ws.headers()))["items"]
    a = next(e for e in listed if e["is_default"])["id"]
    b = ok(
        await client.post(
            ENTITIES,
            json={
                "code": "GUJ",
                "legal_name": f"Synthetic Gujarat Exports {uuid.uuid4().hex[:6]}",
                "country": "IN",
                "base_currency": "INR",
                "timezone": "Asia/Kolkata",
            },
            headers=ws.headers(),
        ),
        201,
    )["id"]
    tag = uuid.uuid4().hex[:6]
    customer = await party(client, ws, f"Rheinfeld Chemie Synthetic {tag}", ["customer"])
    name = f"Acetone 99.5% synthetic {tag}"
    prod = await product(client, ws, f"ACE-{tag}", name)
    earlier = await sent_quotation(client, ws, customer, [line(prod, price="12.4500")])
    member_a = await _member(client, ws, "Arjun Synthetic", a)
    member_b = await _member(client, ws, "Meera Synthetic", b)
    return World(ws, a, b, customer, prod, name, earlier["ref"], member_a, member_b)


def _draft(w: World, **overrides: Any) -> dict[str, Any]:
    """The payload `_draft_quotation` builds: one priced line, the same product again unpriced."""
    body: dict[str, Any] = {
        "document_kind": "quotation",
        "currency": "USD",
        "incoterm": "CIF",
        "lines": [
            {
                "product_id": w.product,
                "name": w.product_name,
                "quantity": "1000",
                "unit": "KGM",
                "unit_price": "12.4500",
                "line_amount": "12450.0000",
                "price_source": w.price_ref,
            },
            {
                "product_id": w.product,
                "name": f"{w.product_name} (sample lot)",
                "quantity": "5",
                "unit": "KGM",
                "unit_price": None,
                "line_amount": None,
                "price_source": None,
            },
        ],
        "total": "12450.0000",
    }
    body.update(overrides)
    return body


async def _propose(
    w: World,
    *,
    entity: str | None,
    payload: dict[str, Any] | None = None,
    customer: str | None = None,
) -> uuid.UUID:
    party_id = uuid.UUID(customer or w.customer)
    ctx = TenantContext(tenant_id=w.ws.tenant_id, actor_type=ActorType.AI)
    data = ProposalCreate.model_validate(
        {
            "automation": AutomationKey.PURSER,
            "action_type": ActionType.CHANGE_BUYER_COMMITMENT,
            "summary": "Quotation for Rheinfeld Chemie: USD 12450.0000",
            "subject_type": "party",
            "subject_id": party_id,
            "recipient_party_id": party_id,
            "payload": payload if payload is not None else _draft(w),
            "reasoning": {
                "trigger": "Asked in Purser: quote acetone",
                "reasoning": "Prices from the last quotation",
                "if_approved": "The quotation is issued to Rheinfeld Chemie.",
            },
            "money": {"amount": "12450.0000", "currency": "USD"},
            "entity_id": entity,
            "trigger_provenance": "deterministic",
            "content_provenance": "template",
        }
    )
    settings = ApprovalSettings(undo_window=timedelta(seconds=30), raise_after=3)
    async with tenant_session(ctx, w.ws.sessions) as s:
        out = await ApprovalService(ctx, ApprovalRepositories.on(s), settings=settings).propose(
            data
        )
    assert out.approval.status == "pending"
    return out.approval.id


async def _approve(
    client: httpx.AsyncClient, approval_id: uuid.UUID, headers: dict[str, str]
) -> None:
    ok(await client.post(f"{API}/approvals/{approval_id}/approve", json={}, headers=headers))


async def _dispatch(ws: Workspace, minutes: int = 10) -> None:
    with clock.frozen_at(clock.now() + timedelta(minutes=minutes)):  # past the undo window
        await OutboxDispatcher.on_sessions(
            ws.sessions, FakeMessagingSender(), MemoryRateLimiter()
        ).dispatch_tenant(ws.tenant_id)


async def _outbox(ws: Workspace, approval_id: uuid.UUID) -> tuple[Any, ...]:
    (row,) = await _sql(
        ws,
        "SELECT o.id, o.kind, o.status, o.last_error, o.attempts FROM outbox o "
        "JOIN approvals a ON a.outbox_item_id = o.id WHERE a.id = :id",
        id=approval_id,
    )
    return tuple(row)


async def _quotations(ws: Workspace, approval_id: uuid.UUID) -> list[Any]:
    return await _sql(
        ws,
        "SELECT id, entity_id, created_by FROM quotations WHERE source_approval_id = :id",
        id=approval_id,
    )


async def _failed_reason(ws: Workspace, item_id: uuid.UUID) -> list[str]:
    rows = await _sql(
        ws,
        "SELECT payload ->> 'reason' FROM domain_events WHERE type = 'outbox.failed' "
        "AND subject_id = :id",
        id=item_id,
    )
    return [r[0] for r in rows]


# ---------------------------------------------------------------- AC1


async def test_ac1_approved_draft_creates_quotation_in_entity(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await _world(client, ws)
    approval = await _propose(w, entity=w.b)
    await _approve(client, approval, w.member_b.headers)
    await _dispatch(ws)

    _, kind, status, error, _ = await _outbox(ws, approval)
    assert (kind, status, error) == ("approval.change_buyer_commitment", "sent", None)
    ((qid, entity, created_by),) = await _quotations(ws, approval)
    assert str(entity) == w.b
    assert created_by == w.member_b.user_id

    q = ok(await client.get(f"{QT}/{qid}", headers=ws.headers()))
    assert q["status"] == "draft"
    assert q["entity_id"] == w.b
    assert q["customer_id"] == w.customer
    assert (q["currency"], q["incoterm"]) == ("USD", "CIF")
    assert q["source_approval_id"] == str(approval)
    assert q["notes"] == (
        f"Drafted with Purser and approved by Meera Synthetic. Prices from: {w.price_ref}."
    )
    lines = sorted(q["lines"], key=lambda ln: ln["line_no"])
    assert [
        (ln["line_no"], ln["product_id"], ln["description"], ln["quantity"], ln["unit_price"])
        for ln in lines
    ] == [
        (1, w.product, w.product_name, "1000.0000", "12.4500"),
        (2, w.product, f"{w.product_name} (sample lot)", "5.0000", None),
    ]
    assert q["pricing_missing"]  # the unpriced line keeps the quotation not fully priced

    events = await _sql(
        ws,
        "SELECT count(*) FROM domain_events WHERE type = 'quotation.created' AND subject_id = :id",
        id=qid,
    )
    assert events[0][0] == 1

    # An approval whose payload was edited before approval (a changed quantity) creates the
    # edited line: the handler reads the outbox item's final payload. Decisions have no
    # editable fields in the approve request today, so the edit is made on the stored payload.
    edited = await _propose(w, entity=w.b)
    payload = _draft(w)
    payload["lines"][0]["quantity"] = "2000"
    await _sql(
        ws,
        "UPDATE approvals SET payload = CAST(:p AS jsonb) WHERE id = :id",
        p=json.dumps(payload),
        id=edited,
    )
    await _approve(client, edited, w.member_b.headers)
    await _dispatch(ws)
    ((qid2, _, _),) = await _quotations(ws, edited)
    q2 = ok(await client.get(f"{QT}/{qid2}", headers=ws.headers()))
    first = min(q2["lines"], key=lambda ln: ln["line_no"])
    assert Decimal(first["quantity"]) == Decimal(2000)


# ---------------------------------------------------------------- AC2


async def test_ac2_null_entity_uses_default(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await _world(client, ws)
    approval = await _propose(w, entity=None)
    await _sql(ws, "UPDATE approvals SET entity_id = NULL WHERE id = :id", id=approval)
    await _approve(client, approval, ws.headers())
    await _dispatch(ws)
    assert (await _outbox(ws, approval))[2] == "sent"
    ((_, entity, created_by),) = await _quotations(ws, approval)
    assert str(entity) == w.a
    assert created_by == ws.owner_id


# ---------------------------------------------------------------- AC3


async def test_ac3_rerun_is_a_no_op(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await _world(client, ws)
    approval = await _propose(w, entity=w.b)
    await _approve(client, approval, w.member_b.headers)
    await _dispatch(ws)
    item_id, _, status, _, _ = await _outbox(ws, approval)
    assert status == "sent"
    assert len(await _quotations(ws, approval)) == 1

    # The handler called directly a second time (a crash after it ran).
    async with tenant_session(_system(ws), ws.sessions) as s:
        repos = ApprovalRepositories.on(s)
        item = await repos.outbox.get(item_id)
        assert item is not None
        await handle_purser_quotation(_system(ws), repos, item)
    assert len(await _quotations(ws, approval)) == 1

    # The item reset and dispatched again.
    await _sql(
        ws,
        "UPDATE outbox SET status = 'pending', sent_at = NULL, provider_message_id = NULL, "
        "next_attempt_at = now() - interval '1 minute' WHERE id = :id",
        id=item_id,
    )
    await _dispatch(ws, minutes=20)
    assert (await _outbox(ws, approval))[2] == "sent"
    assert len(await _quotations(ws, approval)) == 1


# ---------------------------------------------------------------- AC4


async def test_ac4_out_of_scope_refused(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await _world(client, ws)
    reason = copy.OUTBOX_ERRORS["quotation_entity_out_of_scope"]

    # member_b approves, then is moved to entity A before the item runs.
    moved = await _propose(w, entity=w.b)
    await _approve(client, moved, w.member_b.headers)
    await _limit(client, ws, w.member_b.membership_id, w.a)
    await _dispatch(ws)
    item_id, _, status, error, _ = await _outbox(ws, moved)
    assert (status, error) == ("failed", "quotation_entity_out_of_scope")
    assert await _quotations(ws, moved) == []
    assert reason in await _failed_reason(ws, item_id)

    # member_a approves an A draft, then their membership is disabled.
    inactive = await _propose(w, entity=w.a)
    await _approve(client, inactive, w.member_a.headers)
    await _sql(
        ws,
        "UPDATE memberships SET status = 'disabled' WHERE id = :id",
        id=uuid.UUID(w.member_a.membership_id),
    )
    await _dispatch(ws)
    item_id, _, status, error, _ = await _outbox(ws, inactive)
    assert (status, error) == ("failed", "quotation_entity_out_of_scope")
    assert await _quotations(ws, inactive) == []
    assert reason in await _failed_reason(ws, item_id)


# ---------------------------------------------------------------- AC5


async def test_ac5_invalid_draft_refused(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await _world(client, ws)
    reason = copy.OUTBOX_ERRORS["quotation_draft_invalid"]

    # No incoterm in the draft and none on the party: refused, never guessed.
    no_term = await _propose(w, entity=w.b, payload=_draft(w, incoterm=None))
    await _approve(client, no_term, w.member_b.headers)
    await _dispatch(ws)
    item_id, _, status, error, attempts = await _outbox(ws, no_term)
    assert (status, error) == ("failed", "quotation_draft_invalid")
    assert await _quotations(ws, no_term) == []
    assert reason in await _failed_reason(ws, item_id)
    await _dispatch(ws, minutes=30)  # not retried
    assert (await _outbox(ws, no_term))[2:] == ("failed", "quotation_draft_invalid", attempts)

    # The customer archived after approval: no longer a live customer.
    gone = await party(client, ws, f"Archived Synthetic {uuid.uuid4().hex[:6]}", ["customer"])
    archived = await _propose(w, entity=w.b, customer=gone)
    await _approve(client, archived, w.member_b.headers)
    await _sql(ws, "UPDATE parties SET archived_at = now() WHERE id = :id", id=uuid.UUID(gone))
    await _dispatch(ws)
    assert (await _outbox(ws, archived))[2:4] == ("failed", "quotation_draft_invalid")
    assert await _quotations(ws, archived) == []

    # With the party's default incoterm FOB and none in the draft, the quotation uses FOB.
    await _sql(
        ws,
        "UPDATE parties SET default_incoterm = 'FOB', default_incoterm_place = 'Nhava Sheva' "
        "WHERE id = :id",
        id=uuid.UUID(w.customer),
    )
    fob = await _propose(w, entity=w.b, payload=_draft(w, incoterm=None))
    await _approve(client, fob, w.member_b.headers)
    await _dispatch(ws)
    assert (await _outbox(ws, fob))[2] == "sent"
    ((qid, _, _),) = await _quotations(ws, fob)
    q = ok(await client.get(f"{QT}/{qid}", headers=ws.headers()))
    assert (q["incoterm"], q["incoterm_place"]) == ("FOB", "Nhava Sheva")


# ---------------------------------------------------------------- AC6


async def test_ac6_other_kinds_still_no_handler(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await _world(client, ws)
    other = await _propose(
        w,
        entity=w.b,
        payload={"document_kind": "sales_order_change", "note": "Move the ship date"},
    )
    await _approve(client, other, w.member_b.headers)
    await _dispatch(ws)
    item_id, kind, status, error, _ = await _outbox(ws, other)
    assert (kind, status, error) == ("approval.change_buyer_commitment", "failed", "no_handler")
    assert await _quotations(ws, other) == []
    assert copy.OUTBOX_ERRORS["no_handler"] in await _failed_reason(ws, item_id)


# ---------------------------------------------------------------- AC7


async def test_ac7_isolation_and_permission(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    w = await _world(client, ws)
    approval = await _propose(w, entity=w.b)
    await _approve(client, approval, w.member_b.headers)
    await _dispatch(ws)
    ((qid, _, _),) = await _quotations(ws, approval)
    url = f"{QT}/{qid}"

    assert (await client.get(url, headers=other_ws.headers())).status_code == 404
    assert (await client.get(url, headers=w.member_a.headers)).status_code == 404
    role = await create_role(client, ws, {"name": "Settings only", "permissions": ["tenant:read"]})
    nobody = await member_with_role(client, ws, role)
    assert (await client.get(url, headers=nobody)).status_code == 403  # no trade:read
    assert ok(await client.get(url, headers=w.member_b.headers))["source_approval_id"] == str(
        approval
    )
    owner = ok(await client.get(url, headers=ws.headers()))
    assert owner["source_approval_id"] == str(approval)
    listed = ok(await client.get(QT, headers=ws.headers()))
    assert any(
        i["id"] == str(qid) and i["source_approval_id"] == str(approval) for i in listed["items"]
    )
