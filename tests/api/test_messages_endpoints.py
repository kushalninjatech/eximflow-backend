"""Messages, templates, the inbox by hand and the document editor with stubbed services:
auth, permissions, If-Match and the OpenAPI contract. Real flows run in tests/integration."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import (
    get_current_user,
    get_document_editor_service,
    get_document_record_service,
    get_idempotency_service,
    get_inbox_actions_service,
    get_message_service,
    get_message_template_service,
)
from app.core.constants import Role
from app.core.permissions import permissions_for
from app.schemas.auth import CurrentUser
from tests.openapi_spec import openapi_spec

ID = uuid.uuid4()


class Stub:
    """Stands in for any service: records calls; every method returns None."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def __getattr__(self, name: str) -> Any:
        async def call(*args: Any, **kwargs: Any) -> None:
            self.calls.append((name, args, kwargs))

        return call


@pytest.fixture
def role() -> Role:
    return Role.OPERATIONS


@pytest.fixture
def stub(app: FastAPI, role: Role) -> Stub:
    service = Stub()
    user = CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        email="ops@example.test",
        permissions=permissions_for(role),
    )
    app.dependency_overrides[get_current_user] = lambda: user
    for dep in (
        get_message_service,
        get_message_template_service,
        get_inbox_actions_service,
        get_document_editor_service,
        get_document_record_service,
        get_idempotency_service,
    ):
        app.dependency_overrides[dep] = lambda: service
    return service


MESSAGE = {
    "subject_type": "shipment",
    "subject_id": str(ID),
    "channel": "email",
    "party_id": str(ID),
    "contact_ids": [str(ID)],
    "body": "Hello",
}


async def test_sending_needs_a_token(client: httpx.AsyncClient) -> None:
    assert (await client.post("/api/v1/messages", json=MESSAGE)).status_code == 401


@pytest.mark.parametrize("role", [Role.VIEWER])
async def test_a_viewer_cannot_send_or_reply_or_finalise(
    client: httpx.AsyncClient, stub: Stub
) -> None:
    assert (await client.post("/api/v1/messages", json=MESSAGE)).status_code == 403
    r = await client.post(f"/api/v1/inbox/threads/{ID}/replies", json={"body": "x"})
    assert r.status_code == 403
    assert (await client.post(f"/api/v1/documents/{ID}/finalize")).status_code == 403
    assert stub.calls == []


@pytest.mark.parametrize("role", [Role.SALES])
async def test_templates_are_settings(client: httpx.AsyncClient, stub: Stub) -> None:
    r = await client.post("/api/v1/message-templates", json={"name": "x", "body_template": "Hi"})
    assert r.status_code == 403
    r = await client.delete(f"/api/v1/message-templates/{ID}", headers={"If-Match": 'W/"1"'})
    assert r.status_code == 403
    assert stub.calls == []


async def test_writes_need_if_match(client: httpx.AsyncClient, stub: Stub) -> None:
    r = await client.patch(f"/api/v1/inbox/threads/{ID}", json={"read": True})
    assert r.status_code == 428
    r = await client.put(f"/api/v1/documents/{ID}/data", json={"overrides": {}})
    assert r.status_code == 428
    r = await client.patch(f"/api/v1/documents/{ID}", json={"doc_number": "X"})
    assert r.status_code == 428
    assert stub.calls == []


async def test_request_bodies_are_strict(client: httpx.AsyncClient, stub: Stub) -> None:
    r = await client.post("/api/v1/messages", json={**MESSAGE, "to": ["x@y.example"]})
    assert r.status_code == 422
    assert r.headers["content-type"] == "application/problem+json"
    r = await client.put(
        f"/api/v1/documents/{ID}/data",
        json={"overrides": {"Bad Path": 1}},
        headers={"If-Match": 'W/"1"'},
    )
    assert r.status_code == 422
    r = await client.post(f"/api/v1/documents/{ID}/revise", json={"reason": " "})
    assert r.status_code == 422
    assert stub.calls == []


def test_the_new_routes_carry_their_screens(app: FastAPI) -> None:
    spec = openapi_spec()
    expect = {
        ("post", "/api/v1/messages"): ["MSG-01"],
        ("get", "/api/v1/messages"): ["PTY-03j", "SHP-03l"],
        ("patch", "/api/v1/inbox/threads/{thread_id}"): ["INB-01"],
        ("post", "/api/v1/inbox/threads/{thread_id}/replies"): ["INB-04"],
        ("get", "/api/v1/documents/{document_id}/data"): ["DOC-04"],
        ("post", "/api/v1/documents/{document_id}/finalize"): ["DOC-06", "DOC-07"],
        ("get", "/api/v1/documents/{document_id}/versions"): ["DOC-08"],
        ("delete", "/api/v1/documents/{document_id}"): ["DOC-02", "DOC-05"],
    }
    for (method, path), screens in expect.items():
        assert spec["paths"][path][method]["x-screens"] == screens, (method, path)
