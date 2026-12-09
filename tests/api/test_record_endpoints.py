"""Record-framework endpoints without a database (dependency overrides): parameter parsing,
status codes, ETags and auth."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import (
    get_current_user,
    get_export_service,
    get_notification_service,
    get_search_service,
    get_task_service,
)
from app.core.constants import Role
from app.core.exceptions import BadRequestError
from app.core.permissions import permissions_for
from app.schemas.auth import CurrentUser
from app.schemas.notification import NotificationPreferencesRead
from app.schemas.pagination import Page
from tests.openapi_spec import openapi_spec

USER = CurrentUser(
    user_id=uuid.uuid4(),
    tenant_id=uuid.uuid4(),
    membership_id=uuid.uuid4(),
    role=Role.OPS,
    email="ops@example.test",
    permissions=permissions_for(Role.OPS),
)


class StubTasks:
    def __init__(self) -> None:
        self.queries: list[Any] = []

    async def list(self, query: Any, *, cursor: str | None, limit: int | None) -> Page[Any]:
        self.queries.append(query)
        return Page(items=[])


class StubSearch:
    async def lookup(self, ref: str) -> Any:
        raise BadRequestError("Type at least 2 characters.")

    async def search(self, q: str, types: Any, *, cursor: str | None, limit: int | None) -> Any:
        return {"items": [], "next_cursor": None}


class StubNotifications:
    def __init__(self) -> None:
        self.expected: list[int | None] = []

    async def preferences(self) -> NotificationPreferencesRead:
        return NotificationPreferencesRead(
            kinds=[], daily_digest=False, digest_hour=8, email_available=True, version=3
        )

    async def put_preferences(self, data: Any, *, expected_version: int | None) -> Any:
        self.expected.append(expected_version)
        return await self.preferences()


class StubExports:
    async def create(self, data: Any) -> Any:
        return {
            "id": str(uuid.uuid4()),
            "resource": data.resource.value,
            "resource_label": "Parties",
            "format": "csv",
            "filters": {},
            "columns": ["legal_name"],
            "status": "queued",
            "row_count": None,
            "size_bytes": None,
            "file_name": None,
            "error": None,
            "created_at": datetime(2026, 12, 1, tzinfo=UTC).isoformat(),
            "created_by": None,
            "started_at": None,
            "finished_at": None,
            "expires_at": None,
        }


@pytest.fixture
def stubs(app: FastAPI) -> Iterator[dict[str, Any]]:
    s: dict[str, Any] = {
        "tasks": StubTasks(),
        "notifications": StubNotifications(),
    }
    app.dependency_overrides[get_current_user] = lambda: USER
    app.dependency_overrides[get_task_service] = lambda: s["tasks"]
    app.dependency_overrides[get_search_service] = StubSearch
    app.dependency_overrides[get_notification_service] = lambda: s["notifications"]
    app.dependency_overrides[get_export_service] = StubExports
    yield s
    app.dependency_overrides.clear()


@pytest.mark.parametrize(
    ("assignee", "who", "unassigned"),
    [("me", USER.user_id, False), ("none", None, False), (None, None, False)],
)
async def test_task_list_reads_the_assignee(
    client: httpx.AsyncClient,
    stubs: dict[str, Any],
    assignee: str | None,
    who: Any,
    unassigned: bool,
) -> None:
    params = {"assignee": assignee} if assignee else {}
    r = await client.get("/api/v1/tasks", params=params)
    assert r.status_code == 200
    query = stubs["tasks"].queries[-1]
    assert query.assignee == who
    assert query.unassigned is (assignee == "none")


async def test_task_list_takes_a_user_id_and_rejects_junk(
    client: httpx.AsyncClient, stubs: dict[str, Any]
) -> None:
    uid = uuid.uuid4()
    assert (await client.get("/api/v1/tasks", params={"assignee": str(uid)})).status_code == 200
    assert stubs["tasks"].queries[-1].assignee == uid
    assert (await client.get("/api/v1/tasks", params={"assignee": "everyone"})).status_code == 422
    r = await client.get("/api/v1/tasks", params={"status": ["open", "done"], "open": "true"})
    assert r.status_code == 200
    q = stubs["tasks"].queries[-1]
    assert [s.value for s in q.statuses] == ["open", "done"]
    assert q.open_only is True


async def test_preferences_put_if_match_is_optional(
    client: httpx.AsyncClient, stubs: dict[str, Any]
) -> None:
    r = await client.put("/api/v1/me/notification-preferences", json={})
    assert r.status_code == 200
    assert r.headers["ETag"] == 'W/"3"'
    await client.put("/api/v1/me/notification-preferences", json={}, headers={"If-Match": 'W/"3"'})
    assert stubs["notifications"].expected == [None, 3]
    r = await client.put(
        "/api/v1/me/notification-preferences", json={}, headers={"If-Match": "garbage"}
    )
    assert r.status_code == 412


async def test_search_and_lookup_parameters(
    client: httpx.AsyncClient, stubs: dict[str, Any]
) -> None:
    assert (await client.get("/api/v1/search", params={"q": "a"})).status_code == 422
    assert (
        await client.get("/api/v1/search", params={"q": "ab", "types": "spaceship"})
    ).status_code == 422
    assert (
        await client.get("/api/v1/search", params={"q": "ab", "types": "party"})
    ).status_code == 200
    assert (await client.get("/api/v1/lookup", params={"ref": "  "})).status_code == 400


async def test_export_create_is_accepted(client: httpx.AsyncClient, stubs: dict[str, Any]) -> None:
    r = await client.post("/api/v1/exports", json={"resource": "parties"})
    assert r.status_code == 202
    assert r.json()["status"] == "queued"
    assert (await client.post("/api/v1/exports", json={"resource": "nope"})).status_code == 422


RECORD_PATHS = {
    "/api/v1/tasks": {"get", "post"},
    "/api/v1/tasks/{task_id}": {"get", "patch", "delete"},
    "/api/v1/tasks/{task_id}/restore": {"post"},
    "/api/v1/tasks/{task_id}/checklist-items": {"post"},
    "/api/v1/tasks/{task_id}/checklist-items/{checklist_item_id}": {"patch", "delete"},
    "/api/v1/files": {"get", "post"},
    "/api/v1/file-links": {"post"},
    "/api/v1/file-links/{file_link_id}": {"patch", "delete"},
    "/api/v1/comments": {"get", "post"},
    "/api/v1/comments/{comment_id}": {"patch", "delete"},
    "/api/v1/comments/{comment_id}/revisions": {"get"},
    "/api/v1/interactions": {"get", "post"},
    "/api/v1/notifications": {"get"},
    "/api/v1/notifications/read-all": {"post"},
    "/api/v1/notifications/{notification_id}/read": {"post"},
    "/api/v1/me/notification-preferences": {"get", "put"},
    "/api/v1/exports": {"get", "post"},
    "/api/v1/exports/resources": {"get"},
    "/api/v1/exports/{export_id}": {"get"},
    "/api/v1/lookup": {"get"},
    "/api/v1/search": {"get"},
    "/api/v1/parties/{party_id}/restore": {"post"},
    "/api/v1/parties/{party_id}/contacts/{contact_id}/restore": {"post"},
    "/api/v1/products/{product_id}/restore": {"post"},
    "/api/v1/rule-packs/{rule_pack_id}/restore": {"post"},
    "/api/v1/document-templates/{document_template_id}/restore": {"post"},
}


def test_record_routes_follow_the_path_scheme(app: FastAPI) -> None:
    """ADR 0081: kebab-case plural collections, `{<singular>_id}` parameters, verbs as actions;
    the shipment-only task routes and `/files/links` are gone (no aliases)."""
    paths = openapi_spec()["paths"]
    for path, methods in RECORD_PATHS.items():
        assert path in paths, path
        assert methods <= set(paths[path]), (path, set(paths[path]))
    for gone in (
        "/api/v1/shipments/{shipment_id}/tasks",
        "/api/v1/shipments/{shipment_id}/tasks/{task_id}",
        "/api/v1/files/links",
        "/api/v1/files/links/{link_id}",
        "/api/v1/tasks/{task_id}/checklist",
        "/api/v1/tasks/{task_id}/checklist/{item_id}",
    ):
        assert gone not in paths, gone


async def test_the_former_shipment_task_paths_are_not_found(
    client: httpx.AsyncClient, stubs: dict[str, Any]
) -> None:
    sid, tid = uuid.uuid4(), uuid.uuid4()
    assert (await client.get(f"/api/v1/shipments/{sid}/tasks")).status_code == 404
    assert (await client.post(f"/api/v1/shipments/{sid}/tasks", json={})).status_code == 404
    r = await client.patch(f"/api/v1/shipments/{sid}/tasks/{tid}", json={})
    assert r.status_code == 404
    # The generic list takes the shipment as its subject.
    r = await client.get(
        "/api/v1/tasks", params={"subject_type": "shipment", "subject_id": str(sid), "open": "true"}
    )
    assert r.status_code == 200
    query = stubs["tasks"].queries[-1]
    assert (query.subject_type, query.subject_id, query.open_only) == ("shipment", sid, True)
