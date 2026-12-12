"""Import wizard endpoints without a database (dependency overrides): templates, row listing and
fixing (`If-Match`), confirm, permissions and the OpenAPI contract (ADR 0106)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_current_user, get_import_service
from app.core.constants import Role
from app.core.integration_constants import ImportKind, ImportRowStatus, ImportTemplateFormat
from app.core.permissions import permissions_for
from app.schemas.auth import CurrentUser
from app.schemas.imports import ImportRead, ImportRowRead, ImportSummary
from app.schemas.pagination import Page
from app.services.import_service import ImportService
from tests.openapi_spec import openapi_spec

URL = "/api/v1/imports"
IMPORT_ID = uuid.uuid4()


def user(role: Role) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        email=f"{role.value}@example.test",
        permissions=permissions_for(role),
    )


def row(version: int = 2) -> ImportRowRead:
    return ImportRowRead(
        row_number=5,
        status=ImportRowStatus.VALID,
        version=version,
        cells=["Acme", "DE"],
        values={"legal_name": "Acme", "country": "DE"},  # type: ignore[dict-item]
        edited=[],
        errors=[],
        entity_id=None,
        parent_id=None,
        duplicate_reason=None,
    )


def imported() -> ImportRead:
    return ImportRead(
        id=IMPORT_ID,
        kind=ImportKind.PARTIES,
        status="completed",  # type: ignore[arg-type]
        filename="parties.xlsx",
        row_count=1,
        headers=["Company name"],
        proposal=[],
        mapping={"0": "legal_name"},  # type: ignore[dict-item]
        summary=ImportSummary(created=1),
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
        completed_at=datetime(2026, 12, 1, tzinfo=UTC),
        message="1 imported, 0 to fix, 0 already exist",
    )


class StubImports:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    @staticmethod
    def template(kind: ImportKind, fmt: ImportTemplateFormat) -> Any:
        return ImportService.render_template(kind, fmt)

    async def list_rows(self, import_id: uuid.UUID, **kw: Any) -> Page[ImportRowRead]:
        self.calls.append(("list_rows", (import_id, kw)))
        return Page(items=[row()], next_cursor=None)

    async def update_row(
        self, import_id: uuid.UUID, row_number: int, data: Any, *, expected_version: int
    ) -> ImportRowRead:
        self.calls.append(("update_row", (row_number, data.values, expected_version)))
        return row(expected_version + 1)

    async def confirm(self, import_id: uuid.UUID) -> ImportRead:
        self.calls.append(("confirm", import_id))
        return imported()


@pytest.fixture
def stub(app: FastAPI) -> Iterator[StubImports]:
    service = StubImports()
    app.dependency_overrides[get_import_service] = lambda: service
    app.dependency_overrides[get_current_user] = lambda: user(Role.OWNER)
    yield service
    app.dependency_overrides.clear()


@pytest.mark.parametrize(
    ("fmt", "media", "suffix"),
    [
        (None, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"),
        ("xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"),
        ("csv", "text/csv; charset=utf-8", "csv"),
    ],
)
async def test_template_downloads(
    client: httpx.AsyncClient, stub: StubImports, fmt: str | None, media: str, suffix: str
) -> None:
    params = {"format": fmt} if fmt else {}
    r = await client.get(f"{URL}/templates/products", params=params)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == media
    assert r.headers["content-disposition"] == (
        f'attachment; filename="eximflow-products-template.{suffix}"'
    )
    assert r.headers["x-content-type-options"] == "nosniff"
    assert len(r.content) > 100


async def test_template_as_json(client: httpx.AsyncClient, stub: StubImports) -> None:
    r = await client.get(f"{URL}/templates/contacts", params={"format": "json"})
    assert r.status_code == 200
    body = r.json()
    assert body["kind"] == "contacts"
    assert body["fields"][0] == {
        "field": "legal_name",
        "header": "Company name",
        "required": False,
        "note": body["fields"][0]["note"],
        "example": "Example Buyer Synthetic GmbH",
    }
    assert body["mapping_one_of"] == [["legal_name", "tax_id"]]


@pytest.mark.parametrize(
    "path", [f"{URL}/templates/widgets", f"{URL}/templates/parties?format=pdf"]
)
async def test_template_bad_kind_or_format_is_422(
    client: httpx.AsyncClient, stub: StubImports, path: str
) -> None:
    assert (await client.get(path)).status_code == 422


async def test_rows_filter_by_statuses_and_page(
    client: httpx.AsyncClient, stub: StubImports
) -> None:
    r = await client.get(
        f"{URL}/{IMPORT_ID}/rows",
        params=[("status", "invalid"), ("status", "duplicate"), ("limit", "10")],
    )
    assert r.status_code == 200, r.text
    assert r.json()["items"][0]["row_number"] == 5
    _, (import_id, kw) = stub.calls[0]
    assert import_id == IMPORT_ID
    assert kw == {
        "statuses": [ImportRowStatus.INVALID, ImportRowStatus.DUPLICATE],
        "cursor": None,
        "limit": 10,
    }
    assert (
        await client.get(f"{URL}/{IMPORT_ID}/rows", params={"status": "error"})
    ).status_code == 422


async def test_fixing_a_row_needs_if_match(client: httpx.AsyncClient, stub: StubImports) -> None:
    path = f"{URL}/{IMPORT_ID}/rows/5"
    body = {"values": {"country": "DE", "email": None}}
    assert (await client.patch(path, json=body)).status_code == 428
    assert (await client.patch(path, json=body, headers={"If-Match": "nope"})).status_code == 412
    r = await client.patch(path, json=body, headers={"If-Match": 'W/"2"'})
    assert r.status_code == 200, r.text
    assert r.headers["etag"] == 'W/"3"'
    assert stub.calls == [("update_row", (5, {"country": "DE", "email": None}, 2))]


@pytest.mark.parametrize(
    "body",
    [
        {"values": {}},
        {"values": {"not_a_field": "x"}},
        {"values": {"notes": "x" * 2001}},
        {"values": {"country": "DE"}, "extra": 1},
        {},
    ],
)
async def test_fix_body_is_validated(
    client: httpx.AsyncClient, stub: StubImports, body: dict[str, Any]
) -> None:
    r = await client.patch(f"{URL}/{IMPORT_ID}/rows/5", json=body, headers={"If-Match": 'W/"1"'})
    assert r.status_code == 422
    assert stub.calls == []


async def test_row_number_must_be_positive(client: httpx.AsyncClient, stub: StubImports) -> None:
    r = await client.patch(
        f"{URL}/{IMPORT_ID}/rows/0", json={"values": {"country": "DE"}}, headers={"If-Match": '"1"'}
    )
    assert r.status_code == 422


async def test_confirm(client: httpx.AsyncClient, stub: StubImports) -> None:
    r = await client.post(f"{URL}/{IMPORT_ID}/confirm")
    assert r.status_code == 200
    assert r.json()["summary"]["created"] == 1
    assert stub.calls == [("confirm", IMPORT_ID)]


# Finance reaches the wizard (it imports invoices); which kinds a role may import is the
# service's check (tests/services/imports/test_permissions.py).
@pytest.mark.parametrize("role", [Role.VIEWER])
async def test_roles_without_any_import_permission_are_refused(
    app: FastAPI, client: httpx.AsyncClient, stub: StubImports, role: Role
) -> None:
    app.dependency_overrides[get_current_user] = lambda: user(role)
    requests = [
        client.get(f"{URL}/templates/parties"),
        client.get(f"{URL}/{IMPORT_ID}/rows"),
        client.patch(
            f"{URL}/{IMPORT_ID}/rows/2",
            json={"values": {"country": "DE"}},
            headers={"If-Match": '"1"'},
        ),
        client.post(f"{URL}/{IMPORT_ID}/confirm"),
    ]
    for request in requests:
        assert (await request).status_code == 403
    assert stub.calls == []


def test_contract(app: FastAPI) -> None:
    spec = openapi_spec()
    template = spec["paths"]["/api/v1/imports/templates/{kind}"]["get"]
    content = template["responses"]["200"]["content"]
    assert set(content) == {
        "application/json",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "text/csv",
    }
    assert content["text/csv"]["schema"] == {"type": "string", "format": "binary"}
    patch = spec["paths"]["/api/v1/imports/{import_id}/rows/{row_number}"]["patch"]
    assert {"412", "428", "404", "409", "422"} <= set(patch["responses"])
    assert patch["operationId"] == "update_import_row"
    for path, method in [
        ("/api/v1/imports/{import_id}/rows", "get"),
        ("/api/v1/imports/{import_id}/confirm", "post"),
        ("/api/v1/imports/templates/{kind}", "get"),
    ]:
        assert spec["paths"][path][method]["x-screens"] == ["IMX-02"]
