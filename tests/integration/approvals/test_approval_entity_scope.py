"""Approvals for a member limited to some legal entities (#631, ADR 0130 §3): an approval stores the
entity of the record it is about when it is proposed; a restricted member lists, counts, reads and
decides only their entities' approvals plus the ones that belong to no entity (rules, memory,
settings); another entity's approval is 404 and stays as it was. Purser's drafted quotation lands in
the drafter's entity. System reads (dedupe, closing a record's pending approvals, the autonomy
caps) stay workspace-wide.

Entity A is the workspace's default; entity B is created through the API. Shipments, the order and
its invoice are made through the API in their entity; the document is inserted as intake would
(a system session); approvals are proposed through `ApprovalService.propose` by an automation."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update

from app.ai.purser.tools import TOOLS_BY_NAME, ToolOutcome
from app.core.approval_constants import ActionType, AutomationKey, RecipientClass
from app.core.constants import ActorType, Role
from app.core.exceptions import BadRequestError
from app.core.purser_constants import ToolStatus
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.approval import Approval
from app.models.desk import DeskCase
from app.models.document import Document
from app.repositories.approval import ApprovalRepositories
from app.repositories.autonomy_counts import AutonomyCountRepository
from app.schemas.auth import CurrentUser
from app.services.approval_service import ApprovalService, ApprovalSettings
from app.services.purser.sources import ModuleSources
from app.services.purser.toolbox import PurserToolbox, ToolContext
from app.services.purser_service import human_ctx
from tests.integration.approvals.conftest import (
    Recipient,
    actor,
    make_recipient,
    proposal,
    propose,
    settings,
)
from tests.integration.conftest import Workspace
from tests.integration.orders_support import line, sent_quotation
from tests.integration.payments.support import invoice, product, sales_order

API = "/api/v1"
ENTITIES = f"{API}/entities"
APPROVALS = f"{API}/approvals"
NAV = f"{API}/me/nav-counts"
PACKS = f"{API}/rule-packs"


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


def _limited(ws: Workspace, entity: str) -> TenantContext:
    """An automation running in a restricted member's transaction (limited to `entity`)."""
    eid = uuid.UUID(entity)
    return TenantContext(
        tenant_id=ws.tenant_id,
        actor_type=ActorType.AI,
        entity_id=eid,
        entity_scope=frozenset({eid}),
    )


async def _restricted(client: httpx.AsyncClient, ws: Workspace, *entity_ids: str) -> dict[str, str]:
    """A new admin (holds `approvals:decide`) limited to `entity_ids`."""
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
    return headers


async def _party(client: httpx.AsyncClient, ws: Workspace, name: str) -> str:
    body = {
        "legal_name": f"{name} {uuid.uuid4().hex[:6]}",
        "roles": ["customer"],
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
        return doc.id


async def _rule_suggestion(client: httpx.AsyncClient, ws: Workspace) -> uuid.UUID:
    """A proposed rule in a published pack (approving it accepts it into the pack)."""
    code = f"P631-{uuid.uuid4().hex[:6]}"
    rule = {
        "rule_key": "syn.ci",
        "name": "Commercial invoice",
        "document_type_code": "CI",
        "provider": "seller",
        "needed_by_stage": "docs",
    }
    pack = ok(
        await client.post(
            PACKS,
            json={"code": code, "name": code, "jurisdiction": "_global", "rules": [rule]},
            headers=ws.headers(),
        ),
        201,
    )
    ok(
        await client.post(
            f"{PACKS}/{pack['id']}/publish",
            headers={**ws.headers(), "If-Match": f'W/"{pack["version"]}"'},
        )
    )
    suggestion = ok(
        await client.post(
            f"{API}/rule-suggestions",
            json={
                "title": "Add the bill of lading",
                "rule_pack_id": pack["id"],
                "proposed_rule": {**rule, "rule_key": "syn.bl", "document_type_code": "BL"},
                "evidence": [{"kind": "manual", "ref": "syn", "summary": "Synthetic"}],
            },
            headers=ws.headers(),
        ),
        201,
    )
    return uuid.UUID(suggestion["id"])


async def _entity_of(ws: Workspace, approval_id: uuid.UUID) -> uuid.UUID | None:
    async with tenant_session(_system(ws), ws.sessions) as s:
        row = await s.get(Approval, approval_id)
        assert row is not None
        return row.entity_id


async def _approval(ws: Workspace, approval_id: uuid.UUID) -> Approval:
    async with tenant_session(_system(ws), ws.sessions) as s:
        row = await s.get(Approval, approval_id)
        assert row is not None
        return row


async def _pending(client: httpx.AsyncClient, headers: dict[str, str]) -> tuple[set[str], Any]:
    page = ok(await client.get(APPROVALS, params={"status": "pending"}, headers=headers))
    return {i["id"] for i in page["items"]}, page["counts"]


# ---------------------------------------------------------------- the world


@dataclass(frozen=True)
class World:
    ws: Workspace
    a: str
    b: str
    s_a: uuid.UUID
    s_b: uuid.UUID
    inv_b: uuid.UUID
    d_b: uuid.UUID
    recipient: Recipient
    ap_a: uuid.UUID
    ap_b: uuid.UUID
    ap_inv_b: uuid.UUID
    ap_doc_b: uuid.UUID
    ap_rule: uuid.UUID
    member_a: dict[str, str]
    member_b: dict[str, str]

    @property
    def every(self) -> set[str]:
        ids = {self.ap_a, self.ap_b, self.ap_inv_b, self.ap_doc_b, self.ap_rule}
        return {str(i) for i in ids}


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
    customer = await _party(client, ws, "Rhein Synthetic Chemie")
    s_a = await _shipment(client, _in(ws, a), customer)
    s_b = await _shipment(client, _in(ws, b), customer)
    so_b = await sales_order(client, _in(ws, b), customer)
    inv = await invoice(client, ws, so_b["id"], headers=_in(ws, b).headers(), lut=False, draft=True)
    inv_b = uuid.UUID(inv["id"])
    d_b = await _document(ws, "BL-SYN-631-B", shipment_id=s_b)
    suggestion = await _rule_suggestion(client, ws)
    rec = await make_recipient(ws)

    async def message(subject: uuid.UUID, **kw: Any) -> uuid.UUID:
        out = await propose(
            ws,
            proposal(
                rec, action_type=ActionType.SEND_MESSAGE, subject_type="shipment",
                subject_id=subject, **kw,
            ),
        )  # fmt: skip
        return out.approval.id

    ap_a = await message(s_a, summary="Booking update for the A shipment")
    ap_b = await message(s_b, summary="Booking update for the B shipment")
    ap_inv_b = (
        await propose(
            ws,
            proposal(
                rec,
                automation=AutomationKey.COLLECTIONS,
                action_type=ActionType.SEND_PAYMENT_REMINDER,
                summary="Payment reminder for the B invoice",
                subject_type="invoice",
                subject_id=inv_b,
            ),
        )
    ).approval.id
    ap_doc_b = (
        await propose(
            ws,
            proposal(
                None,
                automation=AutomationKey.DOCUMENT_READING,
                action_type=ActionType.FINALIZE_DOCUMENT,
                summary="Finalise the B bill of lading",
                channel=None,
                subject_type="document",
                subject_id=d_b,
                payload={"document_id": str(d_b)},
            ),
        )
    ).approval.id
    ap_rule = (
        await propose(
            ws,
            proposal(
                None,
                automation=AutomationKey.PURSER,
                action_type=ActionType.ADOPT_RULE,
                summary="Add rule: bill of lading",
                channel=None,
                subject_type="rule_suggestion",
                subject_id=suggestion,
                payload={
                    "suggestion_id": str(suggestion),
                    "title": "Add the bill of lading",
                    "document_type": "BL",
                },
            ),
        )
    ).approval.id
    member_a = await _restricted(client, ws, a)
    member_b = await _restricted(client, ws, b)
    return World(
        ws, a, b, s_a, s_b, inv_b, d_b, rec,
        ap_a, ap_b, ap_inv_b, ap_doc_b, ap_rule, member_a, member_b,
    )  # fmt: skip


# ---------------------------------------------------------------- AC1 entity at propose


async def test_an_approval_takes_its_subjects_entity(world: World) -> None:
    w, ws = world, world.ws
    a, b = uuid.UUID(w.a), uuid.UUID(w.b)
    assert await _entity_of(ws, w.ap_a) == a
    assert await _entity_of(ws, w.ap_b) == b
    assert await _entity_of(ws, w.ap_inv_b) == b
    assert await _entity_of(ws, w.ap_doc_b) == b
    assert await _entity_of(ws, w.ap_rule) is None

    # A desk case's approval takes the case's entity, before its subject's.
    # The logistics desk may already have opened the shipment's case (one per subject): reuse it.
    async with tenant_session(_system(ws), ws.sessions) as s:
        case = (
            await s.execute(
                select(DeskCase).where(
                    DeskCase.desk == "logistics",
                    DeskCase.subject_type == "shipment",
                    DeskCase.subject_id == w.s_a,
                )
            )
        ).scalar_one_or_none()
        if case is None:
            case = DeskCase(
                tenant_id=ws.tenant_id,
                desk="logistics",
                subject_type="shipment",
                subject_id=w.s_a,
            )
            s.add(case)
        case.entity_id = b
        await s.flush()
        case_id = case.id
    on_case = await propose(
        ws,
        proposal(
            w.recipient,
            automation=AutomationKey.LOGISTICS_DESK,
            action_type=ActionType.SEND_MESSAGE,
            subject_type="shipment",
            subject_id=w.s_a,
            desk_case_id=case_id,
        ),
    )
    assert await _entity_of(ws, on_case.approval.id) == b

    # The proposer's entity wins over the desk case and the subject.
    explicit = await propose(
        ws,
        proposal(
            w.recipient,
            automation=AutomationKey.LOGISTICS_DESK,
            action_type=ActionType.SEND_MESSAGE,
            subject_type="shipment",
            subject_id=w.s_b,
            desk_case_id=case_id,
            entity_id=a,
        ),
    )
    assert await _entity_of(ws, explicit.approval.id) == a

    # A document linked to nothing belongs to no entity.
    loose = await _document(ws, "BL-SYN-631-FREE")
    unlinked = await propose(
        ws,
        proposal(
            None,
            automation=AutomationKey.DOCUMENT_READING,
            action_type=ActionType.FINALIZE_DOCUMENT,
            channel=None,
            subject_type="document",
            subject_id=loose,
            payload={"document_id": str(loose)},
        ),
    )
    assert await _entity_of(ws, unlinked.approval.id) is None


# ---------------------------------------------------------------- AC2 lists and counts


async def test_a_limited_member_lists_and_counts_only_its_entities_approvals(
    client: httpx.AsyncClient, world: World
) -> None:
    w = world
    # Setting up the world (B's order and invoice) can raise approvals of its own: set them aside
    # so the counts are exact.
    async with tenant_session(_system(w.ws), w.ws.sessions) as s:
        await s.execute(
            update(Approval)
            .where(
                Approval.status == "pending", Approval.id.not_in([uuid.UUID(i) for i in w.every])
            )
            .values(status="cancelled")
        )
    ids, counts = await _pending(client, w.member_a)
    assert ids == {str(w.ap_a), str(w.ap_rule)}
    assert counts == {"all": 2, "deadline_risk": 0, "money": 0, "decisions": 1}
    nav = ok(await client.get(NAV, headers=w.member_a))
    assert nav["approvals"] == 2

    ids, counts = await _pending(client, w.member_b)
    assert ids == {str(w.ap_b), str(w.ap_inv_b), str(w.ap_doc_b), str(w.ap_rule)}
    assert counts["all"] == 4
    assert counts["decisions"] == 2
    assert ok(await client.get(NAV, headers=w.member_b))["approvals"] == 4

    ids, counts = await _pending(client, w.ws.headers())
    assert ids == w.every
    assert counts["all"] == 5
    assert ok(await client.get(NAV, headers=w.ws.headers()))["approvals"] == 5


# ---------------------------------------------------------------- AC3 one approval


async def test_another_entitys_approval_is_404_and_cannot_be_decided(
    client: httpx.AsyncClient, world: World
) -> None:
    w = world
    before = await _approval(w.ws, w.ap_b)
    r = await client.get(f"{APPROVALS}/{w.ap_b}", headers=w.member_a)
    assert r.status_code == 404, r.text
    r = await client.post(f"{APPROVALS}/{w.ap_b}/approve", json={}, headers=w.member_a)
    assert r.status_code == 404, r.text
    r = await client.post(
        f"{APPROVALS}/{w.ap_b}/reject", json={"reason": "not mine"}, headers=w.member_a
    )
    assert r.status_code == 404, r.text
    after = await _approval(w.ws, w.ap_b)
    assert (after.status, after.version) == ("pending", before.version)
    assert after.decided_by is None

    # Their own entity's approval and a workspace-level one work as today.
    assert ok(await client.get(f"{APPROVALS}/{w.ap_a}", headers=w.member_a))["id"] == str(w.ap_a)
    decided = ok(await client.post(f"{APPROVALS}/{w.ap_rule}/approve", json={}, headers=w.member_a))
    assert decided["status"] == "approved"
    # The member of B still sees and reads B's approval.
    assert ok(await client.get(f"{APPROVALS}/{w.ap_b}", headers=w.member_b))["status"] == "pending"


# ---------------------------------------------------------------- AC4 Purser quotation


async def _toolbox(user: CurrentUser, ws: Workspace) -> PurserToolbox:
    return PurserToolbox.on_sessions(
        ToolContext(ctx=human_ctx(user), actor=user, conversation_id=uuid.uuid4(), question="q?"),
        ws.sessions,
        approval_settings=ApprovalSettings(),
        sources=ModuleSources(ws.sessions),
    )


async def _draft(box: PurserToolbox, customer: str, product_id: str) -> ToolOutcome:
    tool = TOOLS_BY_NAME["draft_quotation"]
    args = {
        "customer_id": customer,
        "currency": "USD",
        "lines": [{"product_id": product_id, "quantity": "10", "unit": "KGM"}],
        "reason": "asked",
    }
    out = await box.execute(tool, tool.input_model.model_validate(args))
    assert out.status is ToolStatus.OK, out.message
    return out


async def test_a_purser_quotation_lands_in_the_drafters_entity(
    client: httpx.AsyncClient, world: World
) -> None:
    w, ws = world, world.ws
    a, b = uuid.UUID(w.a), uuid.UUID(w.b)
    in_b = _in(ws, w.b)
    customer = await _party(client, ws, "Synthetic Quoted Buyer")
    item = await product(client, in_b)
    await sent_quotation(client, in_b, customer, [line(item, qty="100", price="9.9900")])

    member_b = await actor(ws, w.member_b)
    assert member_b.entity_id == b
    by_b = await _draft(await _toolbox(member_b, ws), customer, item)
    [quote_b] = by_b.approval_ids
    assert await _entity_of(ws, quote_b) == b

    owner = await actor(ws)
    for chosen, expected in ((a, a), (b, b), (None, a)):
        user = owner.model_copy(update={"entity_id": chosen})
        out = await _draft(await _toolbox(user, ws), customer, item)
        assert await _entity_of(ws, out.approval_ids[0]) == expected, chosen

    # A member of another entity can't see or approve it.
    r = await client.get(f"{APPROVALS}/{quote_b}", headers=w.member_a)
    assert r.status_code == 404, r.text
    r = await client.post(f"{APPROVALS}/{quote_b}/approve", json={}, headers=w.member_a)
    assert r.status_code == 404, r.text
    assert (await _approval(ws, quote_b)).status == "pending"
    ok(await client.get(f"{APPROVALS}/{quote_b}", headers=w.member_b))


# ---------------------------------------------------------------- AC5 system reads


async def test_dedupe_and_caps_see_every_entity(world: World) -> None:
    w, ws = world, world.ws
    key = f"631:{uuid.uuid4().hex}"
    first = await propose(
        ws, proposal(w.recipient, subject_type="shipment", subject_id=w.s_b, dedupe_key=key)
    )
    assert await _entity_of(ws, first.approval.id) == uuid.UUID(w.b)

    # Dedupe: an automation in a transaction limited to A finds B's approval (no unique-key
    # error, no second row).
    ctx = _limited(ws, w.a)
    async with tenant_session(ctx, ws.sessions) as s:
        again = await ApprovalService(ctx, ApprovalRepositories.on(s), settings=settings()).propose(
            proposal(w.recipient, subject_type="shipment", subject_id=w.s_a, dedupe_key=key)
        )
    assert again.approval.id == first.approval.id

    # Closing a record's pending approvals reaches every entity's: one about A's shipment that
    # its proposer put in B is closed from a transaction limited to A.
    in_b = await propose(
        ws,
        proposal(
            w.recipient,
            action_type=ActionType.SEND_MESSAGE,
            subject_type="shipment",
            subject_id=w.s_a,
            entity_id=uuid.UUID(w.b),
        ),
    )
    async with tenant_session(ctx, ws.sessions) as s:
        closed = await ApprovalService(
            ctx, ApprovalRepositories.on(s), settings=settings()
        ).close_pending(
            "shipment", w.s_a, ActionType.SEND_MESSAGE, actor=None, done=False, reason="archived"
        )
    assert set(closed) == {w.ap_a, in_b.approval.id}
    assert (await _approval(ws, in_b.approval.id)).status == "cancelled"
    assert (await _approval(ws, w.ap_a)).status == "cancelled"

    # Daily caps count every entity's automatic actions: B's approval made automatic is seen
    # from a transaction limited to A.
    async with tenant_session(_system(ws), ws.sessions) as s:
        policy = await ApprovalRepositories.on(s).policies.get_or_create_locked(
            tenant_id=ws.tenant_id,
            automation=AutomationKey.FOLLOW_UPS.value,
            action_type=ActionType.SEND_MESSAGE.value,
            recipient_class=RecipientClass.REGULAR_FORWARDER.value,
            actor_id=None,
        )
        policy_id = policy.id
        await s.execute(
            update(Approval)
            .where(Approval.id == w.ap_b)
            .values(
                autonomy_policy_id=policy_id,
                recipient_class=RecipientClass.REGULAR_FORWARDER.value,
                first_contact=False,
                status="approved",
            )
        )
    since = datetime(2000, 1, 1, tzinfo=UTC)
    async with tenant_session(ctx, ws.sessions) as s:
        counts = await AutonomyCountRepository(s).automatic_today(since, policy_id)
        days = await AutonomyCountRepository(s).automatic_by_local_day(
            "UTC", since, datetime(2100, 1, 1, tzinfo=UTC)
        )
    assert counts == (1, 1)
    assert sum(days) == 1


# ---------------------------------------------------------------- review fixes


async def test_a_proposers_entity_must_be_one_of_this_workspaces(
    client: httpx.AsyncClient, world: World, other_ws: Workspace
) -> None:
    w, ws = world, world.ws
    listed = ok(await client.get(ENTITIES, headers=other_ws.headers()))["items"]
    foreign = uuid.UUID(next(e for e in listed if e["is_default"])["id"])
    for entity in (foreign, uuid.uuid4()):
        with pytest.raises(BadRequestError) as caught:
            await propose(
                ws,
                proposal(
                    w.recipient,
                    subject_type="shipment",
                    subject_id=w.s_a,
                    dedupe_key=f"631:{entity}",
                    entity_id=entity,
                ),
            )
        assert (caught.value.details or {}).get("code") == "entity_not_found"
    async with tenant_session(_system(ws), ws.sessions) as s:
        found = await ApprovalRepositories.on(s).approvals.by_dedupe_key(f"631:{foreign}")
    assert found is None


async def test_another_entitys_automatic_action_cannot_be_reported_or_undone(
    client: httpx.AsyncClient, world: World
) -> None:
    w, ws = world, world.ws
    # B's approval ran on its own: an automatic action with its outbox item still undoable.
    async with tenant_session(_system(ws), ws.sessions) as s:
        repos = ApprovalRepositories.on(s)
        policy = await repos.policies.get_or_create_locked(
            tenant_id=ws.tenant_id,
            automation=AutomationKey.FOLLOW_UPS.value,
            action_type=ActionType.SEND_MESSAGE.value,
            recipient_class=RecipientClass.REGULAR_FORWARDER.value,
            actor_id=None,
        )
        item = await repos.outbox.enqueue(
            tenant_id=ws.tenant_id,
            kind="message.send",
            payload={"approval_id": str(w.ap_b)},
            idempotency_key=f"631:auto:{w.ap_b}",
            now=datetime(2026, 12, 1, tzinfo=UTC),
            not_before=datetime(2100, 1, 1, tzinfo=UTC),
            approval_id=w.ap_b,
        )
        item_id = item.id
        await s.execute(
            update(Approval)
            .where(Approval.id == w.ap_b)
            .values(
                autonomy_policy_id=policy.id,
                recipient_class=RecipientClass.REGULAR_FORWARDER.value,
                first_contact=False,
                status="approved",
                outbox_item_id=item_id,
            )
        )
    outbox = f"{API}/outbox/{item_id}"
    r = await client.post(
        f"{outbox}/report-wrong", json={"reason_code": "wrong_recipient"}, headers=w.member_a
    )
    assert r.status_code == 404, r.text
    r = await client.post(f"{outbox}/undo", headers=w.member_a)
    assert r.status_code == 404, r.text
    after = await _approval(ws, w.ap_b)
    assert (after.status, after.reject_reason_code) == ("approved", None)
    async with tenant_session(_system(ws), ws.sessions) as s:
        still = await ApprovalRepositories.on(s).outbox.get(item_id)
        assert still is not None
        assert still.status == "pending"

    # The member of B reports it as before.
    r = await client.post(
        f"{outbox}/report-wrong", json={"reason_code": "wrong_recipient"}, headers=w.member_b
    )
    assert r.status_code == 200, r.text
    assert (await _approval(ws, w.ap_b)).reject_reason_code == "wrong_recipient"
