"""AccessRequestService (#36) with in-memory repositories: the 24-hour window and the event it
appends."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

import pytest
from pydantic import ValidationError

from app.core import clock
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.schemas.access_request import AccessRequestCreate
from app.services.access_request_service import DEDUPE_WINDOW, AccessRequestService

NOW = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)
MEMBERSHIP = uuid.uuid4()
USER = uuid.uuid4()


class FakeRequests:
    def __init__(self, earlier: SimpleNamespace | None = None, notified: int = 2) -> None:
        self.earlier = earlier
        self.count = notified
        self.asked: list[dict[str, Any]] = []

    async def lock(self, **kwargs: Any) -> None:
        self.locked = kwargs

    async def latest_since(self, **kwargs: Any) -> SimpleNamespace | None:
        self.asked.append(kwargs)
        return self.earlier

    async def notified(self, event_id: uuid.UUID) -> int:
        return self.count


class FakeEvents:
    def __init__(self) -> None:
        self.appended: list[dict[str, Any]] = []

    async def append(self, ctx: TenantContext, **kwargs: Any) -> SimpleNamespace:
        self.appended.append(kwargs)
        return SimpleNamespace(id=uuid.uuid4(), created_at=NOW)


class FakeMembers:
    async def by_ids(self, ids: list[uuid.UUID]) -> dict[uuid.UUID, Any]:
        return {ids[0]: SimpleNamespace(full_name="Ravi Menon")}


def _service(requests: FakeRequests, events: FakeEvents, *, name: str | None = None) -> Any:
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=USER)
    return AccessRequestService(
        ctx,
        cast(Any, requests),
        cast(Any, events),
        cast(Any, FakeMembers()),
        membership_id=MEMBERSHIP,
        requester_name=name,
    )


@pytest.fixture(autouse=True)
def _now(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "now", lambda: NOW)


@pytest.mark.asyncio
async def test_new_request_appends_the_event_and_reports_the_count() -> None:
    requests, events = FakeRequests(notified=3), FakeEvents()
    result = await _service(requests, events).create(
        AccessRequestCreate(path="/payments/margin", what="Margins", message="Please")
    )
    assert (result.notified, result.already_requested, result.requested_at) == (3, False, NOW)
    [event] = events.appended
    assert event["type"] == "access.requested"
    assert event["subject_type"] == "membership"
    assert event["subject_id"] == MEMBERSHIP
    assert event["payload"] == {
        "path": "/payments/margin",
        "what": "Margins",
        "message": "Please",
        "requester_name": "Ravi Menon",
    }
    assert requests.asked[0]["since"] == NOW - DEDUPE_WINDOW
    assert requests.asked[0]["membership_id"] == MEMBERSHIP


@pytest.mark.asyncio
async def test_repeat_appends_nothing_and_returns_the_first_time() -> None:
    first = NOW - timedelta(hours=5)
    requests, events = FakeRequests(SimpleNamespace(created_at=first)), FakeEvents()
    result = await _service(requests, events).create(AccessRequestCreate(path="/x"))
    assert (result.notified, result.already_requested, result.requested_at) == (0, True, first)
    assert events.appended == []


@pytest.mark.asyncio
async def test_a_given_name_skips_the_lookup() -> None:
    events = FakeEvents()
    await _service(FakeRequests(), events, name="Asha").create(AccessRequestCreate(path="/x"))
    assert events.appended[0]["payload"]["requester_name"] == "Asha"


@pytest.mark.parametrize("path", ["/", "/a/b", "/a/[id]", "/a_b-c"])
def test_valid_paths(path: str) -> None:
    assert AccessRequestCreate(path=path).path == path


@pytest.mark.parametrize(
    "path", ["", "a", "//x.y", "/a?b=1", "/a#b", "/a b", "/é", "/" + "a" * 201]
)
def test_invalid_paths(path: str) -> None:
    with pytest.raises(ValidationError):
        AccessRequestCreate(path=path)


def test_text_is_trimmed_and_blank_becomes_none() -> None:
    assert AccessRequestCreate(path="/x", what="  Margins ").what == "Margins"
    assert AccessRequestCreate(path="/x", message="   ").message is None
    assert AccessRequestCreate(path="/x", what="").what is None
    with pytest.raises(ValidationError):
        AccessRequestCreate(path="/x", surprise="1")  # type: ignore[call-arg]
