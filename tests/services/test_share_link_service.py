"""Share links (ADR 0391) at the service layer, with in-memory repositories: the expiry window,
document sets, shareable shipments, who may share commercial values or downloads, the token
shown once, derived status and idempotent revocation. No database."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest

from app.core import clock
from app.core.access_policy import AccessPolicy, FieldClass, HiddenField
from app.core.constants import ActorType, AuditAction, Role
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.ids import new_id
from app.core.permissions import ROLE_PERMISSIONS, Permission
from app.core.share_tokens import (
    ShareLinkStatus,
    ShareSubjectType,
    hash_token,
    parse,
    status_of,
)
from app.core.tenancy import TenantContext
from app.models.share_link import ShareLink
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.share_link import ShareLinkRepository
from app.schemas.share_links import ShareLinkCreate
from app.services.invoice_tax.send_gate import EInvoiceSendGate
from app.services.share_link_service import ShareLinkService, may_share_commercial, share_url

TENANT = uuid.uuid4()
NOW = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)
WEB = "https://app.example.test/"


@dataclass
class FakeShipment:
    id: uuid.UUID
    ref: str
    status: str = "open"
    archived_at: datetime | None = None


class FakeLinks:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, ShareLink] = {}
        self.shipments: dict[uuid.UUID, FakeShipment] = {}
        self.documents: dict[uuid.UUID, uuid.UUID] = {}  # document id -> shipment id
        self.names: dict[uuid.UUID, str] = {}
        self.locked: list[uuid.UUID] = []

    async def add(self, link: ShareLink) -> ShareLink:
        link.id = link.id or new_id()
        link.created_at = link.updated_at = clock.now()
        self.rows[link.id] = link
        return link

    async def refresh(self, link: ShareLink) -> None: ...

    async def flush(self) -> None: ...

    async def get_visible(self, link_id: uuid.UUID, *, lock: bool = False) -> ShareLink | None:
        if lock:
            self.locked.append(link_id)
        return self.rows.get(link_id)

    async def search(self, **kw: Any) -> tuple[list[ShareLink], None]:
        rows = list(self.rows.values())
        if kw.get("shipment_id") is not None:
            rows = [r for r in rows if r.shipment_id == kw["shipment_id"]]
        return rows, None

    async def shipment(self, shipment_id: uuid.UUID) -> FakeShipment | None:
        return self.shipments.get(shipment_id)

    async def documents_on_shipment(
        self, shipment_id: uuid.UUID, ids: list[uuid.UUID]
    ) -> set[uuid.UUID]:
        return {d for d in ids if self.documents.get(d) == shipment_id}

    async def shipment_refs(self, ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
        return {i: self.shipments[i].ref for i in ids if i in self.shipments}

    async def user_names(self, ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
        return {i: self.names[i] for i in ids if i in self.names}


@dataclass
class Recorder:
    calls: list[dict[str, Any]] = field(default_factory=list)

    async def record(self, ctx: TenantContext, **kw: Any) -> None:
        self.calls.append(kw)

    async def append(self, ctx: TenantContext, **kw: Any) -> None:
        self.calls.append(kw)


@dataclass
class Rig:
    service: ShareLinkService
    links: FakeLinks
    audit: Recorder
    events: Recorder
    user: uuid.UUID
    shipment: FakeShipment


class _OpenGate:
    """The e-invoice send gate (#496) lets everything through here; its own tests cover it."""

    async def require_documents(self, document_ids: Any) -> None:
        return None

    async def require_shipment(self, shipment_id: Any) -> None:
        return None


def rig(
    role: Role = Role.OPERATIONS,
    *,
    permissions: frozenset[Permission] | None = None,
    hidden: tuple[HiddenField, ...] = (),
) -> Rig:
    user = uuid.uuid4()
    links = FakeLinks()
    links.names[user] = "Asha Ops"
    shipment = FakeShipment(uuid.uuid4(), "EXP-0418")
    links.shipments[shipment.id] = shipment
    audit, events = Recorder(), Recorder()
    perms = permissions if permissions is not None else ROLE_PERMISSIONS[role]
    service = ShareLinkService(
        TenantContext(tenant_id=TENANT, actor_type=ActorType.HUMAN, actor_id=user),
        cast(ShareLinkRepository, links),
        cast(AuditRepository, audit),
        cast(EventRepository, events),
        permissions=perms,
        policy=AccessPolicy.build(perms, hidden),
        web_app_url=WEB,
        send_gate=cast(EInvoiceSendGate, _OpenGate()),
    )
    return Rig(service, links, audit, events, user, shipment)


def body(r: Rig, **kw: Any) -> ShareLinkCreate:
    data: dict[str, Any] = {
        "subject_type": "shipment",
        "shipment_id": str(r.shipment.id),
        "recipient_name": "Rahul (Seaways CHA)",
        "recipient_email": "rahul@seaways.example",
        "expires_at": (NOW + timedelta(days=13)).isoformat(),
        **kw,
    }
    return ShareLinkCreate.model_validate(data)


@pytest.fixture(autouse=True)
def frozen() -> Any:
    with clock.frozen_at(NOW):
        yield


async def problem_code(exc: pytest.ExceptionInfo[Any]) -> str:
    return str((exc.value.details or {})["code"])


# ---------------------------------------------------------------- create


async def test_create_returns_the_token_once_and_stores_only_its_hash() -> None:
    r = rig()
    created = await r.service.create(body(r))
    parsed = parse(created.token)
    assert parsed is not None
    assert created.url == f"https://app.example.test/s/{created.token}"
    assert created.token_hint == created.token[-4:]
    assert created.status is ShareLinkStatus.ACTIVE
    assert created.shipment_ref == "EXP-0418"
    assert created.created_by_name == "Asha Ops"
    assert created.view_count == 0
    [row] = r.links.rows.values()
    assert row.key_id == parsed.key_id
    assert row.secret_hash == hash_token(created.token)
    assert created.token not in str(vars(row))


async def test_create_audits_and_emits_without_the_token() -> None:
    r = rig()
    created = await r.service.create(body(r))
    [audit] = r.audit.calls
    [event] = r.events.calls
    assert audit["action"] == AuditAction.CREATE
    assert audit["subject_type"] == "share_link"
    assert event["type"] == "share_link.created"
    assert event["payload"]["token_hint"] == created.token_hint
    flat = f"{audit}{event}"
    assert created.token not in flat
    assert hash_token(created.token) not in flat


@pytest.mark.parametrize(
    "delta", [timedelta(0), timedelta(seconds=-1), timedelta(days=90, seconds=1)]
)
async def test_expiry_out_of_range(delta: timedelta) -> None:
    r = rig()
    with pytest.raises(UnprocessableError) as exc:
        await r.service.create(body(r, expires_at=(NOW + delta).isoformat()))
    assert await problem_code(exc) == "expiry_out_of_range"


async def test_expiry_of_exactly_ninety_days_is_allowed() -> None:
    r = rig()
    created = await r.service.create(body(r, expires_at=(NOW + timedelta(days=90)).isoformat()))
    assert created.status is ShareLinkStatus.ACTIVE


async def test_document_set_needs_documents() -> None:
    r = rig()
    with pytest.raises(UnprocessableError) as exc:
        await r.service.create(body(r, subject_type="document_set"))
    assert await problem_code(exc) == "document_set_empty"


async def test_document_set_documents_must_be_on_the_shipment() -> None:
    r = rig()
    mine, other = uuid.uuid4(), uuid.uuid4()
    r.links.documents[mine] = r.shipment.id
    r.links.documents[other] = uuid.uuid4()
    with pytest.raises(UnprocessableError) as exc:
        await r.service.create(
            body(r, subject_type="document_set", document_ids=[str(mine), str(other)])
        )
    assert await problem_code(exc) == "documents_not_on_shipment"
    assert (exc.value.details or {})["document_ids"] == [str(other)]


async def test_document_set_keeps_its_documents_once_each() -> None:
    r = rig()
    doc = uuid.uuid4()
    r.links.documents[doc] = r.shipment.id
    created = await r.service.create(
        body(r, subject_type="document_set", document_ids=[str(doc), str(doc)])
    )
    assert created.subject_type is ShareSubjectType.DOCUMENT_SET
    assert created.document_ids == [doc]


async def test_whole_shipment_link_names_no_documents() -> None:
    r = rig()
    with pytest.raises(UnprocessableError) as exc:
        await r.service.create(body(r, document_ids=[str(uuid.uuid4())]))
    assert await problem_code(exc) == "document_ids_not_allowed"


async def test_unknown_shipment_is_404() -> None:
    r = rig()
    with pytest.raises(NotFoundError):
        await r.service.create(body(r, shipment_id=str(uuid.uuid4())))


@pytest.mark.parametrize(
    ("status", "archived", "state"),
    [("cancelled", False, "cancelled"), ("open", True, "archived")],
)
async def test_archived_or_cancelled_shipment_is_not_shareable(
    status: str, archived: bool, state: str
) -> None:
    r = rig()
    r.shipment.status = status
    r.shipment.archived_at = NOW if archived else None
    with pytest.raises(ConflictError) as exc:
        await r.service.create(body(r))
    assert await problem_code(exc) == "shipment_not_shareable"
    assert (exc.value.details or {})["state"] == state
    assert not r.links.rows


async def test_closed_and_on_hold_shipments_are_shareable() -> None:
    for status in ("closed", "on_hold"):
        r = rig()
        r.shipment.status = status
        assert (await r.service.create(body(r))).status is ShareLinkStatus.ACTIVE


async def test_commercial_values_need_a_role_that_sees_them() -> None:
    perms = frozenset({Permission.TRADE_READ, Permission.TRADE_WRITE, Permission.APPROVALS_DECIDE})
    r = rig(permissions=perms, hidden=(HiddenField(FieldClass.COST),))
    with pytest.raises(PermissionDeniedError) as exc:
        await r.service.create(body(r, show_commercial=True))
    assert await problem_code(exc) == "share_commercial_not_allowed"
    # Without commercial values the same member shares (downloads included).
    assert (await r.service.create(body(r, allow_download=True))).allow_download


@pytest.mark.parametrize("flag", ["show_commercial", "allow_download"])
async def test_commercial_or_downloads_need_an_approver(flag: str) -> None:
    perms = frozenset({Permission.TRADE_READ, Permission.TRADE_WRITE})
    r = rig(permissions=perms)
    with pytest.raises(PermissionDeniedError) as exc:
        await r.service.create(body(r, **{flag: True}))
    assert await problem_code(exc) == "share_link_needs_approver"
    assert not r.links.rows
    # A plain link needs no approval.
    assert (await r.service.create(body(r))).status is ShareLinkStatus.ACTIVE


@pytest.mark.parametrize("role", [Role.OWNER, Role.OPERATIONS, Role.SALES, Role.PURCHASING])
async def test_approvers_share_commercial_values_and_downloads(role: Role) -> None:
    r = rig(role)
    created = await r.service.create(body(r, show_commercial=True, allow_download=True))
    assert created.status is ShareLinkStatus.ACTIVE
    assert created.show_commercial
    assert created.allow_download


def test_may_share_commercial_follows_field_visibility() -> None:
    assert may_share_commercial(AccessPolicy.for_role(Role.FINANCE))
    assert may_share_commercial(AccessPolicy.for_role(Role.OPERATIONS))
    assert not may_share_commercial(AccessPolicy.for_role(Role.VIEWER))


def test_share_url_joins_without_a_double_slash() -> None:
    assert share_url("http://localhost:3000", "shl_x") == "http://localhost:3000/s/shl_x"
    assert share_url("http://localhost:3000/", "shl_x") == "http://localhost:3000/s/shl_x"


async def test_replay_refuses_to_show_the_token_again() -> None:
    r = rig()
    link_id = uuid.uuid4()
    with pytest.raises(ConflictError) as exc:
        await r.service.replay(link_id)
    assert await problem_code(exc) == "share_token_shown_once"
    assert (exc.value.details or {})["share_link_id"] == str(link_id)


# ---------------------------------------------------------------- reads and status


async def test_reads_never_carry_the_token() -> None:
    r = rig()
    created = await r.service.create(body(r))
    read = await r.service.get(created.id)
    page = await r.service.list(shipment_id=r.shipment.id)
    for item in (read, *page.items):
        dumped = item.model_dump()
        assert "token" not in dumped
        assert "url" not in dumped
        assert "secret_hash" not in dumped
        assert created.token not in str(dumped)


async def test_status_reads_expired_once_time_passes() -> None:
    r = rig()
    created = await r.service.create(body(r, expires_at=(NOW + timedelta(days=1)).isoformat()))
    clock.advance(timedelta(days=1))
    assert (await r.service.get(created.id)).status is ShareLinkStatus.EXPIRED


async def test_get_unknown_link_is_404() -> None:
    with pytest.raises(NotFoundError) as exc:
        await rig().service.get(uuid.uuid4())
    assert await problem_code(exc) == "share_link_not_found"


async def test_creator_who_left_reads_as_a_former_member() -> None:
    r = rig()
    created = await r.service.create(body(r))
    r.links.names.clear()
    assert (await r.service.get(created.id)).created_by_name == "A former member"


@pytest.mark.parametrize(
    ("revoked", "approved", "expires", "expected"),
    [
        (True, True, NOW + timedelta(days=1), ShareLinkStatus.REVOKED),
        (True, False, NOW - timedelta(days=1), ShareLinkStatus.REVOKED),
        (False, False, NOW - timedelta(days=1), ShareLinkStatus.PENDING_APPROVAL),
        (False, True, NOW, ShareLinkStatus.EXPIRED),
        (False, True, NOW + timedelta(seconds=1), ShareLinkStatus.ACTIVE),
    ],
)
def test_status_of(revoked: bool, approved: bool, expires: datetime, expected: str) -> None:
    got = status_of(
        revoked_at=NOW if revoked else None, approved=approved, expires_at=expires, now=NOW
    )
    assert got == expected


# ---------------------------------------------------------------- revoke


async def test_revoke_is_immediate_and_audited_once() -> None:
    r = rig()
    created = await r.service.create(body(r))
    r.audit.calls.clear()
    r.events.calls.clear()
    await r.service.revoke(created.id)
    read = await r.service.get(created.id)
    assert read.status is ShareLinkStatus.REVOKED
    assert read.revoked_at == NOW
    assert read.revoked_by_name == "Asha Ops"
    assert r.links.locked == [created.id]
    [audit] = r.audit.calls
    [event] = r.events.calls
    assert audit["action"] == AuditAction.UPDATE
    assert event["type"] == "share_link.revoked"

    clock.advance(timedelta(hours=1))
    await r.service.revoke(created.id)
    assert len(r.audit.calls) == 1
    assert len(r.events.calls) == 1
    assert (await r.service.get(created.id)).revoked_at == NOW


async def test_revoke_unknown_link_is_404() -> None:
    with pytest.raises(NotFoundError):
        await rig().service.revoke(uuid.uuid4())
