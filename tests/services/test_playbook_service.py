"""Playbooks, hermetic (ADR 0390): the step-id merge rule, the assignee forms, range validation in
the request schemas, and the service's order of answers with in-memory fakes."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, cast

import pytest
from pydantic import ValidationError

from app.core.constants import ActorType
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    PreconditionFailedError,
    UnprocessableError,
)
from app.core.permissions import Permission
from app.core.record_constants import PlaybookAnchor, TaskPriority
from app.core.shipment_constants import TaskSource
from app.core.tenancy import TenantContext
from app.models.playbook import Playbook
from app.repositories.playbook import PlaybookRepository
from app.schemas.playbooks import (
    PlaybookCreate,
    PlaybookStepCreate,
    PlaybookStepWrite,
    PlaybookUpdate,
)
from app.services.playbook_service import PlaybookService, merge_steps, new_steps

TENANT = uuid.uuid4()
NOW = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


def raw(**kw: Any) -> dict[str, Any]:
    return {"title": "Submit VGM", "anchor": "vgm_cutoff", "offset_days": -1, **kw}


def stored(n: int) -> list[dict[str, Any]]:
    return [
        {
            "id": str(uuid.uuid4()),
            **PlaybookStepCreate(**raw(title=f"S{i}")).model_dump(mode="json"),
        }
        for i in range(n)
    ]


# ---------------------------------------------------------------- step-id merge rule


def test_merge_keeps_ids_of_sent_steps_and_drops_the_rest() -> None:
    old = stored(3)
    sent = [
        PlaybookStepWrite(**raw(title="C"), id=uuid.UUID(old[2]["id"])),
        PlaybookStepWrite(**raw(title="A"), id=uuid.UUID(old[0]["id"])),
    ]
    merged = merge_steps(old, sent)
    assert [s["id"] for s in merged] == [old[2]["id"], old[0]["id"]]
    assert [s["title"] for s in merged] == ["C", "A"]
    assert old[1]["id"] not in {s["id"] for s in merged}


def test_merge_gives_new_steps_new_ids() -> None:
    old = stored(1)
    merged = merge_steps(old, [PlaybookStepWrite(**raw()), PlaybookStepWrite(**raw())])
    ids = [s["id"] for s in merged]
    assert len(set(ids)) == 2
    assert old[0]["id"] not in ids
    assert all(uuid.UUID(i).version == 7 for i in ids)


def test_merge_never_trusts_a_client_chosen_id() -> None:
    stranger = uuid.uuid4()
    merged = merge_steps(stored(1), [PlaybookStepWrite(**raw(), id=stranger)])
    assert merged[0]["id"] != str(stranger)


def test_merge_refuses_the_same_id_twice() -> None:
    old = stored(1)
    twice = [PlaybookStepWrite(**raw(), id=uuid.UUID(old[0]["id"]))] * 2
    with pytest.raises(UnprocessableError) as caught:
        merge_steps(old, twice)
    assert caught.value.details == {"code": "step_id_repeated"}


def test_merge_replaces_every_field_of_a_kept_step() -> None:
    old = stored(1)
    sent = PlaybookStepWrite(
        **raw(
            title="New", anchor="etd", offset_days=5, at_hour=7, priority="urgent", checklist=["x"]
        ),
        id=uuid.UUID(old[0]["id"]),
    )
    [step] = merge_steps(old, [sent])
    assert step == {
        "id": old[0]["id"],
        "title": "New",
        "anchor": "etd",
        "offset_days": 5,
        "at_hour": 7,
        "priority": "urgent",
        "assignee": None,
        "checklist": ["x"],
    }


def test_new_steps_get_distinct_server_ids() -> None:
    steps = new_steps([PlaybookStepCreate(**raw()), PlaybookStepCreate(**raw())])
    assert len({s["id"] for s in steps}) == 2


# ---------------------------------------------------------------- assignee forms


@pytest.mark.parametrize("assignee", [None, "owner"])
def test_assignee_null_and_owner_are_kept(assignee: str | None) -> None:
    assert PlaybookStepCreate(**raw(assignee=assignee)).assignee == assignee


def test_assignee_member_id_is_normalised() -> None:
    member = uuid.uuid4()
    assert PlaybookStepCreate(**raw(assignee=str(member).upper())).assignee == str(member)


@pytest.mark.parametrize("assignee", ["Owner", "someone", "", "123", "me"])
def test_assignee_anything_else_is_refused(assignee: str) -> None:
    with pytest.raises(ValidationError):
        PlaybookStepCreate(**raw(assignee=assignee))


# ---------------------------------------------------------------- ranges and sizes


def test_defaults() -> None:
    step = PlaybookStepCreate(**raw())
    assert (step.at_hour, step.priority, step.assignee, step.checklist) == (
        10,
        TaskPriority.NORMAL,
        None,
        [],
    )
    assert step.anchor is PlaybookAnchor.VGM_CUTOFF


@pytest.mark.parametrize("offset", [-365, 0, 365])
@pytest.mark.parametrize("hour", [0, 10, 23])
def test_edges_are_valid(offset: int, hour: int) -> None:
    step = PlaybookStepCreate(**raw(offset_days=offset, at_hour=hour))
    assert (step.offset_days, step.at_hour) == (offset, hour)


@pytest.mark.parametrize(
    "bad",
    [
        {"offset_days": -366},
        {"offset_days": 366},
        {"at_hour": -1},
        {"at_hour": 24},
        {"anchor": "whenever"},
        {"priority": "critical"},
        {"title": "  "},
        {"title": "x" * 201},
        {"checklist": ["x"] * 31},
        {"checklist": ["x" * 201]},
        {"checklist": [" "]},
        {"id": str(uuid.uuid4())},
        {"colour": "red"},
    ],
)
def test_step_out_of_range_is_refused(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        PlaybookStepCreate(**raw(**bad))


def test_every_anchor_is_accepted() -> None:
    assert [a.value for a in PlaybookAnchor] == [
        "booking_confirmed",
        "si_cutoff",
        "vgm_cutoff",
        "cy_cutoff",
        "etd",
        "eta",
        "delivered",
    ]
    for anchor in PlaybookAnchor:
        assert PlaybookStepCreate(**raw(anchor=anchor.value)).anchor is anchor


def test_the_playbook_has_one_to_fifty_steps() -> None:
    step = raw()
    PlaybookCreate(name="A", steps=[step])
    PlaybookCreate(name="A", steps=[step] * 50)
    for steps in ([], [step] * 51):
        with pytest.raises(ValidationError):
            PlaybookCreate(name="A", steps=steps)


@pytest.mark.parametrize("name", ["", "   ", "x" * 121])
def test_name_bounds(name: str) -> None:
    with pytest.raises(ValidationError):
        PlaybookCreate(name=name, steps=[raw()])


def test_name_is_trimmed() -> None:
    assert PlaybookCreate(name="  FCL  ", steps=[raw()]).name == "FCL"


def test_update_cannot_null_name_or_steps_but_may_clear_text() -> None:
    for field in ("name", "steps"):
        with pytest.raises(ValidationError):
            PlaybookUpdate(**{field: None})
    cleared = PlaybookUpdate(description=None, applies_to=None)
    assert cleared.model_fields_set == {"description", "applies_to"}
    with pytest.raises(ValidationError):
        PlaybookUpdate(steps=[])


def test_the_playbook_task_source_exists() -> None:
    assert TaskSource.PLAYBOOK.value == "playbook"


# ---------------------------------------------------------------- the service with fakes


class FakePlaybooks:
    def __init__(self, *rows: Playbook) -> None:
        self.rows = {r.id: r for r in rows}
        self.added: list[Playbook] = []

    async def get_one(self, playbook_id: uuid.UUID, *, lock: bool = False) -> Playbook | None:
        return self.rows.get(playbook_id)

    async def name_taken(self, name: str, *, exclude: uuid.UUID | None = None) -> bool:
        return any(
            r.name.lower() == name.lower() and r.archived_at is None and r.id != exclude
            for r in [*self.rows.values(), *self.added]
        )

    async def add(self, obj: Playbook) -> Playbook:
        obj.created_at = obj.updated_at = NOW
        self.added.append(obj)
        return obj

    async def flush(self) -> None:
        return None

    async def refresh(self, obj: Playbook) -> None:
        obj.created_at = obj.updated_at = NOW


class FakeMembers:
    def __init__(self, *ids: uuid.UUID) -> None:
        self.ids = set(ids)
        self.asked: list[list[uuid.UUID]] = []

    async def by_ids(self, ids: list[uuid.UUID]) -> dict[uuid.UUID, Any]:
        self.asked.append(list(ids))
        return {i: object() for i in ids if i in self.ids}


class Recorder:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def record(self, ctx: Any, **kw: Any) -> None:
        self.calls.append(kw)

    async def append(self, ctx: Any, **kw: Any) -> None:
        self.calls.append(kw)


def make(
    playbooks: FakePlaybooks, members: FakeMembers | None = None
) -> tuple[PlaybookService, Recorder, Recorder]:
    audit, events = Recorder(), Recorder()
    service = PlaybookService(
        TenantContext(tenant_id=TENANT, actor_type=ActorType.SYSTEM),
        cast(PlaybookRepository, playbooks),
        cast(Any, members or FakeMembers()),
        cast(Any, audit),
        cast(Any, events),
        permissions=frozenset({Permission.SETTINGS_MANAGE}),
    )
    return service, audit, events


def row(name: str = "Export", *, version: int = 1, archived: bool = False) -> Playbook:
    return Playbook(
        id=uuid.uuid4(),
        tenant_id=TENANT,
        name=name,
        description=None,
        applies_to=None,
        steps=stored(2),
        version=version,
        archived_at=NOW if archived else None,
        created_at=NOW,
        updated_at=NOW,
    )


async def test_create_checks_each_member_assignee_once_before_writing() -> None:
    member, stranger = uuid.uuid4(), uuid.uuid4()
    fakes = FakePlaybooks()
    members = FakeMembers(member)
    service, audit, _ = make(fakes, members)
    body = PlaybookCreate(
        name="A",
        steps=[
            raw(assignee=str(member)),
            raw(assignee=str(member)),
            raw(assignee="owner"),
            raw(assignee=None),
            raw(assignee=str(stranger)),
        ],
    )
    with pytest.raises(UnprocessableError) as caught:
        await service.create(body)
    assert caught.value.details == {"code": "assignee_not_member"}
    assert sorted(members.asked[0]) == sorted([member, stranger])  # one lookup, no duplicates
    assert fakes.added == []
    assert audit.calls == []

    made = await service.create(PlaybookCreate(name="A", steps=body.steps[:4]))
    assert made.version == 1
    assert [s.assignee for s in made.steps] == [str(member), str(member), "owner", None]


async def test_create_without_member_assignees_asks_nobody() -> None:
    members = FakeMembers()
    service, _, _ = make(FakePlaybooks(), members)
    await service.create(PlaybookCreate(name="A", steps=[raw(assignee="owner")]))
    assert members.asked == [[]]


async def test_create_name_taken_is_case_insensitive() -> None:
    service, audit, events = make(FakePlaybooks(row("Export")))
    with pytest.raises(ConflictError) as caught:
        await service.create(PlaybookCreate(name="EXPORT", steps=[raw()]))
    assert caught.value.details == {"code": "playbook_name_taken"}
    assert audit.calls == events.calls == []


async def test_a_name_held_only_by_an_archived_playbook_is_free() -> None:
    service, _, _ = make(FakePlaybooks(row("Export", archived=True)))
    made = await service.create(PlaybookCreate(name="export", steps=[raw()]))
    assert made.name == "export"


async def test_update_answers_404_then_409_archived_then_412() -> None:
    gone = row(archived=True, version=3)
    live = row("Live", version=2)
    service, audit, _ = make(FakePlaybooks(gone, live))
    with pytest.raises(NotFoundError):
        await service.update(uuid.uuid4(), PlaybookUpdate(name="x"), expected_version=1)
    # Archived wins over a stale version.
    with pytest.raises(ConflictError) as caught:
        await service.update(gone.id, PlaybookUpdate(name="x"), expected_version=1)
    assert caught.value.details == {"code": "playbook_archived"}
    with pytest.raises(PreconditionFailedError):
        await service.update(live.id, PlaybookUpdate(name="x"), expected_version=1)
    assert audit.calls == []


async def test_update_bumps_the_version_and_audits_only_changed_fields() -> None:
    live = row("Live")
    keep = live.steps[0]
    service, audit, events = make(FakePlaybooks(live))
    out = await service.update(
        live.id,
        PlaybookUpdate(name="Renamed", steps=[{**keep, "title": "Changed"}]),
        expected_version=1,
    )
    assert out.version == 2
    assert [s.id for s in out.steps] == [uuid.UUID(keep["id"])]
    assert sorted(audit.calls[0]["changes"]) == ["name", "steps"]
    assert events.calls[0]["type"] == "playbook.updated"
    assert events.calls[0]["payload"]["fields"] == ["name", "steps"]


async def test_update_that_changes_nothing_writes_nothing() -> None:
    live = row("Live")
    service, audit, events = make(FakePlaybooks(live))
    out = await service.update(
        live.id, PlaybookUpdate(name="Live", steps=list(live.steps)), expected_version=1
    )
    assert out.name == "Live"
    assert out.version == 1
    assert audit.calls == events.calls == []


async def test_update_checks_assignees_only_when_steps_are_sent() -> None:
    stranger = str(uuid.uuid4())
    live = row("Live")
    live.steps = [{**live.steps[0], "assignee": stranger}]
    members = FakeMembers()
    service, _, _ = make(FakePlaybooks(live), members)
    out = await service.update(live.id, PlaybookUpdate(description="note"), expected_version=1)
    assert out.description == "note"
    assert members.asked == []
    with pytest.raises(UnprocessableError):
        await service.update(
            live.id, PlaybookUpdate(steps=[raw(assignee=stranger)]), expected_version=2
        )


async def test_archive_order_and_effect() -> None:
    gone = row("Gone", archived=True)
    live = row("Live", version=4)
    service, audit, events = make(FakePlaybooks(gone, live))
    with pytest.raises(NotFoundError):
        await service.archive(uuid.uuid4(), expected_version=1)
    with pytest.raises(NotFoundError):
        await service.archive(gone.id, expected_version=1)
    with pytest.raises(PreconditionFailedError):
        await service.archive(live.id, expected_version=1)
    await service.archive(live.id, expected_version=4)
    assert live.archived_at is not None
    assert live.version == 5
    assert audit.calls[0]["action"].value == "archive"
    assert events.calls[0]["type"] == "playbook.archived"


async def test_get_reads_archived_and_list_guards_include_archived() -> None:
    gone = row("Gone", archived=True)
    service, _, _ = make(FakePlaybooks(gone))
    assert (await service.get(gone.id)).archived_at is not None
    with pytest.raises(NotFoundError):
        await service.get(uuid.uuid4())
    plain = PlaybookService(
        TenantContext(tenant_id=TENANT, actor_type=ActorType.SYSTEM),
        cast(Any, FakePlaybooks()),
        cast(Any, FakeMembers()),
        cast(Any, Recorder()),
        cast(Any, Recorder()),
        permissions=frozenset({Permission.TRADE_READ}),
    )
    with pytest.raises(PermissionDeniedError):
        await plain.list(include_archived=True)
