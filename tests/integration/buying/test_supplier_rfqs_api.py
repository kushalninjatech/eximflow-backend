"""Supplier RFQs over HTTP (#235, RFQ-01): creating a draft with its own reference series, sending
(one pending approval per supplier, nothing in the outbox), recording and replacing quotes, awarding
with an optional draft purchase order, the lock after award, and tenant isolation and permissions.
Synthetic data."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.approval import Approval
from app.models.audit import AuditLog, DomainEvent
from app.models.outbox import OutboxItem
from app.models.supplier_rfq import SupplierRfq, SupplierRfqQuote
from tests.integration.buying.support import API, PO, if_match, ok, party, post, problem, product
from tests.integration.conftest import Workspace
from tests.integration.orders_support import requirement
from tests.integration.payments.money_support import ctx

RFQS = f"{API}/purchasing/rfqs"
NOW = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def supplier(
    client: httpx.AsyncClient,
    ws: Workspace,
    name: str = "Ningbo Polyol Synthetic Co",
    *,
    country: str = "CN",
    email: bool = True,
    roles: tuple[str, ...] = ("supplier",),
) -> str:
    made = await party(client, ws, name, list(roles), country)
    if email:
        await post(
            client,
            f"{API}/parties/{made}/contacts",
            {"name": "Li Wei", "email": f"li.{uuid.uuid4().hex[:6]}@example.test"},
            ws.headers(),
        )
    return made


def rfq_body(product_id: str, suppliers: list[str], **kw: Any) -> dict[str, Any]:
    return {
        "product_id": product_id,
        "quantity": "16000",
        "unit": "KGM",
        "needed_by": "2027-01-15",
        "supplier_ids": suppliers,
        **kw,
    }


def quote_body(supplier_id: str, price: str = "0.99", **kw: Any) -> dict[str, Any]:
    return {
        "supplier_id": supplier_id,
        "unit_price": price,
        "currency": "USD",
        "lead_time_days": 35,
        "incoterm": "FOB",
        **kw,
    }


async def create(
    client: httpx.AsyncClient, ws: Workspace, body: dict[str, Any], key: str | None = None
) -> dict[str, Any]:
    headers = {**ws.headers(), "Idempotency-Key": key or f"rfq-{uuid.uuid4().hex[:8]}"}
    return dict(await post(client, RFQS, body, headers))


async def quoted(
    client: httpx.AsyncClient, ws: Workspace, rfq: dict[str, Any], body: dict[str, Any]
) -> dict[str, Any]:
    headers = {**ws.headers(), "Idempotency-Key": f"q-{uuid.uuid4().hex[:8]}"}
    return dict(ok(await client.post(f"{RFQS}/{rfq['id']}/quotes", json=body, headers=headers)))


class Setup:
    def __init__(self, product_id: str, s1: str, s2: str) -> None:
        self.product = product_id
        self.s1 = s1
        self.s2 = s2


async def setup(client: httpx.AsyncClient, ws: Workspace) -> Setup:
    return Setup(
        await product(client, ws),
        await supplier(client, ws, "Ningbo Polyol Synthetic Co"),
        await supplier(client, ws, "Pune Chemicals Synthetic", country="IN"),
    )


async def sent_rfq(client: httpx.AsyncClient, ws: Workspace, m: Setup) -> dict[str, Any]:
    return await create(client, ws, rfq_body(m.product, [m.s1, m.s2], send=True))


async def awardable(client: httpx.AsyncClient, ws: Workspace, m: Setup) -> dict[str, Any]:
    rfq = await sent_rfq(client, ws, m)
    await quoted(client, ws, rfq, quote_body(m.s1, "1.1000"))
    return await quoted(client, ws, rfq, quote_body(m.s2, "0.9900"))


# ---------------------------------------------------------------- AC1


async def test_ac1_create_draft_numbering(client: httpx.AsyncClient, ws: Workspace) -> None:
    m = await setup(client, ws)
    # A customer enquiry has its own series (`rfq`): it doesn't move the supplier one.
    customer = await party(client, ws, "Rotterdam Foods Synthetic BV", ["customer"], "NL")
    enquiry = await requirement(client, ws, customer)
    assert enquiry["ref"].startswith("RFQ-")
    assert not enquiry["ref"].startswith("RFQ-26-")

    headers = {**ws.headers(), "Idempotency-Key": "rfq-ac1"}
    r = await client.post(RFQS, json=rfq_body(m.product, [m.s1, m.s2], send=False), headers=headers)
    made = ok(r, 201)
    assert r.headers["ETag"] == 'W/"1"'
    assert made["ref"] == "RFQ-26-0001"
    assert made["status"] == "draft"
    assert made["supplier_ids"] == [m.s1, m.s2]
    assert (made["quantity"], made["unit"], made["needed_by"]) == (
        "16000.0000",
        "KGM",
        "2027-01-15",
    )
    assert made["sku"].startswith("SKU-")
    assert made["product_name"] == "Sorbitol 70% (synthetic)"
    assert made["quotes"] == []
    assert made["awarded_quote_id"] is None
    assert made["purchase_order_id"] is None
    assert made["version"] == 1
    assert {
        "id", "ref", "status", "product_id", "sku", "product_name", "quantity", "unit",
        "needed_by", "supplier_ids", "quotes", "awarded_quote_id", "purchase_order_id",
        "created_at", "version",
    } <= set(made)  # fmt: skip

    again = await client.post(
        RFQS, json=rfq_body(m.product, [m.s1, m.s2], send=False), headers=headers
    )
    assert ok(again, 201)["id"] == made["id"]  # the same key is the same RFQ
    second = await create(client, ws, rfq_body(m.product, [m.s1]))
    assert second["ref"] == "RFQ-26-0002"

    async with tenant_session(ctx(ws), ws.sessions) as s:
        rfq = (await s.execute(select(SupplierRfq).where(SupplierRfq.ref == "RFQ-26-0001"))).one()[
            0
        ]
        assert rfq.entity_id is not None  # the workspace's default entity (ADR 0130)
        audits = (
            (await s.execute(select(AuditLog.summary).where(AuditLog.subject_id == rfq.id)))
            .scalars()
            .all()
        )
        events = (
            (await s.execute(select(DomainEvent.type).where(DomainEvent.subject_id == rfq.id)))
            .scalars()
            .all()
        )
    assert audits == ["Created request for quotation RFQ-26-0001"]
    assert events == ["supplier_rfq.created"]


async def test_ac1_checks_the_product_and_every_supplier(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    m = await setup(client, ws)
    ghost = str(uuid.uuid4())
    r = await client.post(RFQS, json=rfq_body(ghost, [m.s1]), headers=ws.headers())
    problem(r, 404, "product_not_found")
    r = await client.post(RFQS, json=rfq_body(m.product, [m.s1, ghost]), headers=ws.headers())
    problem(r, 404, "supplier_not_found")
    foreign = await supplier(client, other_ws)
    r = await client.post(RFQS, json=rfq_body(m.product, [foreign]), headers=ws.headers())
    problem(r, 404, "supplier_not_found")
    customer = await supplier(client, ws, "Rotterdam Foods Synthetic BV", roles=("customer",))
    r = await client.post(RFQS, json=rfq_body(m.product, [customer]), headers=ws.headers())
    problem(r, 422, "not_a_supplier")
    r = await client.post(RFQS, json=rfq_body(m.product, []), headers=ws.headers())
    assert r.status_code == 422
    r = await client.post(
        RFQS, json=rfq_body(m.product, [m.s1], quantity="0"), headers=ws.headers()
    )
    assert r.status_code == 422
    # Nothing was created by the refusals, and no number was used.
    assert ok(await client.get(RFQS, headers=ws.headers()))["items"] == []
    made = await create(client, ws, rfq_body(m.product, [m.s1, m.s1]))
    assert made["supplier_ids"] == [m.s1]  # named twice, asked once
    assert made["ref"] == "RFQ-26-0001"


async def test_ac1_edit_a_draft_only(client: httpx.AsyncClient, ws: Workspace) -> None:
    m = await setup(client, ws)
    other = await product(client, ws, "Citric acid anhydrous (synthetic)", hs_code="291814")
    rfq = await create(client, ws, rfq_body(m.product, [m.s1]))
    url = f"{RFQS}/{rfq['id']}"
    r = await client.patch(
        url,
        json={"product_id": other, "quantity": "500", "needed_by": None, "supplier_ids": [m.s2]},
        headers=if_match(ws.headers(), 1),
    )
    edited = ok(r)
    assert (edited["product_id"], edited["quantity"], edited["needed_by"]) == (
        other,
        "500.0000",
        None,
    )
    assert edited["supplier_ids"] == [m.s2]
    assert edited["version"] == 2
    assert r.headers["ETag"] == 'W/"2"'
    # An empty change records nothing and keeps the version.
    r = await client.patch(url, json={}, headers=if_match(ws.headers(), 2))
    assert ok(r)["version"] == 2
    r = await client.patch(url, json={"quantity": "1"}, headers=ws.headers())
    assert r.status_code == 428
    r = await client.patch(url, json={"quantity": "1"}, headers=if_match(ws.headers(), 1))
    assert r.status_code == 412
    r = await client.patch(
        url, json={"product_id": str(uuid.uuid4())}, headers=if_match(ws.headers(), 2)
    )
    problem(r, 404, "product_not_found")
    # Once sent, the request is no longer a draft.
    sent = ok(await client.post(f"{url}/send", headers=if_match(ws.headers(), 2)))
    r = await client.patch(
        url, json={"quantity": "1"}, headers=if_match(ws.headers(), sent["version"])
    )
    problem(r, 409, "rfq_not_draft")


# ---------------------------------------------------------------- AC2


async def test_ac2_send_proposes_approvals(client: httpx.AsyncClient, ws: Workspace) -> None:
    m = await setup(client, ws)
    rfq = await create(client, ws, rfq_body(m.product, [m.s1, m.s2]))
    r = await client.post(f"{RFQS}/{rfq['id']}/send", headers=if_match(ws.headers(), 1))
    sent = ok(r)
    assert sent["status"] == "sent"
    assert sent["version"] == 2
    assert r.headers["ETag"] == 'W/"2"'

    async with tenant_session(ctx(ws), ws.sessions) as s:
        approvals = (
            (await s.execute(select(Approval).where(Approval.subject_id == uuid.UUID(rfq["id"]))))
            .scalars()
            .all()
        )
        outbox = (await s.execute(select(func.count()).select_from(OutboxItem))).scalar_one()
    assert len(approvals) == 2
    assert {str(a.recipient_party_id) for a in approvals} == {m.s1, m.s2}
    assert {(a.action_type, a.status, a.subject_type, a.channel) for a in approvals} == {
        ("send_message", "pending", "supplier_rfq", "email")
    }
    assert all(a.route == "require_approval" for a in approvals)
    assert outbox == 0  # nothing leaves before a person approves
    first = approvals[0].payload
    assert first["subject"].startswith("Request for quotation RFQ-26-0001: Sorbitol 70%")
    assert "16000 KGM" in first["body"]
    assert "2027-01-15" in first["body"]
    assert "agent" not in first["body"].lower()

    r = await client.post(f"{RFQS}/{rfq['id']}/send", headers=if_match(ws.headers(), 2))
    problem(r, 409, "rfq_not_draft")


async def test_ac2_create_and_send_in_one_call(client: httpx.AsyncClient, ws: Workspace) -> None:
    m = await setup(client, ws)
    made = await sent_rfq(client, ws, m)
    assert (made["status"], made["version"], made["ref"]) == ("sent", 2, "RFQ-26-0001")
    async with tenant_session(ctx(ws), ws.sessions) as s:
        count = (
            await s.execute(
                select(func.count())
                .select_from(Approval)
                .where(Approval.subject_id == uuid.UUID(made["id"]))
            )
        ).scalar_one()
        events = (
            (
                await s.execute(
                    select(DomainEvent.type)
                    .where(DomainEvent.subject_id == uuid.UUID(made["id"]))
                    .order_by(DomainEvent.id)  # UUIDv7: creation order (no ORDER BY was a flake)
                )
            )
            .scalars()
            .all()
        )
    assert count == 2
    assert events == ["supplier_rfq.created", "supplier_rfq.sent"]


async def test_ac2_a_supplier_without_an_email_contact_stops_the_send(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    m = await setup(client, ws)
    silent = await supplier(client, ws, "Silent Synthetic Traders", email=False)
    r = await client.post(
        RFQS, json=rfq_body(m.product, [m.s1, silent], send=True), headers=ws.headers()
    )
    problem(r, 422, "supplier_no_contact")
    async with tenant_session(ctx(ws), ws.sessions) as s:
        assert (await s.execute(select(func.count()).select_from(SupplierRfq))).scalar_one() == 0
        assert (await s.execute(select(func.count()).select_from(Approval))).scalar_one() == 0
    # As a draft it can be made and fixed; the send refuses and leaves it a draft.
    draft = await create(client, ws, rfq_body(m.product, [m.s1, silent]))
    r = await client.post(f"{RFQS}/{draft['id']}/send", headers=if_match(ws.headers(), 1))
    problem(r, 422, "supplier_no_contact")
    assert ok(await client.get(f"{RFQS}/{draft['id']}", headers=ws.headers()))["status"] == "draft"
    async with tenant_session(ctx(ws), ws.sessions) as s:
        assert (await s.execute(select(func.count()).select_from(Approval))).scalar_one() == 0


# ---------------------------------------------------------------- AC3


async def test_ac3_quotes(client: httpx.AsyncClient, ws: Workspace) -> None:
    m = await setup(client, ws)
    draft = await create(client, ws, rfq_body(m.product, [m.s1, m.s2]))
    url = f"{RFQS}/{draft['id']}/quotes"
    headers = {**ws.headers(), "Idempotency-Key": "q-draft"}
    problem(await client.post(url, json=quote_body(m.s1), headers=headers), 409, "rfq_not_sent")

    rfq = await sent_rfq(client, ws, m)
    url = f"{RFQS}/{rfq['id']}/quotes"
    first = await quoted(client, ws, rfq, quote_body(m.s2, "0.99", notes="Valid for 30 days"))
    assert first["status"] == "quoted"
    assert first["version"] == 3
    [q2] = first["quotes"]
    assert (q2["supplier_id"], q2["supplier_name"], q2["supplier_country"]) == (
        m.s2,
        q2["supplier_name"],
        "IN",
    )
    assert q2["supplier_name"].startswith("Pune Chemicals Synthetic")
    assert (q2["unit_price"], q2["currency"], q2["lead_time_days"], q2["incoterm"]) == (
        "0.9900",
        "USD",
        35,
        "FOB",
    )
    assert q2["notes"] == "Valid for 30 days"
    assert q2["valid_until"] is None

    # A second supplier's quote lists after the first (by received time).
    clock_later = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
    with clock.frozen_at(clock_later):
        second = await quoted(client, ws, rfq, quote_body(m.s1, "1.1000", currency="usd"))
    assert [q["supplier_id"] for q in second["quotes"]] == [m.s2, m.s1]
    assert second["quotes"][1]["currency"] == "USD"  # normalised

    # The same supplier's later quote replaces theirs; the audit trail keeps the first.
    with clock.frozen_at(datetime(2026, 12, 3, 9, 0, tzinfo=UTC)):
        replaced = await quoted(client, ws, rfq, quote_body(m.s2, "0.9500", lead_time_days=28))
    assert len(replaced["quotes"]) == 2
    new_q2 = next(q for q in replaced["quotes"] if q["supplier_id"] == m.s2)
    assert new_q2["id"] == q2["id"]
    assert new_q2["unit_price"] == "0.9500"
    assert new_q2["lead_time_days"] == 28
    assert new_q2["notes"] is None
    assert replaced["status"] == "quoted"
    async with tenant_session(ctx(ws), ws.sessions) as s:
        rows = (
            (
                await s.execute(
                    select(AuditLog)
                    .where(AuditLog.subject_id == uuid.UUID(rfq["id"]))
                    .order_by(AuditLog.created_at)
                )
            )
            .scalars()
            .all()
        )
        count = (
            await s.execute(
                select(func.count())
                .select_from(SupplierRfqQuote)
                .where(SupplierRfqQuote.rfq_id == uuid.UUID(rfq["id"]))
            )
        ).scalar_one()
    assert count == 2
    last = rows[-1]
    assert last.summary.startswith("Replaced the quote from Pune Chemicals Synthetic")
    assert last.changes["unit_price"] == {"from": "0.9900", "to": "0.9500"}
    assert last.changes["lead_time_days"] == {"from": 35, "to": 28}


async def test_ac3_validates_price_currency_and_supplier(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    m = await setup(client, ws)
    rfq = await sent_rfq(client, ws, m)
    url = f"{RFQS}/{rfq['id']}/quotes"

    async def attempt(body: dict[str, Any]) -> httpx.Response:
        headers = {**ws.headers(), "Idempotency-Key": f"q-{uuid.uuid4().hex[:8]}"}
        return await client.post(url, json=body, headers=headers)

    for price in ("0", "0.0000", "-1.5"):
        problem(await attempt(quote_body(m.s1, price)), 422, "amount_positive")
    for currency in ("ZZZ", "XAU", "dollars", "US"):
        problem(await attempt(quote_body(m.s1, currency=currency)), 422, "unknown_currency")
    outsider = await supplier(client, ws, "Not Invited Synthetic Ltd")
    problem(await attempt(quote_body(outsider)), 422, "supplier_not_invited")
    problem(await attempt(quote_body(str(uuid.uuid4()))), 404, "supplier_not_found")
    problem(
        await client.post(
            f"{RFQS}/{uuid.uuid4()}/quotes",
            json=quote_body(m.s1),
            headers={**ws.headers(), "Idempotency-Key": "q-ghost"},
        ),
        404,
        "rfq_not_found",
    )
    # A float price isn't exact: send it as a string.
    assert (await attempt({**quote_body(m.s1), "unit_price": 0.99})).status_code == 422
    assert (await attempt(quote_body(m.s1, incoterm="XYZ"))).status_code == 422
    after = ok(await client.get(f"{RFQS}/{rfq['id']}", headers=ws.headers()))
    assert after["quotes"] == []
    assert after["status"] == "sent"


async def test_ac3_a_quote_redelivered_with_its_key_is_recorded_once(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    m = await setup(client, ws)
    rfq = await sent_rfq(client, ws, m)
    url = f"{RFQS}/{rfq['id']}/quotes"
    headers = {**ws.headers(), "Idempotency-Key": "q-once"}
    first = ok(await client.post(url, json=quote_body(m.s1), headers=headers))
    again = ok(await client.post(url, json=quote_body(m.s1), headers=headers))
    assert again == first
    assert again["version"] == 3
    async with tenant_session(ctx(ws), ws.sessions) as s:
        events = (
            (
                await s.execute(
                    select(DomainEvent.type).where(DomainEvent.subject_id == uuid.UUID(rfq["id"]))
                )
            )
            .scalars()
            .all()
        )
    assert events.count("supplier_rfq.quote_added") == 1


# ---------------------------------------------------------------- AC4


async def test_ac4_award_creates_draft_po(client: httpx.AsyncClient, ws: Workspace) -> None:
    m = await setup(client, ws)
    rfq = await awardable(client, ws, m)
    winner = next(q for q in rfq["quotes"] if q["supplier_id"] == m.s2)
    assert rfq["version"] == 4
    r = await client.post(
        f"{RFQS}/{rfq['id']}/award",
        json={"quote_id": winner["id"], "create_purchase_order": True},
        headers=if_match(ws.headers(), 4),
    )
    awarded = ok(r)
    assert awarded["status"] == "awarded"
    assert awarded["version"] == 5
    assert awarded["awarded_quote_id"] == winner["id"]
    po_id = awarded["purchase_order_id"]
    assert po_id is not None

    po = ok(await client.get(f"{PO}/{po_id}", headers=ws.headers()))
    assert po["status"] == "draft"  # never issued from here
    assert po["supplier_id"] == m.s2
    assert (po["currency"], po["incoterm"]) == ("USD", "FOB")
    [line] = po["lines"]
    assert (line["product_id"], line["quantity"], line["unit"], line["unit_price"]) == (
        m.product,
        "16000.0000",
        "KGM",
        "0.9900",
    )
    assert "RFQ-26-0001" in (po["notes"] or "")
    # The RFQ's own entity carries over to the order.
    assert po["entity_id"] == awarded["entity_id"]

    async with tenant_session(ctx(ws), ws.sessions) as s:
        events = (
            (
                await s.execute(
                    select(DomainEvent).where(DomainEvent.subject_id == uuid.UUID(rfq["id"]))
                )
            )
            .scalars()
            .all()
        )
    # The query has no ORDER BY and events in one request share a timestamp: find it by type.
    awarded_events = [e for e in events if e.type == "supplier_rfq.awarded"]
    assert len(awarded_events) == 1
    assert "unit_price" not in str(awarded_events[0].payload)  # no prices in the activity feed


async def test_ac4_without_the_flag_no_po_is_created(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    m = await setup(client, ws)
    rfq = await awardable(client, ws, m)
    winner = rfq["quotes"][0]
    r = await client.post(
        f"{RFQS}/{rfq['id']}/award",
        json={"quote_id": winner["id"]},
        headers=if_match(ws.headers(), rfq["version"]),
    )
    awarded = ok(r)
    assert awarded["status"] == "awarded"
    assert awarded["purchase_order_id"] is None
    assert ok(await client.get(PO, headers=ws.headers()))["items"] == []


async def test_ac4_award_needs_a_quote_of_this_request(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    m = await setup(client, ws)
    rfq = await awardable(client, ws, m)
    other = await awardable(client, ws, m)
    foreign_quote = other["quotes"][0]["id"]
    url = f"{RFQS}/{rfq['id']}/award"
    for quote_id in (str(uuid.uuid4()), foreign_quote):
        r = await client.post(
            url, json={"quote_id": quote_id}, headers=if_match(ws.headers(), rfq["version"])
        )
        problem(r, 404, "quote_not_found")
    # Nothing was awarded by the refusals.
    assert ok(await client.get(f"{RFQS}/{rfq['id']}", headers=ws.headers()))["status"] == "quoted"
    # Before any quote, there is nothing to award.
    fresh = await sent_rfq(client, ws, m)
    r = await client.post(
        f"{RFQS}/{fresh['id']}/award",
        json={"quote_id": foreign_quote},
        headers=if_match(ws.headers(), fresh["version"]),
    )
    problem(r, 404, "quote_not_found")


async def test_ac4_the_order_follows_the_winning_quote_in_its_own_currency(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    m = await setup(client, ws)
    rfq = await sent_rfq(client, ws, m)
    done = await quoted(client, ws, rfq, quote_body(m.s1, "1.2500", currency="EUR"))
    quote = done["quotes"][0]
    r = await client.post(
        f"{RFQS}/{rfq['id']}/award",
        json={"quote_id": quote["id"], "create_purchase_order": True},
        headers=if_match(ws.headers(), done["version"]),
    )
    awarded = ok(r)
    po = ok(await client.get(f"{PO}/{awarded['purchase_order_id']}", headers=ws.headers()))
    assert po["supplier_id"] == m.s1
    assert po["currency"] == "EUR"
    assert po["lines"][0]["unit_price"] == "1.2500"


# ---------------------------------------------------------------- AC5


async def test_ac5_locked_after_award(client: httpx.AsyncClient, ws: Workspace) -> None:
    m = await setup(client, ws)
    rfq = await awardable(client, ws, m)
    winner = rfq["quotes"][1]
    awarded = ok(
        await client.post(
            f"{RFQS}/{rfq['id']}/award",
            json={"quote_id": winner["id"]},
            headers=if_match(ws.headers(), rfq["version"]),
        )
    )
    await _assert_locked(client, ws, m, awarded, winner["id"])


async def _assert_locked(
    client: httpx.AsyncClient, ws: Workspace, m: Setup, rfq: dict[str, Any], quote_id: str
) -> None:
    url = f"{RFQS}/{rfq['id']}"
    stale = if_match(ws.headers(), 1)  # an old ETag still gets the meaningful 409 first
    current = if_match(ws.headers(), rfq["version"])
    headers = {**ws.headers(), "Idempotency-Key": f"q-{uuid.uuid4().hex[:8]}"}
    problem(
        await client.post(f"{url}/quotes", json=quote_body(m.s1), headers=headers),
        409,
        "not_editable",
    )
    problem(await client.patch(url, json={"quantity": "1"}, headers=stale), 409, "not_editable")
    problem(await client.patch(url, json={"quantity": "1"}, headers=current), 409, "not_editable")
    problem(
        await client.post(f"{url}/award", json={"quote_id": quote_id}, headers=stale),
        409,
        "not_editable",
    )
    problem(
        await client.post(f"{url}/award", json={"quote_id": quote_id}, headers=current),
        409,
        "not_editable",
    )
    after = ok(await client.get(url, headers=ws.headers()))
    assert after["version"] == rfq["version"]
    assert after["quotes"] == rfq["quotes"]


async def test_ac5_locked_after_close_and_cancel(client: httpx.AsyncClient, ws: Workspace) -> None:
    m = await setup(client, ws)
    rfq = await awardable(client, ws, m)
    winner = rfq["quotes"][0]
    awarded = ok(
        await client.post(
            f"{RFQS}/{rfq['id']}/award",
            json={"quote_id": winner["id"]},
            headers=if_match(ws.headers(), rfq["version"]),
        )
    )
    closed = ok(
        await client.post(
            f"{RFQS}/{rfq['id']}/transitions",
            json={"to": "closed"},
            headers=if_match(ws.headers(), awarded["version"]),
        )
    )
    assert closed["status"] == "closed"
    await _assert_locked(client, ws, m, closed, winner["id"])

    cancelled_rfq = await sent_rfq(client, ws, m)
    cancelled = ok(
        await client.post(
            f"{RFQS}/{cancelled_rfq['id']}/transitions",
            json={"to": "cancelled", "reason": "Buying from stock instead"},
            headers=if_match(ws.headers(), cancelled_rfq["version"]),
        )
    )
    assert cancelled["status"] == "cancelled"
    await _assert_locked(client, ws, m, cancelled, winner["id"])


async def test_ac5_stale_if_match_is_412_and_missing_is_428(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    m = await setup(client, ws)
    rfq = await awardable(client, ws, m)
    url = f"{RFQS}/{rfq['id']}"
    body = {"quote_id": rfq["quotes"][0]["id"]}
    r = await client.post(f"{url}/award", json=body, headers=if_match(ws.headers(), 1))
    assert r.status_code == 412
    assert r.json()["details"]["current_version"] == rfq["version"]
    assert (await client.post(f"{url}/award", json=body, headers=ws.headers())).status_code == 428
    r = await client.post(
        f"{url}/transitions",
        json={"to": "cancelled", "reason": "Not needed"},
        headers=if_match(ws.headers(), 1),
    )
    assert r.status_code == 412
    r = await client.post(f"{url}/send", headers=if_match(ws.headers(), 99))
    problem(r, 409, "rfq_not_draft")  # the status answer comes before the version one
    assert ok(await client.get(url, headers=ws.headers()))["status"] == "quoted"


# ---------------------------------------------------------------- transitions


async def test_cancelling_needs_a_reason_and_withdraws_unapproved_emails(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    m = await setup(client, ws)
    rfq = await sent_rfq(client, ws, m)
    url = f"{RFQS}/{rfq['id']}/transitions"
    for body in ({"to": "cancelled"}, {"to": "cancelled", "reason": "   "}):
        r = await client.post(url, json=body, headers=if_match(ws.headers(), rfq["version"]))
        assert r.status_code == 422
    assert (
        await client.post(
            url, json={"to": "awarded"}, headers=if_match(ws.headers(), rfq["version"])
        )
    ).status_code == 422
    r = await client.post(
        url,
        json={"to": "cancelled", "reason": "Customer withdrew the enquiry"},
        headers=if_match(ws.headers(), rfq["version"]),
    )
    done = ok(r)
    assert done["status"] == "cancelled"
    assert done["status_reason"] == "Customer withdrew the enquiry"
    async with tenant_session(ctx(ws), ws.sessions) as s:
        statuses = (
            (
                await s.execute(
                    select(Approval.status).where(Approval.subject_id == uuid.UUID(rfq["id"]))
                )
            )
            .scalars()
            .all()
        )
        outbox = (await s.execute(select(func.count()).select_from(OutboxItem))).scalar_one()
        events = (
            (
                await s.execute(
                    select(DomainEvent.type).where(DomainEvent.subject_id == uuid.UUID(rfq["id"]))
                )
            )
            .scalars()
            .all()
        )
    assert statuses == ["cancelled", "cancelled"]
    assert outbox == 0
    assert "supplier_rfq.cancelled" in events  # unordered query: membership, not position
    # A cancelled request goes nowhere else.
    for to in ("closed", "cancelled"):
        r = await client.post(
            url,
            json={"to": to, "reason": "Again"},
            headers=if_match(ws.headers(), done["version"]),
        )
        problem(r, 409, "invalid_transition")


async def test_a_draft_cannot_be_closed_and_an_awarded_one_can_be_cancelled_or_closed(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    m = await setup(client, ws)
    draft = await create(client, ws, rfq_body(m.product, [m.s1]))
    url = f"{RFQS}/{draft['id']}/transitions"
    r = await client.post(url, json={"to": "closed"}, headers=if_match(ws.headers(), 1))
    problem(r, 409, "invalid_transition")
    r = await client.post(
        url, json={"to": "cancelled", "reason": "Duplicate"}, headers=if_match(ws.headers(), 1)
    )
    assert ok(r)["status"] == "cancelled"

    async def award_one() -> dict[str, Any]:
        rfq = await awardable(client, ws, m)
        return ok(
            await client.post(
                f"{RFQS}/{rfq['id']}/award",
                json={"quote_id": rfq["quotes"][0]["id"]},
                headers=if_match(ws.headers(), rfq["version"]),
            )
        )

    awarded = await award_one()
    cancelled = ok(
        await client.post(
            f"{RFQS}/{awarded['id']}/transitions",
            json={"to": "cancelled", "reason": "Changed our mind"},
            headers=if_match(ws.headers(), awarded["version"]),
        )
    )
    assert cancelled["status"] == "cancelled"
    assert cancelled["status_reason"] == "Changed our mind"
    again = await client.post(
        f"{RFQS}/{awarded['id']}/transitions",
        json={"to": "closed", "reason": "Too late"},
        headers=if_match(ws.headers(), cancelled["version"]),
    )
    problem(again, 409, "invalid_transition")

    awarded = await award_one()
    closed = ok(
        await client.post(
            f"{RFQS}/{awarded['id']}/transitions",
            json={"to": "closed", "reason": "Order placed"},
            headers=if_match(ws.headers(), awarded["version"]),
        )
    )
    assert closed["status"] == "closed"
    assert closed["status_reason"] == "Order placed"


# ---------------------------------------------------------------- reads


async def test_list_filters_search_and_paging(client: httpx.AsyncClient, ws: Workspace) -> None:
    m = await setup(client, ws)
    citric = await product(client, ws, "Citric acid anhydrous (synthetic)", hs_code="291814")
    first = await create(client, ws, rfq_body(m.product, [m.s1]))
    second = await create(client, ws, rfq_body(citric, [m.s1, m.s2], send=True))
    third = await create(client, ws, rfq_body(m.product, [m.s2]))

    page = ok(await client.get(RFQS, params={"limit": 2}, headers=ws.headers()))
    assert [r["id"] for r in page["items"]] == [third["id"], second["id"]]  # newest first
    assert page["next_cursor"] is not None
    rest = ok(
        await client.get(
            RFQS, params={"limit": 2, "cursor": page["next_cursor"]}, headers=ws.headers()
        )
    )
    assert [r["id"] for r in rest["items"]] == [first["id"]]
    assert rest["next_cursor"] is None

    async def ids(**params: str) -> list[str]:
        r = ok(await client.get(RFQS, params=params, headers=ws.headers()))
        return [row["id"] for row in r["items"]]

    assert await ids(status="sent") == [second["id"]]
    assert await ids(status="draft") == [third["id"], first["id"]]
    assert await ids(product_id=citric) == [second["id"]]
    assert await ids(q="citric") == [second["id"]]
    assert await ids(q=first["ref"]) == [first["id"]]
    assert await ids(q="100%_") == []  # LIKE wildcards are literal
    assert (
        await client.get(RFQS, params={"status": "bogus"}, headers=ws.headers())
    ).status_code == 422
    assert (await client.get(RFQS, params={"limit": 0}, headers=ws.headers())).status_code == 422
    # Quotes and labels come with the list.
    await quoted(client, ws, second, quote_body(m.s1))
    listed = ok(await client.get(RFQS, params={"status": "quoted"}, headers=ws.headers()))
    [row] = listed["items"]
    assert row["quotes"][0]["supplier_name"].startswith("Ningbo Polyol")
    assert row["product_name"] == "Citric acid anhydrous (synthetic)"


async def test_get_sets_the_etag(client: httpx.AsyncClient, ws: Workspace) -> None:
    m = await setup(client, ws)
    rfq = await create(client, ws, rfq_body(m.product, [m.s1]))
    r = await client.get(f"{RFQS}/{rfq['id']}", headers=ws.headers())
    assert ok(r)["id"] == rfq["id"]
    assert r.headers["ETag"] == 'W/"1"'
    problem(await client.get(f"{RFQS}/{uuid.uuid4()}", headers=ws.headers()), 404, "rfq_not_found")


async def test_record_subject_sub_resources_work_on_a_supplier_rfq(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """The subject CHECKs and registry accept `supplier_rfq` (comments, tasks)."""
    m = await setup(client, ws)
    rfq = await create(client, ws, rfq_body(m.product, [m.s1]))
    r = await client.post(
        f"{API}/comments",
        json={"subject_type": "supplier_rfq", "subject_id": rfq["id"], "body": "Chase Li Wei"},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    r = await client.get(
        f"{API}/comments",
        params={"subject_type": "supplier_rfq", "subject_id": rfq["id"]},
        headers=ws.headers(),
    )
    assert [c["body"] for c in ok(r)["items"]] == ["Chase Li Wei"]


# ---------------------------------------------------------------- AC6


async def test_ac6_isolation_and_permissions(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    m = await setup(client, ws)
    rfq = await awardable(client, ws, m)
    url = f"{RFQS}/{rfq['id']}"
    quote_id = rfq["quotes"][0]["id"]
    foreign = other_ws.headers()

    # Another workspace can't see or touch it: 404, as if it didn't exist.
    problem(await client.get(url, headers=foreign), 404, "rfq_not_found")
    assert ok(await client.get(RFQS, headers=foreign))["items"] == []
    problem(
        await client.patch(url, json={"quantity": "1"}, headers=if_match(foreign, 1)),
        404,
        "rfq_not_found",
    )
    problem(await client.post(f"{url}/send", headers=if_match(foreign, 1)), 404, "rfq_not_found")
    problem(
        await client.post(
            f"{url}/award", json={"quote_id": quote_id}, headers=if_match(foreign, rfq["version"])
        ),
        404,
        "rfq_not_found",
    )
    problem(
        await client.post(
            f"{url}/transitions",
            json={"to": "cancelled", "reason": "x"},
            headers=if_match(foreign, rfq["version"]),
        ),
        404,
        "rfq_not_found",
    )
    problem(
        await client.post(
            f"{url}/quotes",
            json=quote_body(m.s1),
            headers={**foreign, "Idempotency-Key": "q-foreign"},
        ),
        404,
        "rfq_not_found",
    )
    # RLS is forced: the other workspace's database session finds no rows of this one.
    async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
        for model in (SupplierRfq, SupplierRfqQuote):
            assert (await s.execute(select(func.count()).select_from(model))).scalar_one() == 0
    async with tenant_session(ctx(ws), ws.sessions) as s:
        assert (await s.execute(select(func.count()).select_from(SupplierRfq))).scalar_one() == 1

    # A viewer reads but can't write; so does anyone who is not signed in.
    viewer = await ws.add_member(Role.VIEWER)
    assert ok(await client.get(url, headers=viewer))["id"] == rfq["id"]
    assert len(ok(await client.get(RFQS, headers=viewer))["items"]) == 1
    # A role whose policy hides costs and suppliers sees the quotes without prices or names.
    seen = ok(await client.get(url, headers=viewer))
    assert seen["costs_visible"] is False
    assert seen["suppliers_visible"] is False
    assert seen["quotes"]
    for q in seen["quotes"]:
        assert q["unit_price"] is None
        assert q["supplier_name"] is None
        assert q["supplier_country"] is None
    writes: list[tuple[str, str, dict[str, Any]]] = [
        ("POST", RFQS, rfq_body(m.product, [m.s1])),
        ("PATCH", url, {"quantity": "1"}),
        ("POST", f"{url}/send", {}),
        ("POST", f"{url}/quotes", quote_body(m.s1)),
        ("POST", f"{url}/award", {"quote_id": quote_id}),
        ("POST", f"{url}/transitions", {"to": "cancelled", "reason": "x"}),
    ]
    for method, path, body in writes:
        r = await client.request(
            method,
            path,
            json=body or None,
            headers={**if_match(viewer, 1), "Idempotency-Key": f"v-{uuid.uuid4().hex[:6]}"},
        )
        assert r.status_code == 403, (method, path, r.text)
    assert (await client.get(url)).status_code == 401
    # Roles that write trade records can.
    buyer = await ws.add_member(Role.PURCHASING)
    assert ok(await client.get(url, headers=buyer))["status"] == "quoted"
    made = await post(
        client,
        RFQS,
        rfq_body(m.product, [m.s1]),
        {**buyer, "Idempotency-Key": "buyer-1"},
    )
    assert made["status"] == "draft"
