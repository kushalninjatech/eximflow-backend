"""Outside people, hermetic (ADR 0410): the kind ↔ party-role rule, the requested grant set, the
status a member may set, the outbox keys, the request schemas, and the service's order of answers
with in-memory fakes (archived guard, status before version, nothing written on a refusal)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, cast

import pytest
from pydantic import ValidationError

from app.core.constants import (
    ActorType,
    ExternalAccessMode,
    ExternalGrantSubject,
    ExternalUserKind,
    ExternalUserStatus,
    OutboxStatus,
)
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    PreconditionFailedError,
    UnprocessableError,
)
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.models.external_user import ExternalAccessGrant, ExternalUser
from app.models.outbox import OutboxItem
from app.repositories.external_user import PartyInfo
from app.schemas.external_user import ExternalAccess, ExternalUserCreate, ExternalUserUpdate
from app.services.external_user_service import (
    ExternalUserRepositories,
    ExternalUserService,
    access_read,
    ensure_party_role,
    invite_key,
    requested_grants,
    revoke_key,
    status_after,
)

TENANT = uuid.uuid4()
NOW = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)


def party(*roles: str) -> PartyInfo:
    return PartyInfo(id=uuid.uuid4(), name="Harbourline CHA Synthetic", country="IN", roles=roles)


# ---------------------------------------------------------------- kind ↔ party role


@pytest.mark.parametrize(
    ("kind", "role"),
    [
        (ExternalUserKind.CHA, "customs_broker"),
        (ExternalUserKind.FORWARDER, "freight_forwarder"),
        (ExternalUserKind.BUYER, "customer"),
        (ExternalUserKind.SUPPLIER, "supplier"),
    ],
)
def test_each_kind_needs_its_party_role(kind: ExternalUserKind, role: str) -> None:
    ensure_party_role(kind, party(role, "other"))
    others = [
        r for r in ("customs_broker", "freight_forwarder", "customer", "supplier") if r != role
    ]
    with pytest.raises(UnprocessableError) as exc:
        ensure_party_role(kind, party(*others))
    assert exc.value.details == {
        "code": "party_role_mismatch",
        "kind": kind.value,
        "needs_role": role,
    }
    assert "agent" not in exc.value.message.lower()


# ---------------------------------------------------------------- grants


def test_all_for_party_stores_no_grants_even_when_ids_are_sent() -> None:
    s = uuid.uuid4()
    access = ExternalAccess(mode=ExternalAccessMode.ALL_FOR_PARTY, shipment_ids=[s])
    assert requested_grants(access) == []


def test_selected_keeps_each_id_once_in_order() -> None:
    s1, s2, po = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    access = ExternalAccess(
        mode=ExternalAccessMode.SELECTED, shipment_ids=[s2, s1, s2], purchase_order_ids=[po, po]
    )
    assert requested_grants(access) == [
        (ExternalGrantSubject.SHIPMENT, s2),
        (ExternalGrantSubject.SHIPMENT, s1),
        (ExternalGrantSubject.PURCHASE_ORDER, po),
    ]


def test_selected_with_nothing_is_an_empty_set() -> None:
    assert requested_grants(ExternalAccess(mode=ExternalAccessMode.SELECTED)) == []


def test_access_read_splits_grants_by_subject() -> None:
    s, po = uuid.uuid4(), uuid.uuid4()
    rows = [
        ExternalAccessGrant(subject_type="shipment", subject_id=s),
        ExternalAccessGrant(subject_type="purchase_order", subject_id=po),
    ]
    read = access_read("selected", rows)
    assert (read.mode, read.shipment_ids, read.purchase_order_ids) == (
        ExternalAccessMode.SELECTED,
        [s],
        [po],
    )


# ---------------------------------------------------------------- status a member may set


@pytest.mark.parametrize(
    ("current", "requested", "signed_in", "expected"),
    [
        (ExternalUserStatus.INVITED, "suspended", False, "suspended"),
        (ExternalUserStatus.ACTIVE, "suspended", True, "suspended"),
        (ExternalUserStatus.SUSPENDED, "suspended", True, "suspended"),
        (ExternalUserStatus.SUSPENDED, "active", True, "active"),
        (ExternalUserStatus.SUSPENDED, "active", False, "invited"),
        (ExternalUserStatus.INVITED, "active", False, "invited"),
        (ExternalUserStatus.ACTIVE, "active", True, "active"),
    ],
)
def test_status_after(
    current: ExternalUserStatus, requested: str, signed_in: bool, expected: str
) -> None:
    assert status_after(current, requested, signed_in=signed_in) == expected


def test_outbox_keys_are_per_person_and_count() -> None:
    pid = uuid.UUID("01936a6f-0000-7000-8000-000000000001")
    assert invite_key(pid, 1) == f"external-user:{pid}:invite:1"
    assert invite_key(pid, 2) != invite_key(pid, 1)
    assert revoke_key(pid, 1) == f"external-user:{pid}:revoke:1"


# ---------------------------------------------------------------- schemas


def create_body(**kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "email": " Ops@Harbourline-CHA.example ",
        "name": " Ravi Synthetic ",
        "kind": "cha",
        "party_id": str(uuid.uuid4()),
        "access": {"mode": "all_for_party"},
    }
    body.update(kw)
    return body


def test_create_normalises_email_and_name_and_defaults_language() -> None:
    data = ExternalUserCreate.model_validate(create_body())
    assert (data.email, data.name, data.language) == (
        "ops@harbourline-cha.example",
        "Ravi Synthetic",
        "en",
    )
    assert data.access.shipment_ids == []


@pytest.mark.parametrize(
    "change",
    [
        {"email": "not-an-address"},
        {"name": "   "},
        {"kind": "carrier"},
        {"language": "English"},
        {"access": {"mode": "some"}},
        {"access": {"mode": "selected", "shipment_ids": ["x"]}},
        {"role": "viewer"},  # unknown fields are refused: no role can be smuggled in
    ],
)
def test_create_refuses_bad_input(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ExternalUserCreate.model_validate(create_body(**change))


def test_update_status_is_active_or_suspended_only() -> None:
    assert ExternalUserUpdate.model_validate({"status": "suspended"}).status == "suspended"
    with pytest.raises(ValidationError):
        ExternalUserUpdate.model_validate({"status": "invited"})
    with pytest.raises(ValidationError):
        ExternalUserUpdate.model_validate({"party_id": str(uuid.uuid4())})


# ---------------------------------------------------------------- service with fakes


class FakeUsers:
    def __init__(self, rows: list[ExternalUser] | None = None) -> None:
        self.rows = {r.id: r for r in rows or []}
        self.added: list[ExternalUser] = []
        self.searched: list[Any] = []

    async def get_one(
        self, external_user_id: uuid.UUID, *, lock: bool = False
    ) -> ExternalUser | None:
        return self.rows.get(external_user_id)

    async def live_by_email(self, email: str) -> ExternalUser | None:
        return next(
            (r for r in self.rows.values() if r.email == email and r.archived_at is None), None
        )

    async def add(self, obj: ExternalUser) -> ExternalUser:
        self.added.append(obj)
        return obj

    async def search(self, filters: Any, *, cursor: str | None, limit: int | None) -> Any:
        self.searched.append(filters)
        return [], None

    async def flush(self) -> None:
        return None


class FakeLookups:
    def __init__(self, parties: list[PartyInfo], items: list[OutboxItem] | None = None) -> None:
        self.by_id = {p.id: p for p in parties}
        self.items = items or []

    async def live_party(self, party_id: uuid.UUID) -> PartyInfo | None:
        return self.by_id.get(party_id)

    async def party_shipments(self, kind: str, party_id: uuid.UUID, ids: Any) -> set[uuid.UUID]:
        return set()

    async def supplier_purchase_orders(self, party_id: uuid.UUID, ids: Any) -> set[uuid.UUID]:
        return set()

    async def invite_items(self, external_user_id: uuid.UUID) -> list[OutboxItem]:
        return self.items

    async def revoke_count(self, external_user_id: uuid.UUID) -> int:
        return 0


class Recorder:
    """Any repository the refusals must never reach."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __getattr__(self, name: str) -> Any:
        async def _call(*args: Any, **kwargs: Any) -> Any:
            self.calls.append(name)
            return None

        return _call


def service(
    users: FakeUsers,
    lookups: FakeLookups,
    *,
    permissions: frozenset[Permission] = frozenset({Permission.MEMBERS_MANAGE}),
    outbox: Recorder | None = None,
) -> tuple[ExternalUserService, Recorder]:
    writes = outbox or Recorder()
    repos = ExternalUserRepositories(
        users=cast(Any, users),
        grants=cast(Any, writes),
        lookups=cast(Any, lookups),
        outbox=cast(Any, writes),
        audit=cast(Any, writes),
        events=cast(Any, writes),
    )
    ctx = TenantContext(tenant_id=TENANT, actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())
    return ExternalUserService(ctx, repos, permissions=permissions), writes


def row(**kw: Any) -> ExternalUser:
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "tenant_id": TENANT,
        "party_id": uuid.uuid4(),
        "email": "ops@harbourline-cha.example",
        "name": "Ravi Synthetic",
        "kind": "cha",
        "language": "en",
        "status": "invited",
        "access_mode": "all_for_party",
        "invited_at": NOW,
        "version": 3,
        "archived_at": None,
    }
    values.update(kw)
    return ExternalUser(**values)


async def test_listing_archived_needs_records_archived() -> None:
    svc, _ = service(FakeUsers(), FakeLookups([]))
    with pytest.raises(PermissionDeniedError):
        await svc.list(include_archived=True)
    allowed, _ = service(
        FakeUsers(),
        FakeLookups([]),
        permissions=frozenset({Permission.MEMBERS_MANAGE, Permission.RECORDS_ARCHIVED}),
    )
    assert (await allowed.list(include_archived=True)).items == []


async def test_create_refusals_write_nothing() -> None:
    cha = party("customs_broker")
    supplier = party("supplier")
    existing = row(party_id=cha.id)
    users = FakeUsers([existing])
    svc, writes = service(users, FakeLookups([cha, supplier]))

    def body(**kw: Any) -> ExternalUserCreate:
        return ExternalUserCreate.model_validate(create_body(**{"party_id": str(cha.id), **kw}))

    with pytest.raises(NotFoundError) as missing:
        await svc.create(body(party_id=str(uuid.uuid4())))
    assert missing.value.details == {"code": "party_not_found"}
    with pytest.raises(ConflictError) as dup:
        await svc.create(body(email="OPS@harbourline-cha.example"))
    assert dup.value.details == {"code": "external_user_exists"}
    with pytest.raises(UnprocessableError) as role:
        await svc.create(body(email="b@x.example", kind="buyer"))
    assert (role.value.details or {})["code"] == "party_role_mismatch"
    with pytest.raises(UnprocessableError) as records:
        await svc.create(
            body(
                email="c@x.example",
                access={"mode": "selected", "shipment_ids": [str(uuid.uuid4())]},
            )
        )
    assert (records.value.details or {})["code"] == "access_record_not_found"
    with pytest.raises(UnprocessableError) as po:
        # Only a supplier can be given purchase orders: never even looked up for a broker.
        await svc.create(
            body(
                email="d@x.example",
                access={"mode": "selected", "purchase_order_ids": [str(uuid.uuid4())]},
            )
        )
    assert (po.value.details or {})["purchase_order_ids"]
    assert users.added == []
    assert writes.calls == []


async def test_resend_checks_status_before_version() -> None:
    suspended = row(status=ExternalUserStatus.SUSPENDED.value)
    svc, writes = service(FakeUsers([suspended]), FakeLookups([]))
    with pytest.raises(ConflictError) as exc:
        await svc.resend_invite(suspended.id, expected_version=1)  # stale and not invited
    assert (exc.value.details or {})["code"] == "external_user_not_invited"
    invited = row()
    svc, writes = service(FakeUsers([invited]), FakeLookups([]))
    with pytest.raises(PreconditionFailedError):
        await svc.resend_invite(invited.id, expected_version=1)
    assert writes.calls == []


async def test_archived_rows_refuse_every_write_before_the_version() -> None:
    gone = row(archived_at=NOW, status="suspended")
    svc, writes = service(FakeUsers([gone]), FakeLookups([]))
    for call in (
        svc.archive(gone.id, expected_version=1),
        svc.update(gone.id, ExternalUserUpdate(name="X"), expected_version=1),
        svc.resend_invite(gone.id, expected_version=1),
    ):
        with pytest.raises(ConflictError) as exc:
            await call
        assert (exc.value.details or {})["code"] == "subject_archived"
    assert writes.calls == []


async def test_unknown_person_is_404_with_its_code() -> None:
    svc, _ = service(FakeUsers(), FakeLookups([]))
    with pytest.raises(NotFoundError) as exc:
        await svc.archive(uuid.uuid4(), expected_version=1)
    assert exc.value.details == {"code": "external_user_not_found"}


async def test_archive_of_an_invitation_that_failed_withdraws_nothing() -> None:
    invited = row()
    failed = OutboxItem(id=uuid.uuid4(), status=OutboxStatus.FAILED.value, provider_message_id=None)
    svc, writes = service(FakeUsers([invited]), FakeLookups([], [failed]))
    await svc.archive(invited.id, expected_version=3)
    assert (invited.status, invited.version) == ("suspended", 4)
    assert invited.archived_at is not None
    # Audit and event only: no cancel, no revoke for a failed item.
    assert writes.calls == ["record", "append"]


# ---------------------------------------------------------------- withdrawing the invitation


class Outbox(Recorder):
    """Records every call; `cancel` succeeds or not as told (the dispatcher may have claimed it)."""

    def __init__(self, *, cancels: bool) -> None:
        super().__init__()
        self.cancels = cancels

    async def cancel(self, item_id: uuid.UUID) -> bool:
        self.calls.append("cancel")
        return self.cancels


class RacingLookups(FakeLookups):
    """The item as stored after a failed cancel: the dispatcher got there first."""

    def __init__(self, items: list[OutboxItem], now: tuple[str, str | None]) -> None:
        super().__init__([], items)
        self.now = now
        self.reread = 0

    async def outbox_state(self, item_id: uuid.UUID) -> tuple[str, str | None]:
        self.reread += 1
        return self.now


def invite_item(status: OutboxStatus, provider_id: str | None = None) -> OutboxItem:
    return OutboxItem(id=uuid.uuid4(), status=status.value, provider_message_id=provider_id)


async def test_archive_withdraws_the_invitation_of_someone_suspended_before_signing_in() -> None:
    # invite → PATCH status=suspended → DELETE: the invitation is still open at the provider.
    suspended = row(status=ExternalUserStatus.SUSPENDED.value, auth_subject=None)
    outbox = Outbox(cancels=True)
    svc, _ = service(
        FakeUsers([suspended]),
        FakeLookups([], [invite_item(OutboxStatus.PENDING)]),
        outbox=outbox,
    )
    await svc.archive(suspended.id, expected_version=3)
    assert outbox.calls == ["cancel", "record", "append"]

    sent = row(status=ExternalUserStatus.SUSPENDED.value, auth_subject=None)
    outbox = Outbox(cancels=False)
    svc, _ = service(
        FakeUsers([sent]),
        FakeLookups([], [invite_item(OutboxStatus.SENT, "inv_1")]),
        outbox=outbox,
    )
    await svc.archive(sent.id, expected_version=3)
    assert outbox.calls == ["enqueue", "record", "append"]
    assert sent.invitation_external_id == "inv_1"


async def test_archive_of_someone_who_signed_in_withdraws_nothing() -> None:
    for status in (ExternalUserStatus.ACTIVE, ExternalUserStatus.SUSPENDED):
        signed_in = row(status=status.value, auth_subject="user_2abc")
        outbox = Outbox(cancels=True)
        svc, _ = service(
            FakeUsers([signed_in]),
            FakeLookups([], [invite_item(OutboxStatus.SENT, "inv_1")]),
            outbox=outbox,
        )
        await svc.archive(signed_in.id, expected_version=3)
        assert outbox.calls == ["record", "append"]  # the accepted invitation stays as it is


async def test_an_invitation_being_sent_refuses_archive_and_resend() -> None:
    for call in ("archive", "resend"):
        person = row()
        outbox = Outbox(cancels=False)
        svc, _ = service(
            FakeUsers([person]),
            FakeLookups([], [invite_item(OutboxStatus.DISPATCHING)]),
            outbox=outbox,
        )
        write = (
            svc.archive(person.id, expected_version=3)
            if call == "archive"
            else svc.resend_invite(person.id, expected_version=3)
        )
        with pytest.raises(ConflictError) as exc:
            await write
        assert exc.value.details == {"code": "external_user_invite_sending"}
        # Nothing written: neither cancelled, revoked, re-invited, nor archived.
        assert outbox.calls == []
        assert (person.status, person.version, person.archived_at) == ("invited", 3, None)


async def test_a_cancel_that_loses_to_the_dispatcher_reads_the_item_again() -> None:
    # Claimed between our read and the cancel, now mid-send: refused, nothing written.
    person = row()
    lookups = RacingLookups([invite_item(OutboxStatus.PENDING)], ("dispatching", None))
    outbox = Outbox(cancels=False)
    svc, _ = service(FakeUsers([person]), lookups, outbox=outbox)
    with pytest.raises(ConflictError) as exc:
        await svc.archive(person.id, expected_version=3)
    assert exc.value.details == {"code": "external_user_invite_sending"}
    assert (outbox.calls, lookups.reread, person.archived_at) == (["cancel"], 1, None)

    # Already sent by the time we look again: revoked with the provider's id.
    person = row()
    lookups = RacingLookups([invite_item(OutboxStatus.PENDING)], ("sent", "inv_9"))
    outbox = Outbox(cancels=False)
    svc, _ = service(FakeUsers([person]), lookups, outbox=outbox)
    await svc.archive(person.id, expected_version=3)
    assert outbox.calls == ["cancel", "enqueue", "record", "append"]
    assert person.invitation_external_id == "inv_9"
    assert person.archived_at is not None
