"""Courier dispatches, hermetic (ADR 0357, DOC-11): the tracking links, the contents and courier
rules, the status transitions with their date stamps, the answer order (status before version) and
the request schemas. Repositories are in-memory stand-ins; the HTTP side is in
tests/integration/documents/test_courier_dispatches_api.py."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from app.core import clock
from app.core.constants import ActorType
from app.core.courier_constants import (
    TRACKING_URL_TEMPLATES,
    TRANSITIONS,
    Courier,
    DispatchStatus,
    tracking_url,
)
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PreconditionFailedError,
    UnprocessableError,
)
from app.core.tenancy import TenantContext
from app.models.courier_dispatch import CourierDispatch
from app.schemas.courier_dispatch import (
    CourierDispatchCreate,
    CourierDispatchUpdate,
    DispatchContent,
)
from app.services.courier_dispatch_service import (
    CourierDispatchRepositories,
    CourierDispatchService,
)

NOW = datetime(2026, 12, 10, 10, 0, tzinfo=UTC)
SHIPMENT = uuid.uuid4()
OTHER_SHIPMENT = uuid.uuid4()


def ctx() -> TenantContext:
    return TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())


@dataclass
class Store:
    rows: dict[uuid.UUID, CourierDispatch] = field(default_factory=dict)
    documents: dict[uuid.UUID, Any] = field(default_factory=dict)
    sets: dict[uuid.UUID, Any] = field(default_factory=dict)
    parties: dict[uuid.UUID, str] = field(default_factory=dict)


class FakeDispatches:
    def __init__(self, store: Store) -> None:
        self.s = store

    async def get_one(self, dispatch_id: uuid.UUID, *, lock: bool = False) -> Any:
        return self.s.rows.get(dispatch_id)

    async def add(self, obj: CourierDispatch) -> CourierDispatch:
        self.s.rows[obj.id] = obj
        return obj

    async def flush(self) -> None:
        return None

    async def refresh(self, obj: CourierDispatch) -> None:
        obj.created_at = obj.created_at or NOW
        obj.updated_at = NOW

    async def search(self, **_: Any) -> tuple[list[CourierDispatch], str | None]:
        return [r for r in self.s.rows.values() if r.archived_at is None], None

    async def live_shipment(self, shipment_id: uuid.UUID) -> Any:
        return (
            SimpleNamespace(id=shipment_id) if shipment_id in (SHIPMENT, OTHER_SHIPMENT) else None
        )

    async def shipment_refs(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        return {i: "SHP-SYN-1" for i in ids}

    async def documents(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Any]:
        return {i: self.s.documents[i] for i in ids if i in self.s.documents}

    async def document_set(self, set_id: uuid.UUID) -> Any:
        return self.s.sets.get(set_id)

    async def live_party(self, party_id: uuid.UUID) -> Any:
        name = self.s.parties.get(party_id)
        return SimpleNamespace(display_name=name, legal_name=name) if name else None


class Recorder:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def record(self, _ctx: TenantContext, **kw: Any) -> None:
        self.calls.append(kw)

    async def append(self, _ctx: TenantContext, **kw: Any) -> None:
        self.calls.append(kw)


@dataclass
class Rig:
    service: CourierDispatchService
    store: Store
    audit: Recorder
    events: Recorder


@pytest.fixture
def rig() -> Rig:
    store, audit, events = Store(), Recorder(), Recorder()
    repos = CourierDispatchRepositories(
        dispatches=FakeDispatches(store),  # type: ignore[arg-type]
        audit=audit,  # type: ignore[arg-type]
        events=events,  # type: ignore[arg-type]
    )
    return Rig(CourierDispatchService(ctx(), repos), store, audit, events)


def add_document(store: Store, shipment_id: uuid.UUID, *, archived: bool = False) -> uuid.UUID:
    doc_id = uuid.uuid4()
    store.documents[doc_id] = SimpleNamespace(
        id=doc_id, shipment_id=shipment_id, archived_at=NOW if archived else None
    )
    return doc_id


def body(**kw: Any) -> CourierDispatchCreate:
    data: dict[str, Any] = {
        "shipment_id": SHIPMENT,
        "courier": "dhl",
        "awb": "1234567890",
        "recipient_name": "Synthetic Bank, Trade Services",
        "recipient_country": "de",
        "contents": [
            {"document_id": None, "label": "Covering letter", "originals": 1, "copies": 0}
        ],
        **kw,
    }
    return CourierDispatchCreate.model_validate(data)


def patch(**kw: Any) -> CourierDispatchUpdate:
    return CourierDispatchUpdate.model_validate(kw)


# ---------------------------------------------------------------- AC1


async def test_ac1_create_with_tracking_url(rig: Rig) -> None:
    bl = add_document(rig.store, SHIPMENT)
    read = await rig.service.create(
        body(
            contents=[
                {"document_id": bl, "label": "Bill of lading", "originals": 3, "copies": 0},
                {"document_id": None, "label": "Covering letter", "originals": 1, "copies": 0},
            ]
        )
    )
    assert read.status is DispatchStatus.PREPARED
    assert read.version == 1
    assert read.recipient_country == "DE"
    assert [(c.document_id, c.label, c.originals) for c in read.contents] == [
        (bl, "Bill of lading", 3),
        (None, "Covering letter", 1),
    ]
    assert read.tracking_url == tracking_url("dhl", "1234567890")
    assert read.tracking_url is not None
    assert read.tracking_url.endswith("tracking-id=1234567890")
    assert [c["action"] for c in rig.audit.calls] == ["create"]
    assert [c["type"] for c in rig.events.calls] == ["courier_dispatch.created"]


def test_every_courier_has_a_template_or_none_for_other() -> None:
    assert set(TRACKING_URL_TEMPLATES) == set(Courier)
    for courier in Courier:
        link = tracking_url(courier.value, "AB-12 34/5")
        if courier is Courier.OTHER:
            assert link is None
        else:
            assert link is not None
            assert link.startswith("https://")
            # The AWB is quoted: it can't add parameters or break out of the link.
            assert "AB-12%2034%2F5" in link
            assert " " not in link


# ---------------------------------------------------------------- AC2


async def test_ac2_validation(rig: Rig) -> None:
    mine = add_document(rig.store, SHIPMENT)
    foreign = add_document(rig.store, OTHER_SHIPMENT)
    archived = add_document(rig.store, SHIPMENT, archived=True)
    row = lambda d: {"document_id": d, "label": "Doc", "originals": 1, "copies": 0}  # noqa: E731
    unknown = uuid.uuid4()
    with pytest.raises(UnprocessableError) as exc:
        await rig.service.create(body(contents=[row(mine), row(foreign), row(unknown)]))
    assert exc.value.details["code"] == "dispatch_document_foreign"
    assert exc.value.details["document_ids"] == [str(foreign), str(unknown)]
    with pytest.raises(UnprocessableError) as exc:
        await rig.service.create(body(contents=[row(archived)]))
    assert exc.value.details["code"] == "dispatch_document_foreign"

    other_set = uuid.uuid4()
    rig.store.sets[other_set] = SimpleNamespace(
        id=other_set, shipment_id=OTHER_SHIPMENT, archived_at=None
    )
    for set_id in (other_set, uuid.uuid4()):
        with pytest.raises(UnprocessableError) as exc:
            await rig.service.create(body(document_set_id=set_id))
        assert exc.value.details["code"] == "dispatch_set_foreign"
    own_set = uuid.uuid4()
    rig.store.sets[own_set] = SimpleNamespace(id=own_set, shipment_id=SHIPMENT, archived_at=None)
    assert (await rig.service.create(body(document_set_id=own_set))).document_set_id == own_set

    with pytest.raises(UnprocessableError) as exc:
        await rig.service.create(body(courier="other"))
    assert exc.value.details["code"] == "courier_name_required"
    named = await rig.service.create(body(courier="other", courier_name="Synthetic Express"))
    assert (named.courier_name, named.tracking_url) == ("Synthetic Express", None)
    # A named courier keeps no name of its own.
    assert (await rig.service.create(body(courier_name="ignored"))).courier_name is None

    with pytest.raises(UnprocessableError) as exc:
        await rig.service.create(body(shipment_id=uuid.uuid4()))
    assert exc.value.details["code"] == "shipment_not_found"
    with pytest.raises(UnprocessableError) as exc:
        await rig.service.create(body(recipient_name=None))
    assert exc.value.details["code"] == "recipient_name_required"
    with pytest.raises(UnprocessableError) as exc:
        await rig.service.create(body(recipient_party_id=uuid.uuid4()))
    assert exc.value.details["code"] == "recipient_not_found"
    party = uuid.uuid4()
    rig.store.parties[party] = "Synthetic Bank AG"
    from_party = await rig.service.create(body(recipient_party_id=party, recipient_name=None))
    assert from_party.recipient_name == "Synthetic Bank AG"


def test_schemas_refuse_bad_input() -> None:
    bad: list[dict[str, Any]] = [
        {"contents": []},
        {"contents": [{"label": "  ", "originals": 1}]},
        {"contents": [{"label": "X", "originals": -1}]},
        {"contents": [{"label": "X", "originals": 100}]},
        {"contents": [{"label": "X", "originals": 0, "copies": 0}]},
        {"awb": "ab"},
        {"awb": "12 34;rm"},
        {"recipient_country": "DEU"},
        {"courier": "pigeon"},
    ]
    for kw in bad:
        with pytest.raises(ValidationError):
            body(**kw)
    with pytest.raises(ValidationError):
        body(unknown_field=1)
    with pytest.raises(ValidationError):
        patch(sent_at="2026-12-10T10:00:00")  # no offset
    assert DispatchContent(label="X").originals == 1


# ---------------------------------------------------------------- AC3


async def test_ac3_transitions(rig: Rig) -> None:
    with clock.frozen_at(NOW):
        made = await rig.service.create(body())
        assert (made.sent_at, made.delivered_at) == (None, None)
        sent = await rig.service.update(
            made.id, patch(status="sent"), expected_version=made.version
        )
        assert (sent.status, sent.sent_at, sent.delivered_at) == (
            DispatchStatus.SENT,
            NOW,
            None,
        )
    later = NOW + timedelta(days=3)
    done = await rig.service.update(
        made.id, patch(status="delivered", delivered_at=later), expected_version=sent.version
    )
    assert (done.status, done.sent_at, done.delivered_at) == (DispatchStatus.DELIVERED, NOW, later)
    assert [c["type"] for c in rig.events.calls] == [
        "courier_dispatch.created",
        "courier_dispatch.sent",
        "courier_dispatch.delivered",
    ]
    assert [c["action"] for c in rig.audit.calls] == ["create", "update", "update"]
    # Backwards: 409, even with an old version (the status answers first).
    for target in ("prepared", "sent", "returned"):
        with pytest.raises(ConflictError) as exc:
            await rig.service.update(made.id, patch(status=target), expected_version=1)
        assert exc.value.details["code"] == "dispatch_transition_invalid"

    # Skipping `sent` is refused; `sent_at` is given at the move or edited afterwards.
    skip = await rig.service.create(body())
    for target in ("delivered", "returned"):
        with pytest.raises(ConflictError):
            await rig.service.update(skip.id, patch(status=target), expected_version=1)
    given = NOW - timedelta(days=1)
    moved = await rig.service.update(
        skip.id, patch(status="sent", sent_at=given), expected_version=1
    )
    assert moved.sent_at == given
    edited = await rig.service.update(
        skip.id, patch(sent_at=NOW - timedelta(days=2)), expected_version=2
    )
    assert edited.sent_at == NOW - timedelta(days=2)
    returned = await rig.service.update(skip.id, patch(status="returned"), expected_version=3)
    assert returned.status is DispatchStatus.RETURNED
    assert returned.delivered_at is not None
    assert TRANSITIONS[DispatchStatus.DELIVERED] == frozenset()


async def test_dates_must_fit_the_status(rig: Rig) -> None:
    made = await rig.service.create(body())
    for kw in ({"sent_at": NOW}, {"delivered_at": NOW}):
        with pytest.raises(UnprocessableError) as exc:
            await rig.service.update(made.id, patch(**kw), expected_version=1)
        assert exc.value.details["code"] == "dispatch_dates_invalid"
    with pytest.raises(UnprocessableError) as exc:
        await rig.service.update(
            made.id, patch(status="sent", delivered_at=NOW), expected_version=1
        )
    assert exc.value.details["code"] == "dispatch_dates_invalid"
    # A refused update leaves the row as it was.
    assert (made_row := rig.store.rows[made.id]).status == "prepared"
    assert (made_row.sent_at, made_row.delivered_at) == (None, None)
    sent = await rig.service.update(made.id, patch(status="sent", sent_at=NOW), expected_version=1)
    with pytest.raises(UnprocessableError) as exc:
        await rig.service.update(
            made.id,
            patch(status="delivered", delivered_at=NOW - timedelta(hours=1)),
            expected_version=sent.version,
        )
    assert exc.value.details["code"] == "dispatch_dates_invalid"
    row = rig.store.rows[made.id]
    assert (row.status, row.sent_at, row.delivered_at) == ("sent", NOW, None)


async def test_update_fields_version_and_archive(rig: Rig) -> None:
    made = await rig.service.create(body())
    with pytest.raises(PreconditionFailedError):
        await rig.service.update(made.id, patch(note="x"), expected_version=9)
    same = await rig.service.update(made.id, patch(awb="1234567890"), expected_version=1)
    assert same.version == 1  # nothing changed: no new version, no audit entry
    assert len(rig.audit.calls) == 1
    changed = await rig.service.update(
        made.id,
        patch(courier="ups", awb="1Z999AA10123456784", note="Courier Monday"),
        expected_version=1,
    )
    assert (changed.version, changed.courier, changed.note) == (2, Courier.UPS, "Courier Monday")
    assert changed.tracking_url is not None
    assert "1Z999AA10123456784" in changed.tracking_url
    assert rig.audit.calls[-1]["changes"]["courier"] == {"from": "dhl", "to": "ups"}
    assert rig.events.calls[-1]["type"] == "courier_dispatch.updated"
    # Switching to `other` needs a name, from the row or the request.
    with pytest.raises(UnprocessableError):
        await rig.service.update(made.id, patch(courier="other"), expected_version=2)
    with pytest.raises(PreconditionFailedError):
        await rig.service.archive(made.id, expected_version=1)
    await rig.service.archive(made.id, expected_version=2)
    assert rig.events.calls[-1]["type"] == "courier_dispatch.archived"
    with pytest.raises(ConflictError) as exc:
        await rig.service.update(made.id, patch(note="y"), expected_version=2)
    assert exc.value.details["code"] == "dispatch_archived"
    with pytest.raises(NotFoundError):
        await rig.service.get(uuid.uuid4())
    page = await rig.service.list(shipment_id=None, cursor=None, limit=None)
    assert page.items == []
