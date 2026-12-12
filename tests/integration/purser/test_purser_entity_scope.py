"""Purser for a member limited to some legal entities (#613, ADR 0130 §3): every tool reads and
drafts only within the member's entities; parties, rule packs and memory stay workspace-wide;
pending approvals (no entity) are not available to them; the owner still sees every entity.
Entity A is the workspace's default (the seeded demo); entity B is created through the API."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select, update

from app.ai.purser.tools import TOOLS_BY_NAME, Metric, ToolOutcome
from app.core import clock, copy
from app.core.constants import ActorType, Role
from app.core.purser_constants import ToolStatus
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.approval import Approval
from app.models.check import CheckRun, Discrepancy
from app.models.company import CompanyRegistration
from app.models.document import Document, DocumentField
from app.models.message import MessageThread
from app.models.shipment import Booking, Shipment
from app.repositories.activity import AuditRepository
from app.repositories.numbering import NumberingRepository
from app.repositories.shipment import ShipmentRepositories
from app.schemas.shipment import ShipmentCreate
from app.services.approval_service import ApprovalSettings
from app.services.numbering_service import NumberingService
from app.services.purser.sources import ModuleSources
from app.services.purser.toolbox import PurserToolbox, ToolContext
from app.services.purser_service import human_ctx
from app.services.shipments.coordinator import ShipmentCoordinator
from tests.integration.conftest import Workspace
from tests.integration.orders_support import line, sent_quotation
from tests.integration.payments.support import (
    API,
    invoice,
    ok,
    party,
    product,
    receivable,
    sales_order,
)
from tests.integration.purser.conftest import Demo, current_user, seed_demo, system_ctx

ENTITIES = f"{API}/entities"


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


async def _restricted(client: httpx.AsyncClient, ws: Workspace, entity_id: str) -> dict[str, str]:
    """A new admin (finance amounts visible) limited to one entity."""
    headers = await ws.add_member(Role.ADMIN)
    me = ok(await client.get(f"{API}/me", headers=headers))
    rows: Any = ok(await client.get(f"{API}/workspace/members", headers=ws.headers()))
    member = next(m for m in rows if m["user_id"] == me["user_id"])
    limited = ok(
        await client.put(
            f"{API}/workspace/members/{member['membership_id']}/entities",
            json={"entity_ids": [entity_id]},
            headers=ws.headers(),
        )
    )
    assert limited["restricted"] is True
    return headers


async def box(ws: Workspace, headers: dict[str, str] | None = None) -> PurserToolbox:
    user = await current_user(ws, headers)
    return PurserToolbox.on_sessions(
        ToolContext(ctx=human_ctx(user), actor=user, conversation_id=uuid.uuid4(), question="q?"),
        ws.sessions,
        approval_settings=ApprovalSettings(),
        sources=ModuleSources(ws.sessions),
    )


async def run(b: PurserToolbox, name: str, args: dict[str, Any]) -> ToolOutcome:
    tool = TOOLS_BY_NAME[name]
    return await b.execute(tool, tool.input_model.model_validate(args))


def _entity_ctx(ws: Workspace, entity: str) -> TenantContext:
    return TenantContext(
        tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM, entity_id=uuid.UUID(entity)
    )


async def _shipment_in(ws: Workspace, entity: str, customer: uuid.UUID, ref: str) -> uuid.UUID:
    ctx = _entity_ctx(ws, entity)
    async with tenant_session(ctx, ws.sessions) as s:
        numbering = NumberingService(
            ctx, NumberingRepository(s), AuditRepository(s), fiscal_year_start_month=1
        )
        created = await ShipmentCoordinator(
            ctx, ShipmentRepositories.from_session(s), numbering
        ).create(
            ShipmentCreate.model_validate(
                {
                    "customer_id": customer,
                    "destination_country": "KR",
                    "pod": "KRPUS",
                    "pol": "INNSA",
                    "incoterm": "CIF",
                    "payment_method": "lc_sight",
                }
            )
        )
        await s.execute(update(Shipment).where(Shipment.id == created.id).values(ref=ref))
        return created.id


async def _booking(ws: Workspace, shipment: uuid.UUID, carrier: uuid.UUID) -> None:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        s.add(
            Booking(
                tenant_id=ws.tenant_id,
                shipment_id=shipment,
                forwarder_id=carrier,
                status="confirmed",
                booking_number=f"BKG{uuid.uuid4().hex[:6].upper()}",
                vessel_name="Synthetic Comet",
                voyage_no="027W",
                is_current=True,
                si_cutoff=clock.now() + timedelta(days=2),
            )
        )


async def _open_discrepancy(ws: Workspace, shipment: uuid.UUID) -> None:
    now = clock.now()
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        check = CheckRun(
            tenant_id=ws.tenant_id,
            shipment_id=shipment,
            as_of=now.date(),
            started_at=now,
            finished_at=now,
            rules_source="starter",
            inputs={},
            input_sha256="3" * 64,
        )
        s.add(check)
        await s.flush()
        s.add(
            Discrepancy(
                tenant_id=ws.tenant_id,
                shipment_id=shipment,
                check_run_id=check.id,
                last_check_run_id=check.id,
                rule_key="consignee.match",
                rule_name="Consignee matches the LC",
                field_key="consignee.name",
                operator="exact",
                severity="blocking",
                subject_source="bl_draft",
                sources=[],
                explanation="Mismatch",
                fingerprint=uuid.uuid4().hex,
                status="open",
            )
        )


async def _document(
    ws: Workspace, shipment: uuid.UUID | None, number: str, **links: uuid.UUID
) -> uuid.UUID:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        doc = Document(
            tenant_id=ws.tenant_id,
            lineage_id=uuid.uuid4(),
            document_type_code="BL_DRAFT",
            source="received",
            status="in_review",
            shipment_id=shipment,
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
    party_id: uuid.UUID | None,
    shipment: uuid.UUID | None,
    order: uuid.UUID | None = None,
) -> uuid.UUID:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        t = MessageThread(
            tenant_id=ws.tenant_id,
            channel="email",
            provider="gmail",
            subject=subject,
            party_id=party_id,
            shipment_id=shipment,
            order_id=order,
            link_status="linked",
            summary=f"About {subject}",
            last_message_preview=f"Latest on {subject}",
            message_count=1,
            last_message_at=clock.now() - timedelta(hours=1),
        )
        s.add(t)
        await s.flush()
        return t.id


async def _approval_count(ws: Workspace) -> int:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        return int((await s.execute(select(func.count()).select_from(Approval))).scalar_one())


@dataclass(frozen=True)
class World:
    ws: Workspace
    demo: Demo
    a: str
    b: str
    owner: PurserToolbox
    member_a: PurserToolbox
    b_customer: uuid.UUID
    b_shipment: uuid.UUID
    b_product: uuid.UUID
    b_quotation: str
    b_invoice: str
    b_sales_order: str
    b_document: uuid.UUID
    b_thread: uuid.UUID
    a_invoice: str
    a_document: uuid.UUID
    loose_document: uuid.UUID
    b_party_thread: uuid.UUID

    @property
    def b_ids(self) -> frozenset[str]:
        """Every record of B a member limited to A must never see (B's customer is a party:
        workspace master data, not of an entity)."""
        return frozenset(
            {
                str(self.b_shipment),
                self.b_quotation,
                self.b_invoice,
                self.b_sales_order,
                str(self.b_document),
                str(self.b_thread),
            }
        )


def _leaks(out: ToolOutcome, ids: frozenset[str]) -> set[str]:
    seen = {str(r.id) for r in out.records} | {u.ref for u in out.untrusted if u.ref}
    blob = str(out.data)
    return (seen & ids) | {i for i in ids if i in blob}


@pytest.fixture
async def world(client: httpx.AsyncClient, ws: Workspace) -> World:
    demo = await seed_demo(client, ws)  # all in A, the default entity
    entities = ok(await client.get(ENTITIES, headers=ws.headers()))["items"]
    a = next(e for e in entities if e["is_default"])["id"]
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
    in_b = _in(ws, b)
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        s.add(
            CompanyRegistration(
                tenant_id=ws.tenant_id,
                entity_id=uuid.UUID(b),
                country="IN",
                type_code="LUT",
                number="AD2703260000004",
                valid_to=date(2099, 3, 31),
                print_on_documents=False,
            )
        )
    # A: an issued invoice, a document on A's shipment, a document linked to nothing.
    a_rec = await receivable(client, _in(ws, a))
    a_document = await _document(ws, demo.delayed, "BL-SYN-A")
    loose_document = await _document(ws, None, "CERT-SYN-LOOSE")
    await _open_discrepancy(ws, demo.at_risk)
    # B: its own customer, shipment with a near SI cut-off, an open discrepancy, a sent quotation
    # for a product quoted only in B, an issued invoice, a document and a thread on the shipment.
    b_customer = uuid.UUID(await party(client, in_b, "Synthetic B-only Buyer", ["customer"]))
    b_shipment = await _shipment_in(ws, b, b_customer, "EXP-B1")
    await _booking(ws, b_shipment, demo.forwarder)
    await _open_discrepancy(ws, b_shipment)
    b_product = await product(client, in_b)
    b_quotation = await sent_quotation(
        client, in_b, str(b_customer), [line(b_product, qty="100", price="9.9900")]
    )
    b_so = await sales_order(client, in_b, str(b_customer))
    b_invoice = await invoice(client, in_b, b_so["id"], lut=False)
    b_document = await _document(ws, b_shipment, "BL-SYN-B")
    b_thread = await _thread(ws, "EXP-B1 booking", party_id=b_customer, shipment=b_shipment)
    b_party_thread = await _thread(ws, "Hello from the B buyer", party_id=b_customer, shipment=None)
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        entity_of = {i: e for i, e in (await s.execute(select(Shipment.id, Shipment.entity_id)))}
    assert entity_of[b_shipment] == uuid.UUID(b)
    assert entity_of[demo.delayed] == uuid.UUID(a)
    member_a = await _restricted(client, ws, a)
    return World(
        ws=ws,
        demo=demo,
        a=a,
        b=b,
        owner=await box(ws),
        member_a=await box(ws, member_a),
        b_customer=b_customer,
        b_shipment=b_shipment,
        b_product=uuid.UUID(b_product),
        b_quotation=b_quotation["id"],
        b_invoice=b_invoice["id"],
        b_sales_order=b_so["id"],
        b_document=b_document,
        b_thread=b_thread,
        a_invoice=a_rec.invoice["id"],
        a_document=a_document,
        loose_document=loose_document,
        b_party_thread=b_party_thread,
    )


# ---------------------------------------------------------------- AC2 shipment reads


async def test_search_shipments_finds_only_the_members_entities(world: World) -> None:
    w = world
    assert w.member_a.tc.actor.entity_ids == frozenset({uuid.UUID(w.a)})
    out = await run(w.member_a, "search_shipments", {})
    assert out.status is ToolStatus.OK, out.message
    assert {r.id for r in out.records} == {w.demo.delayed, w.demo.at_risk}
    assert not _leaks(out, w.b_ids)
    assert "EXP-B1" not in str(out.data)
    exact = await run(w.member_a, "search_shipments", {"q": "EXP-B1"})
    assert exact.status is ToolStatus.OK
    assert exact.records == ()
    assert not _leaks(exact, w.b_ids)


async def test_get_shipment_of_another_entity_is_not_found(world: World) -> None:
    w = world
    out = await run(w.member_a, "get_shipment", {"shipment_id": str(w.b_shipment)})
    assert out.status is ToolStatus.ERROR
    assert out.message == copy.PURSER["not_found"]
    assert out.records == ()
    mine = await run(w.member_a, "get_shipment", {"shipment_id": str(w.demo.delayed)})
    assert mine.status is ToolStatus.OK, mine.message


async def test_list_cutoffs_lists_only_the_members_entities(world: World) -> None:
    w = world
    out = await run(w.member_a, "list_cutoffs", {"within_days": 7})
    assert out.status is ToolStatus.OK, out.message
    assert {r.id for r in out.records} == {w.demo.at_risk}
    assert not _leaks(out, w.b_ids)
    owner = await run(w.owner, "list_cutoffs", {"within_days": 7})
    assert w.b_shipment in {r.id for r in owner.records}


# ---------------------------------------------------------------- AC3 metrics


def _total(out: ToolOutcome) -> int:
    rows: Any = out.data["rows"]
    return sum(int(r["count"]) for r in rows)


@pytest.mark.parametrize(
    "metric",
    [m for m in Metric if m not in {Metric.PENDING_APPROVALS_BY_AUTOMATION}],
)
async def test_query_metrics_count_only_the_members_entities(world: World, metric: Metric) -> None:
    w = world
    args = {"metric": metric.value}
    mine = await run(w.member_a, "query_metrics", args)
    owner = await run(w.owner, "query_metrics", args)
    if metric is Metric.FREIGHT_QUOTE_COMPARISON:
        # Freight quotes have no entity: the same for both (Decision 6).
        assert mine.status is owner.status
        assert mine.data == owner.data
        return
    assert mine.status is ToolStatus.OK, (metric, mine.message)
    assert owner.status is ToolStatus.OK, (metric, owner.message)
    assert not _leaks(mine, w.b_ids), metric
    match metric:
        case Metric.SHIPMENTS_BY_PHASE | Metric.SHIPMENTS_BY_RISK | Metric.SHIPMENTS_BY_DESTINATION:
            assert _total(mine) == 2
            assert _total(owner) == 3
        case Metric.OPEN_DISCREPANCIES_BY_SEVERITY:
            assert _total(mine) == 1
            assert _total(owner) == 2
        case Metric.QUOTATIONS_BY_STATUS:
            assert _total(owner) == _total(mine) + 1
        case Metric.SHIPMENT_VALUE_BY_CUSTOMER:
            rows: Any = mine.data["rows"]
            assert str(w.b_customer) not in {r["customer_id"] for r in rows}
        case Metric.RECEIVABLES_AGEING:
            assert {str(r.id) for r in mine.records} == {w.a_invoice}
            assert {w.a_invoice, w.b_invoice} <= {str(r.id) for r in owner.records}
        case Metric.INCENTIVE_CLAIMS_PENDING:
            pass  # ok, and no record of B (checked above)
        case _:  # pragma: no cover
            raise AssertionError(metric)
    # A customer of B only: empty rows, not an error.
    if metric is Metric.SHIPMENTS_BY_PHASE:
        none = await run(w.member_a, "query_metrics", {**args, "customer_id": str(w.b_customer)})
        assert none.status is ToolStatus.OK
        assert none.data["rows"] == []


async def test_pending_approvals_metric_is_not_available_to_a_limited_member(
    world: World,
) -> None:
    w = world
    drafted = await run(
        w.owner, "draft_message", {"party_id": str(w.demo.busan), "body": "x", "reason": "r"}
    )
    assert drafted.status is ToolStatus.OK, drafted.message
    args = {"metric": "pending_approvals_by_automation"}
    out = await run(w.member_a, "query_metrics", args)
    assert out.status is ToolStatus.NOT_AVAILABLE
    assert out.message == copy.PURSER_NOT_AVAILABLE["approvals_all_entities"]
    owner = await run(w.owner, "query_metrics", args)
    assert owner.status is ToolStatus.OK
    assert _total(owner) >= 1


# ---------------------------------------------------------------- AC4 module sources


async def test_get_receivables_lists_only_the_members_invoices(world: World) -> None:
    w = world
    out = await run(w.member_a, "get_receivables", {})
    assert out.status is ToolStatus.OK, out.message
    assert {str(r.id) for r in out.records} == {w.a_invoice}
    assert not _leaks(out, w.b_ids)
    b_only = await run(w.member_a, "get_receivables", {"party_id": str(w.b_customer)})
    assert b_only.status is ToolStatus.OK
    assert b_only.data["invoices"] == []
    assert b_only.records == ()
    owner = await run(w.owner, "get_receivables", {})
    assert {w.a_invoice, w.b_invoice} <= {str(r.id) for r in owner.records}


async def test_get_tracking_of_another_entitys_shipment_is_not_found(world: World) -> None:
    w = world
    out = await run(w.member_a, "get_tracking", {"shipment_id": str(w.b_shipment)})
    assert out.status is ToolStatus.ERROR
    assert out.message == copy.PURSER["not_found"]
    assert out.records == ()
    owner = await run(w.owner, "get_tracking", {"shipment_id": str(w.b_shipment)})
    assert owner.status is ToolStatus.OK, owner.message


# ---------------------------------------------------------------- AC5 documents and messages


async def test_search_documents_leaves_out_another_entitys_documents(world: World) -> None:
    w = world
    # Documents the API generated on the way (proformas, quotations, invoices) count too: those
    # linked to a record of B are hidden, the rest stay.
    async with tenant_session(system_ctx(w.ws), w.ws.sessions) as s:
        docs = (
            await s.execute(
                select(
                    Document.id,
                    Document.shipment_id,
                    Document.sales_order_id,
                    Document.purchase_order_id,
                    Document.quotation_id,
                ).where(Document.is_current.is_(True))
            )
        ).all()
    b_docs = {d[0] for d in docs if {str(x) for x in d[1:] if x is not None} & w.b_ids}
    assert w.b_document in b_docs
    expected = {d[0] for d in docs} - b_docs
    assert {w.a_document, w.loose_document} <= expected
    out = await run(w.member_a, "search_documents", {"limit": 25})
    assert out.status is ToolStatus.OK, out.message
    assert {r.id for r in out.records} == expected
    assert not {r.id for r in out.records} & b_docs
    assert not _leaks(out, w.b_ids)
    assert all("BL-SYN-B" not in u.text for u in out.untrusted)
    by_b = await run(w.member_a, "search_documents", {"shipment_id": str(w.b_shipment)})
    assert by_b.status is ToolStatus.OK
    assert by_b.records == ()
    assert not by_b.untrusted


async def test_documents_linked_to_any_record_of_another_entity_are_hidden(
    world: World,
) -> None:
    """Spec §7 edge cases, on documents written here (not the API's own): every link must be in
    the member's entities."""
    w = world
    b_order = uuid.UUID(w.b_sales_order)
    only_b_order = await _document(w.ws, None, "PL-SYN-B-SO", sales_order_id=b_order)
    only_b_quote = await _document(w.ws, None, "PL-SYN-B-QT", quotation_id=uuid.UUID(w.b_quotation))
    a_ship_b_order = await _document(w.ws, w.demo.delayed, "BL-SYN-AB", sales_order_id=b_order)
    hidden = {only_b_order, only_b_quote, a_ship_b_order}
    mine = await run(w.member_a, "search_documents", {"limit": 25})
    assert mine.status is ToolStatus.OK, mine.message
    assert not {r.id for r in mine.records} & hidden
    assert not {u.ref for u in mine.untrusted} & {str(x) for x in hidden}
    assert w.a_document in {r.id for r in mine.records}
    on_a = await run(w.member_a, "search_documents", {"shipment_id": str(w.demo.delayed)})
    assert {r.id for r in on_a.records} == {w.a_document}
    owner = await run(w.owner, "search_documents", {"limit": 25})
    assert hidden <= {r.id for r in owner.records}


async def test_a_thread_about_another_entitys_order_is_hidden(world: World) -> None:
    w = world
    b_order_thread = await _thread(
        w.ws, "PO for the B order", party_id=None, shipment=None, order=uuid.UUID(w.b_sales_order)
    )
    mine = await run(w.member_a, "search_messages", {"limit": 25})
    assert mine.status is ToolStatus.OK, mine.message
    assert b_order_thread not in {r.id for r in mine.records}
    assert str(b_order_thread) not in {u.ref for u in mine.untrusted}
    by_q = await run(w.member_a, "search_messages", {"q": "PO for the B order"})
    assert by_q.records == ()
    owner = await run(w.owner, "search_messages", {"limit": 25})
    assert b_order_thread in {r.id for r in owner.records}


async def test_search_messages_leaves_out_another_entitys_threads(world: World) -> None:
    w = world
    out = await run(w.member_a, "search_messages", {})
    assert out.status is ToolStatus.OK, out.message
    ids = {r.id for r in out.records}
    assert w.b_thread not in ids
    # Linked to A's shipment; linked only to a party (also B's customer): still visible.
    assert {w.demo.thread, w.demo.quote_thread, w.b_party_thread} <= ids
    assert not _leaks(out, w.b_ids)
    for args in ({"q": "EXP-B1"}, {"shipment_id": str(w.b_shipment)}):
        found = await run(w.member_a, "search_messages", args)
        assert found.status is ToolStatus.OK
        assert found.records == (), args
        assert not found.untrusted, args


# ---------------------------------------------------------------- AC6 drafts


async def test_draft_message_about_another_entitys_shipment_is_refused(world: World) -> None:
    w = world
    before = await _approval_count(w.ws)
    for shipment in (w.b_shipment, uuid.uuid4()):
        out = await run(
            w.member_a,
            "draft_message",
            {
                "party_id": str(w.demo.busan),
                "body": "Update on your shipment",
                "shipment_id": str(shipment),
                "reason": "asked",
            },
        )
        assert out.status is ToolStatus.ERROR
        assert out.message == copy.PURSER["not_found"]
    assert await _approval_count(w.ws) == before
    mine = await run(
        w.member_a,
        "draft_message",
        {
            "party_id": str(w.demo.busan),
            "body": "Update on your shipment",
            "shipment_id": str(w.demo.at_risk),
            "reason": "asked",
        },
    )
    assert mine.status is ToolStatus.OK, mine.message
    assert await _approval_count(w.ws) == before + 1


async def test_draft_document_about_another_entitys_shipment_is_refused(world: World) -> None:
    w = world
    before = await _approval_count(w.ws)
    out = await run(
        w.member_a,
        "draft_document",
        {
            "kind": "buyer_update",
            "title": "Status update",
            "shipment_id": str(w.b_shipment),
            "reason": "asked",
        },
    )
    assert out.status is ToolStatus.ERROR
    assert out.message == copy.PURSER["not_found"]
    assert await _approval_count(w.ws) == before
    prices = await run(
        w.member_a,
        "draft_document",
        {
            "kind": "price_list",
            "title": "Price list",
            "product_ids": [str(w.demo.cotton), str(w.b_product)],
            "currency": "USD",
            "reason": "asked",
        },
    )
    assert prices.status is ToolStatus.OK, prices.message
    async with tenant_session(system_ctx(w.ws), w.ws.sessions) as s:
        approval = await s.get(Approval, prices.approval_ids[0])
        assert approval is not None
        lines = {x["product_id"]: x for x in approval.payload["lines"]}
    assert lines[str(w.demo.cotton)]["unit_price"] == "3.4500"
    assert lines[str(w.b_product)]["unit_price"] is None


async def test_draft_quotation_prices_only_from_the_members_quotations(world: World) -> None:
    w = world
    before = await _approval_count(w.ws)
    out = await run(
        w.member_a,
        "draft_quotation",
        {
            "customer_id": str(w.b_customer),
            "currency": "USD",
            "lines": [{"product_id": str(w.b_product), "quantity": "10", "unit": "KGM"}],
            "reason": "asked",
        },
    )
    assert out.status is ToolStatus.ERROR
    assert out.message == copy.PURSER["no_prices"]
    assert await _approval_count(w.ws) == before
    mine = await run(
        w.member_a,
        "draft_quotation",
        {
            "customer_id": str(w.demo.busan),
            "currency": "USD",
            "lines": [{"product_id": str(w.demo.cotton), "quantity": "10", "unit": "KGM"}],
            "reason": "asked",
        },
    )
    assert mine.status is ToolStatus.OK, mine.message
    async with tenant_session(system_ctx(w.ws), w.ws.sessions) as s:
        approval = await s.get(Approval, mine.approval_ids[0])
        assert approval is not None
        [quoted] = approval.payload["lines"]
    assert quoted["unit_price"] == "3.4500"
    owner = await run(
        w.owner,
        "draft_quotation",
        {
            "customer_id": str(w.b_customer),
            "currency": "USD",
            "lines": [{"product_id": str(w.b_product), "quantity": "10", "unit": "KGM"}],
            "reason": "asked",
        },
    )
    assert owner.status is ToolStatus.OK, owner.message


# ---------------------------------------------------------------- AC7 workspace-wide tools


async def test_get_party_is_workspace_wide(world: World) -> None:
    w = world
    out = await run(w.member_a, "get_party", {"party_id": str(w.b_customer)})
    assert out.status is ToolStatus.OK, out.message
    assert out.data["id"] == str(w.b_customer)
    owner = await run(w.owner, "get_party", {"party_id": str(w.b_customer)})
    assert out.data == owner.data


async def test_propose_rule_works_for_a_limited_member(world: World) -> None:
    w = world
    before = await _approval_count(w.ws)
    out = await run(
        w.member_a,
        "propose_rule",
        {
            "title": "Fumigation certificate for cotton to KR",
            "document_type": "COO",
            "destination_countries": ["KR"],
            "reason": "asked",
        },
    )
    assert out.status is ToolStatus.OK, out.message
    assert out.data["rule_suggestion_id"]
    assert await _approval_count(w.ws) == before + 1


async def test_propose_memory_works_for_a_limited_member(world: World) -> None:
    w = world
    before = await _approval_count(w.ws)
    out = await run(
        w.member_a,
        "propose_memory",
        {
            "scope": "party",
            "scope_id": str(w.b_customer),
            "kind": "preference",
            "text": "Wants invoices in one combined PDF",
            "reason": "said so",
        },
    )
    assert out.status is ToolStatus.OK, out.message
    assert out.data["status"] == "proposed"
    assert out.memory_ids
    assert await _approval_count(w.ws) == before + 1


# ---------------------------------------------------------------- AC8 run_report and the owner


async def test_run_report_shows_only_the_members_rows(world: World) -> None:
    w = world
    args = {"report_key": "shipment-register"}
    mine = await run(w.member_a, "run_report", args)
    assert mine.status is ToolStatus.OK, mine.message
    assert "EXP-B1" not in str(mine.data)
    assert not _leaks(mine, w.b_ids)
    assert {"EXP-0377", "EXP-0384"} <= {r.label for r in mine.records}
    owner = await run(w.owner, "run_report", args)
    assert owner.status is ToolStatus.OK, owner.message
    assert "EXP-B1" in str(owner.data)
    assert w.b_shipment in {r.id for r in owner.records}


async def test_the_owner_still_sees_every_entity(world: World) -> None:
    w = world
    assert w.owner.tc.actor.entity_ids is None
    ships = await run(w.owner, "search_shipments", {})
    assert w.b_shipment in {r.id for r in ships.records}
    docs = await run(w.owner, "search_documents", {"limit": 25})
    assert {w.a_document, w.b_document, w.loose_document} <= {r.id for r in docs.records}
    msgs = await run(w.owner, "search_messages", {})
    assert {w.b_thread, w.demo.thread} <= {r.id for r in msgs.records}
    phases = await run(w.owner, "query_metrics", {"metric": "shipments_by_phase"})
    assert _total(phases) == 3
