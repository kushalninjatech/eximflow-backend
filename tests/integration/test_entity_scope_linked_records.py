"""Documents, inbox conversations (and their messages) and freight quotes for a member limited to
some legal entities (#618, ADR 0130 §3): a row is visible only when every record it links to is in
the member's entities; a row linked to nothing (or only to a party) stays visible to everyone;
another entity's row is 404, never 403; the owner sees every row with unchanged SQL.

Entity A is the workspace's default; entity B is created through the API. Shipments and the sales
order are made through the API in their entity; documents and threads are inserted as intake
would (a system session), freight quotes through the API."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import event, select, update
from sqlalchemy.ext.asyncio import AsyncEngine

import app.db.entities as entities_module
from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.entities import set_entity_scope
from app.db.session import tenant_session
from app.models.document import Document, DocumentField
from app.models.freight import FreightQuote
from app.models.message import Message, MessageAttachment, MessageThread
from tests.integration.conftest import Workspace
from tests.integration.payments.support import sales_order

API = "/api/v1"
ENTITIES = f"{API}/entities"
DOCS = f"{API}/documents"
INBOX = f"{API}/inbox"
FQ = f"{API}/freight-quotes"
NAV = f"{API}/me/nav-counts"


# ---------------------------------------------------------------- helpers (copied, not imported)


@dataclass(frozen=True)
class InEntity(Workspace):
    """The workspace's owner working in one legal entity (`X-Entity-Id`)."""

    entity_id: str = ""

    def headers(self, subject: str | None = None) -> dict[str, str]:
        return {**super().headers(subject), "X-Entity-Id": self.entity_id}


def _in(ws: Workspace, entity_id: str) -> InEntity:
    return InEntity(
        ws.tenant_id, ws.owner_id, ws.org, ws.owner_subject, ws.sessions, entity_id=entity_id
    )


def ok(r: httpx.Response, code: int = 200) -> Any:
    assert r.status_code == code, r.text
    return r.json()


def _system(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


@dataclass(frozen=True)
class Member:
    headers: dict[str, str]
    user_id: uuid.UUID


async def _restricted(client: httpx.AsyncClient, ws: Workspace, *entity_ids: str) -> Member:
    """A new admin limited to `entity_ids`."""
    headers = await ws.add_member(Role.ADMIN)
    me = ok(await client.get(f"{API}/me", headers=headers))
    rows: Any = ok(await client.get(f"{API}/workspace/members", headers=ws.headers()))
    member = next(m for m in rows if m["user_id"] == me["user_id"])
    limited = ok(
        await client.put(
            f"{API}/workspace/members/{member['membership_id']}/entities",
            json={"entity_ids": list(entity_ids)},
            headers=ws.headers(),
        )
    )
    assert limited["restricted"] is True
    return Member(headers, uuid.UUID(me["user_id"]))


async def _party(client: httpx.AsyncClient, ws: Workspace, name: str, role: str) -> str:
    body = {
        "legal_name": f"{name} {uuid.uuid4().hex[:6]}",
        "roles": [role],
        "country": "DE",
        "email_domains": ["rhein-synthetic.example"],
    }
    return str(ok(await client.post(f"{API}/parties", json=body, headers=ws.headers()), 201)["id"])


async def _shipment(client: httpx.AsyncClient, ws: Workspace, customer: str) -> uuid.UUID:
    body = {
        "customer_id": customer,
        "destination_country": "DE",
        "origin_country": "IN",
        "pol": "INNSA",
        "pod": "DEHAM",
        "incoterm": "FOB",
        "incoterm_place": "Nhava Sheva",
        "payment_method": "advance",
    }
    return uuid.UUID(
        ok(await client.post(f"{API}/shipments", json=body, headers=ws.headers()), 201)["id"]
    )


async def _sales_order(client: httpx.AsyncClient, ws: Workspace, customer: str) -> uuid.UUID:
    return uuid.UUID((await sales_order(client, ws, customer, status="draft"))["id"])


async def _document(ws: Workspace, number: str, **links: uuid.UUID) -> uuid.UUID:
    async with tenant_session(_system(ws), ws.sessions) as s:
        doc = Document(
            tenant_id=ws.tenant_id,
            lineage_id=uuid.uuid4(),
            document_type_code="BL_DRAFT",
            source="received",
            status="in_review",
            doc_number=number,
            storage_key=f"t/{uuid.uuid4()}",
            sha256="0" * 64,
            mime_type="application/pdf",
            size_bytes=10,
            original_filename="bl.pdf",
            **links,
        )
        s.add(doc)
        await s.flush()
        s.add(
            DocumentField(
                tenant_id=ws.tenant_id,
                document_id=doc.id,
                field_key="notify.text",
                value_text=f"Notify party of {number}",
                status="needs_review",
            )
        )
        return doc.id


async def _thread(
    ws: Workspace,
    subject: str,
    *,
    shipment: uuid.UUID | None = None,
    order: uuid.UUID | None = None,
    party: str | None = None,
    risky: bool = True,
    attachment: bool = False,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID | None]:
    """(thread, its one unread inbound message, the message's attachment)."""
    now = clock.now() - timedelta(minutes=5)
    async with tenant_session(_system(ws), ws.sessions) as s:
        t = MessageThread(
            tenant_id=ws.tenant_id,
            channel="email",
            provider="gmail",
            external_thread_id=f"thr-{uuid.uuid4().hex[:10]}",
            subject=subject,
            participants=["anna@rhein-synthetic.example"],
            party_id=uuid.UUID(party) if party else None,
            shipment_id=shipment,
            order_id=order,
            link_status="needs_linking",
            risk_flags=["urgency_pressure"] if risky else [],
            message_count=1,
            last_message_at=now,
            last_message_preview=f"About {subject}",
        )
        s.add(t)
        await s.flush()
        m = Message(
            tenant_id=ws.tenant_id,
            thread_id=t.id,
            channel="email",
            provider="gmail",
            direction="inbound",
            provider_message_id=f"pm-{uuid.uuid4().hex}",
            from_address="anna@rhein-synthetic.example",
            to_addresses=["ops@meridian-synthetic.example"],
            subject=subject,
            sent_at=now,
            created_at=now,
            preview=f"About {subject}",
            attachment_count=1 if attachment else 0,
        )
        s.add(m)
        await s.flush()
        aid = None
        if attachment:
            a = MessageAttachment(
                tenant_id=ws.tenant_id,
                message_id=m.id,
                thread_id=t.id,
                filename="bl-draft.pdf",
                mime_type="application/pdf",
                size_bytes=10,
                storage_key=f"attachments/{uuid.uuid4().hex}",
            )
            s.add(a)
            await s.flush()
            aid = a.id
        return t.id, m.id, aid


def _quote_body(provider: str, shipment: uuid.UUID | None) -> dict[str, Any]:
    return {
        "provider_party_id": provider,
        "shipment_id": str(shipment) if shipment else None,
        "origin": "INNSA",
        "destination": "DEHAM",
        "equipment": "40HC",
        "container_count": 1,
        "transit_days": 22,
        "free_days_destination": 7,
        "valid_until": (clock.now() + timedelta(days=30)).date().isoformat(),
        "charges": [
            {"code": "OCEAN", "side": "freight", "unit_amount": "1800", "currency": "USD"},
            {"code": "THC", "side": "origin", "unit_amount": "180", "currency": "USD"},
        ],
    }


async def _quote(
    client: httpx.AsyncClient, ws: Workspace, provider: str, shipment: uuid.UUID | None
) -> uuid.UUID:
    r = await client.post(FQ, json=_quote_body(provider, shipment), headers=ws.headers())
    return uuid.UUID(ok(r, 201)["id"])


@dataclass(frozen=True)
class World:
    ws: Workspace
    a: str
    b: str
    s_a: uuid.UUID
    s_b: uuid.UUID
    o_b: uuid.UUID
    d_a: uuid.UUID
    d_b: uuid.UUID
    d_mix: uuid.UUID
    d_free: uuid.UUID
    t_a: uuid.UUID
    t_b: uuid.UUID
    t_order_b: uuid.UUID
    t_free: uuid.UUID
    t_party: uuid.UUID
    m_b: uuid.UUID
    m_b_attachment: uuid.UUID
    q_a: uuid.UUID
    q_b: uuid.UUID
    q_free: uuid.UUID
    provider: str
    member_a: Member
    member_b: Member
    member_ab: Member
    customer: str = ""

    @property
    def documents(self) -> set[uuid.UUID]:
        return {self.d_a, self.d_b, self.d_mix, self.d_free}

    @property
    def threads(self) -> set[uuid.UUID]:
        return {self.t_a, self.t_b, self.t_order_b, self.t_free, self.t_party}

    @property
    def quotes(self) -> set[uuid.UUID]:
        return {self.q_a, self.q_b, self.q_free}


@pytest.fixture
async def world(client: httpx.AsyncClient, ws: Workspace) -> World:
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
    customer = await _party(client, ws, "Rhein Synthetic Chemie", "customer")
    provider = await _party(client, ws, "Synthetic Forwarding GmbH", "freight_forwarder")
    s_a = await _shipment(client, _in(ws, a), customer)
    s_b = await _shipment(client, _in(ws, b), customer)
    o_b = await _sales_order(client, _in(ws, b), customer)
    d_a = await _document(ws, "BL-SYN-A", shipment_id=s_a)
    d_b = await _document(ws, "BL-SYN-B", shipment_id=s_b)
    d_mix = await _document(ws, "BL-SYN-AB", shipment_id=s_a, sales_order_id=o_b)
    d_free = await _document(ws, "BL-SYN-FREE")
    t_a, _, _ = await _thread(ws, "About EXP-A", shipment=s_a)
    t_b, m_b, m_b_attachment = await _thread(ws, "About EXP-B", shipment=s_b, attachment=True)
    t_order_b, _, _ = await _thread(ws, "PO for the B order", order=o_b)
    t_free, _, _ = await _thread(ws, "New enquiry", risky=False)
    t_party, _, _ = await _thread(ws, "From the buyer", party=customer)
    assert m_b_attachment is not None
    q_a = await _quote(client, ws, provider, s_a)
    q_b = await _quote(client, ws, provider, s_b)
    q_free = await _quote(client, ws, provider, None)
    member_a = await _restricted(client, ws, a)
    member_b = await _restricted(client, ws, b)
    member_ab = await _restricted(client, ws, a, b)
    # Every conversation is assigned to member A (the `mine` filter).
    async with tenant_session(_system(ws), ws.sessions) as s:
        await s.execute(update(MessageThread).values(assigned_to=member_a.user_id))
    return World(
        ws, a, b, s_a, s_b, o_b, d_a, d_b, d_mix, d_free,
        t_a, t_b, t_order_b, t_free, t_party, m_b, m_b_attachment,
        q_a, q_b, q_free, provider, member_a, member_b, member_ab, customer,
    )  # fmt: skip


async def _ids(
    client: httpx.AsyncClient, url: str, headers: dict[str, str], **params: Any
) -> set[uuid.UUID]:
    page = ok(await client.get(url, params={"limit": 200, **params}, headers=headers))
    return {uuid.UUID(i["id"]) for i in page["items"]}


async def _doc_row(ws: Workspace, doc: uuid.UUID) -> tuple[int, Any, str | None]:
    async with tenant_session(_system(ws), ws.sessions) as s:
        d = (await s.execute(select(Document).where(Document.id == doc))).scalar_one()
        return d.row_version, d.archived_at, d.doc_number


async def _thread_row(ws: Workspace, thread: uuid.UUID) -> tuple[Any, ...]:
    async with tenant_session(_system(ws), ws.sessions) as s:
        t = (await s.execute(select(MessageThread).where(MessageThread.id == thread))).scalar_one()
        return (t.version, t.read_at, t.archived_at, t.shipment_id, t.link_status, t.message_count)


async def _quote_version(ws: Workspace, quote: uuid.UUID) -> tuple[int, str]:
    async with tenant_session(_system(ws), ws.sessions) as s:
        q = (await s.execute(select(FreightQuote).where(FreightQuote.id == quote))).scalar_one()
        return q.version, q.status


# ---------------------------------------------------------------- AC2 documents


async def test_documents_list_only_the_members_entities(
    client: httpx.AsyncClient, world: World
) -> None:
    w = world
    a = w.member_a.headers
    assert await _ids(client, DOCS, a) == {w.d_a, w.d_free}
    assert await _ids(client, DOCS, a, shipment_id=str(w.s_b)) == set()
    assert await _ids(client, DOCS, a, include_superseded="true") == {w.d_a, w.d_free}
    assert await _ids(client, DOCS, w.member_b.headers) == {w.d_b, w.d_free}
    assert await _ids(client, DOCS, w.member_ab.headers) == w.documents
    assert await _ids(client, DOCS, w.ws.headers()) == w.documents


async def test_another_entitys_document_is_404(client: httpx.AsyncClient, world: World) -> None:
    w = world
    a = w.member_a.headers
    before = await _doc_row(w.ws, w.d_b)
    for doc in (w.d_b, w.d_mix):
        assert (await client.get(f"{DOCS}/{doc}", headers=a)).status_code == 404
        assert (await client.get(f"{DOCS}/{doc}/download", headers=a)).status_code == 404
        assert (await client.get(f"{DOCS}/{doc}/fields", headers=a)).status_code == 404
        assert (await client.get(f"{DOCS}/{doc}/pages/1.png", headers=a)).status_code == 404
    patched = await client.patch(
        f"{DOCS}/{w.d_b}", json={"doc_number": "HIJACK"}, headers={**a, "If-Match": 'W/"1"'}
    )
    assert patched.status_code == 404, patched.text
    assert (await client.delete(f"{DOCS}/{w.d_b}", headers=a)).status_code == 404
    field = await client.patch(
        f"{DOCS}/{w.d_b}/fields/notify.text",
        json={"value": "HIJACK"},
        headers={**a, "If-Match": 'W/"1"'},
    )
    assert field.status_code == 404, field.text
    assert await _doc_row(w.ws, w.d_b) == before
    # The member's own document: readable and editable (a locked write path).
    assert (await client.get(f"{DOCS}/{w.d_a}", headers=a)).status_code == 200
    assert (await client.get(f"{DOCS}/{w.d_a}/fields", headers=a)).status_code == 200
    mine = await client.patch(
        f"{DOCS}/{w.d_a}", json={"doc_number": "BL-SYN-A2"}, headers={**a, "If-Match": 'W/"1"'}
    )
    assert ok(mine)["doc_number"] == "BL-SYN-A2"
    # The owner reads B's document.
    assert (await client.get(f"{DOCS}/{w.d_b}", headers=w.ws.headers())).status_code == 200


# ---------------------------------------------------------------- AC3 inbox


async def test_threads_list_and_count_only_the_members_entities(
    client: httpx.AsyncClient, world: World
) -> None:
    w = world
    a = w.member_a.headers
    hidden = {w.t_b, w.t_order_b}
    visible = {w.t_a, w.t_free, w.t_party}
    expected = {
        "all": visible,
        "unread": visible,
        "needs_linking": visible,
        "mine": visible,
        "risk": {w.t_a, w.t_party},
    }
    for name, want in expected.items():
        got = await _ids(client, f"{INBOX}/threads", a, filter=name)
        assert got == want, name
        assert not got & hidden, name
    assert await _ids(client, f"{INBOX}/threads", a, channel="email") == visible
    assert await _ids(client, f"{INBOX}/threads", w.member_b.headers) == {
        w.t_b,
        w.t_order_b,
        w.t_free,
        w.t_party,
    }
    assert await _ids(client, f"{INBOX}/threads", w.ws.headers()) == w.threads
    assert ok(await client.get(NAV, headers=a))["inbox"] == 3
    assert ok(await client.get(NAV, headers=w.ws.headers()))["inbox"] == 5


async def test_another_entitys_thread_and_its_messages_are_404(
    client: httpx.AsyncClient, world: World
) -> None:
    w = world
    a = w.member_a.headers
    before = await _thread_row(w.ws, w.t_b)
    for thread in (w.t_b, w.t_order_b):
        assert (await client.get(f"{INBOX}/threads/{thread}", headers=a)).status_code == 404
    r = await client.post(
        f"{INBOX}/threads/{w.t_b}/link", json={"shipment_id": str(w.s_a)}, headers=a
    )
    assert r.status_code == 404, r.text
    r = await client.patch(
        f"{INBOX}/threads/{w.t_b}", json={"read": True}, headers={**a, "If-Match": 'W/"1"'}
    )
    assert r.status_code == 404, r.text
    r = await client.post(
        f"{INBOX}/threads/{w.t_b}/replies",
        json={"body": "Documents follow.", "confirm_first_contact": True},
        headers=a,
    )
    assert r.status_code == 404, r.text
    r = await client.post(
        f"{INBOX}/threads/{w.t_b}/case", json={"category": "documents"}, headers=a
    )
    assert r.status_code == 404, r.text
    r = await client.get(f"{INBOX}/messages/{w.m_b}/body", headers=a)
    assert r.status_code == 404, r.text
    r = await client.post(
        f"{INBOX}/messages/{w.m_b}/attachments/{w.m_b_attachment}/save",
        json={
            "subject_type": "shipment",
            "subject_id": str(w.s_a),
            "document_type_code": "BL_DRAFT",
        },
        headers=a,
    )
    assert r.status_code == 404, r.text
    assert await _thread_row(w.ws, w.t_b) == before
    # The member's own thread opens; the owner opens B's.
    assert (await client.get(f"{INBOX}/threads/{w.t_a}", headers=a)).status_code == 200
    assert (await client.get(f"{INBOX}/threads/{w.t_b}", headers=w.ws.headers())).status_code == 200


# ---------------------------------------------------------------- AC4 freight quotes


async def test_freight_quotes_list_and_compare_only_the_members_entities(
    client: httpx.AsyncClient, world: World
) -> None:
    w = world
    compare = {"lane": {"origin": "INNSA", "destination": "DEHAM"}, "equipment": "45G1"}

    async def compared(headers: dict[str, str]) -> set[uuid.UUID]:
        out = ok(await client.post(f"{FQ}/compare", json=compare, headers=headers))
        return {uuid.UUID(q["quote"]["id"]) for q in out["quotes"]}

    assert await _ids(client, FQ, w.member_a.headers) == {w.q_a, w.q_free}
    assert await _ids(client, FQ, w.member_a.headers, shipment_id=str(w.s_b)) == set()
    assert await compared(w.member_a.headers) == {w.q_a, w.q_free}
    assert await _ids(client, FQ, w.member_b.headers) == {w.q_b, w.q_free}
    assert await _ids(client, FQ, w.ws.headers()) == w.quotes
    assert await compared(w.ws.headers()) == w.quotes


async def test_another_entitys_freight_quote_is_404(
    client: httpx.AsyncClient, world: World
) -> None:
    w = world
    a = w.member_a.headers
    before = await _quote_version(w.ws, w.q_b)
    assert (await client.get(f"{FQ}/{w.q_b}", headers=a)).status_code == 404
    r = await client.put(
        f"{FQ}/{w.q_b}",
        json=_quote_body(w.provider, w.s_b),
        headers={**a, "If-Match": 'W/"1"'},
    )
    assert r.status_code == 404, r.text
    for action in ("confirm", "select", "request-booking"):
        r = await client.post(f"{FQ}/{w.q_b}/{action}", headers={**a, "If-Match": 'W/"1"'})
        assert r.status_code == 404, (action, r.text)
    assert await _quote_version(w.ws, w.q_b) == before
    assert (await client.get(f"{FQ}/{w.q_a}", headers=a)).status_code == 200
    assert (await client.get(f"{FQ}/{w.q_b}", headers=w.ws.headers())).status_code == 200


# ---------------------------------------------------------------- AC5 links


async def test_linking_to_another_entitys_record_is_refused(
    client: httpx.AsyncClient, world: World
) -> None:
    w = world
    a = w.member_a.headers
    r = await client.patch(
        f"{DOCS}/{w.d_free}",
        json={"shipment_id": str(w.s_b)},
        headers={**a, "If-Match": 'W/"1"'},
    )
    assert r.status_code == 422, r.text
    assert r.json()["details"]["code"] == "linked_record"
    assert (await _doc_row(w.ws, w.d_free))[0] == 1
    r = await client.post(
        f"{INBOX}/threads/{w.t_free}/link", json={"shipment_id": str(w.s_b)}, headers=a
    )
    assert r.status_code == 422, r.text
    assert r.json()["details"]["code"] == "link_target_missing"
    other = await client.post(FQ, json=_quote_body(w.provider, w.s_b), headers=a)
    unknown = await client.post(FQ, json=_quote_body(w.provider, uuid.uuid4()), headers=a)
    assert other.status_code == unknown.status_code == 400, other.text
    assert other.json()["details"] == unknown.json()["details"]
    assert other.json()["detail"] == unknown.json()["detail"]


async def test_linking_an_unlinked_thread_moves_it_into_the_entity(
    client: httpx.AsyncClient, world: World
) -> None:
    w = world
    a = w.member_a.headers
    assert (
        await client.get(f"{INBOX}/threads/{w.t_free}", headers=w.member_b.headers)
    ).status_code == 200
    linked = ok(
        await client.post(
            f"{INBOX}/threads/{w.t_free}/link", json={"shipment_id": str(w.s_a)}, headers=a
        )
    )
    assert linked["id"] == str(w.t_free)
    assert w.t_free in await _ids(client, f"{INBOX}/threads", a)
    assert (await client.get(f"{INBOX}/threads/{w.t_free}", headers=a)).status_code == 200
    assert w.t_free not in await _ids(client, f"{INBOX}/threads", w.member_b.headers)
    r = await client.get(f"{INBOX}/threads/{w.t_free}", headers=w.member_b.headers)
    assert r.status_code == 404


# ---------------------------------------------------------------- AC6 owner unchanged


@contextmanager
def _statements(engine: AsyncEngine) -> Iterator[list[str]]:
    statements: list[str] = []

    def record(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)


async def test_the_owner_sees_every_row(
    client: httpx.AsyncClient,
    world: World,
    api_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = world
    calls: list[tuple[uuid.UUID, ...]] = []
    real = entities_module.scope_options

    def spy(allowed: tuple[uuid.UUID, ...]) -> list[Any]:
        calls.append(allowed)
        return real(allowed)

    monkeypatch.setattr(entities_module, "scope_options", spy)
    owner = w.ws.headers()
    with _statements(api_engine) as sql:
        assert await _ids(client, DOCS, owner) == w.documents
        assert await _ids(client, f"{INBOX}/threads", owner) == w.threads
        assert await _ids(client, FQ, owner) == w.quotes
        for doc in w.documents:
            assert (await client.get(f"{DOCS}/{doc}", headers=owner)).status_code == 200
        for quote in w.quotes:
            assert (await client.get(f"{FQ}/{quote}", headers=owner)).status_code == 200
        assert (await client.get(f"{INBOX}/threads/{w.t_b}", headers=owner)).status_code == 200
    assert calls == []
    reads = [
        s
        for s in sql
        if "FROM documents" in s or "FROM message_threads" in s or "FROM freight_quotes" in s
    ]
    assert reads
    for statement in reads:
        assert "IN (SELECT shipments.id" not in statement, statement
        assert "IN (SELECT sales_orders.id" not in statement, statement
    # A restricted member goes through the same listener (the spy sees their scope).
    await _ids(client, DOCS, w.member_a.headers)
    assert calls
    assert all(c == (uuid.UUID(w.a),) for c in calls)


# ---------------------------------------------------------------- review round: sent messages


async def _send(
    client: httpx.AsyncClient, ws: Workspace, contact: str, party: str, kind: str, subject: object
) -> uuid.UUID:
    body = {
        "subject_type": kind,
        "subject_id": str(subject),
        "channel": "email",
        "party_id": party,
        "contact_ids": [contact],
        "subject": f"About {kind}",
        "body": "Please find the documents.",
        "confirm_first_contact": True,
    }
    return uuid.UUID(
        ok(await client.post(f"{API}/messages", json=body, headers=ws.headers()), 201)["id"]
    )


async def test_the_party_log_leaves_out_another_entitys_messages(
    client: httpx.AsyncClient, world: World
) -> None:
    """Messages sent on B's records or in B's conversations, and B's received mail, stay out of an
    A-only member's party log; a message sent from the party itself stays in."""
    w = world
    contact = ok(
        await client.post(
            f"{API}/parties/{w.customer}/contacts",
            json={
                "name": "Anna Buyer",
                "email": "anna@rhein-synthetic.example",
                "is_primary": True,
            },
            headers=w.ws.headers(),
        ),
        201,
    )["id"]
    sent_a = await _send(client, w.ws, contact, w.customer, "shipment", w.s_a)
    sent_b = await _send(client, w.ws, contact, w.customer, "shipment", w.s_b)
    sent_party = await _send(client, w.ws, contact, w.customer, "party", w.customer)
    t_b_party, received_b, _ = await _thread(
        w.ws, "B with the buyer", shipment=w.s_b, party=w.customer
    )
    reply_b = ok(
        await client.post(
            f"{INBOX}/threads/{t_b_party}/replies",
            json={"body": "Documents follow.", "confirm_first_contact": True},
            headers=w.ws.headers(),
        ),
        201,
    )["id"]
    _, received_a, _ = await _thread(w.ws, "A with the buyer", shipment=w.s_a, party=w.customer)
    hidden = {sent_b, uuid.UUID(reply_b), received_b}
    shown = {sent_a, sent_party, received_a}

    async def log(headers: dict[str, str]) -> set[uuid.UUID]:
        page = ok(
            await client.get(
                f"{API}/messages",
                params={"subject_type": "party", "subject_id": w.customer, "limit": 100},
                headers=headers,
            )
        )
        return {uuid.UUID(e["id"]) for e in page["items"]}

    mine = await log(w.member_a.headers)
    assert shown <= mine
    assert not mine & hidden
    owner = await log(w.ws.headers())
    assert shown | hidden <= owner


async def test_a_plain_read_of_messages_follows_the_thread(world: World) -> None:
    """Defence in depth: `select(Message)` / `select(MessageAttachment)` without a join to the
    thread still leave out another entity's conversations for a restricted session."""
    w = world
    async with tenant_session(_system(w.ws), w.ws.sessions) as s:
        every = set((await s.execute(select(Message.thread_id))).scalars())
        assert {w.t_a, w.t_b, w.t_order_b} <= every
        set_entity_scope(s.sync_session, [uuid.UUID(w.a)])
        scoped = set((await s.execute(select(Message.thread_id))).scalars())
        attachments = set((await s.execute(select(MessageAttachment.id))).scalars())
        unscoped = set(
            (
                await s.execute(select(Message.thread_id).execution_options(entity_scope=False))
            ).scalars()
        )
    assert scoped == {w.t_a, w.t_free, w.t_party}
    assert w.m_b_attachment not in attachments
    assert unscoped == every
