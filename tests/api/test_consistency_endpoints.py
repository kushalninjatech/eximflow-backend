"""`GET /shipments/{id}/consistency` without a database (dependency overrides): permissions,
path parsing, errors and the response shape (DOC-09, ADR 0125)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_consistency_service, get_current_user
from app.core.constants import Role
from app.core.exceptions import NotFoundError
from app.core.permissions import permissions_for
from app.schemas.auth import CurrentUser
from app.schemas.consistency import ConsistencyRead, ConsistencySummary
from tests.openapi_spec import openapi_spec

URL = "/api/v1/shipments/{}/consistency"


def user(role: Role) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        email=f"{role.value}@example.test",
        permissions=permissions_for(role),
    )


class StubConsistency:
    def __init__(self) -> None:
        self.calls: list[uuid.UUID] = []

    async def view(self, shipment_id: uuid.UUID) -> ConsistencyRead:
        self.calls.append(shipment_id)
        if shipment_id.int == 0:
            raise NotFoundError("Shipment not found.")
        return ConsistencyRead(
            shipment_id=shipment_id,
            shipment_ref="EXP-0001",
            computed_at=datetime(2026, 12, 2, tzinfo=UTC),
            as_of=date(2026, 12, 2),
            rules_source="starter",
            matrix_sha256="0" * 64,
            columns=[],
            rows=[],
            summary=ConsistencySummary(
                fields=0,
                mismatched_fields=0,
                blocking=0,
                warnings=0,
                info=0,
                unrecorded=0,
                open_discrepancies=0,
            ),
        )


@pytest.fixture
def stub(app: FastAPI) -> Iterator[StubConsistency]:
    service = StubConsistency()
    app.dependency_overrides[get_consistency_service] = lambda: service
    yield service
    app.dependency_overrides.clear()


@pytest.mark.parametrize("role", list(Role))
async def test_every_role_that_reads_trade_sees_the_view(
    app: FastAPI, client: httpx.AsyncClient, stub: StubConsistency, role: Role
) -> None:
    app.dependency_overrides[get_current_user] = lambda: user(role)
    sid = uuid.uuid4()
    r = await client.get(URL.format(sid))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["shipment_id"] == str(sid)
    assert body["summary"]["blocking"] == 0
    assert stub.calls == [sid]


async def test_signed_out_is_401(client: httpx.AsyncClient, stub: StubConsistency) -> None:
    r = await client.get(URL.format(uuid.uuid4()))
    assert r.status_code == 401
    assert stub.calls == []


async def test_bad_ids_and_unknown_shipments(
    app: FastAPI, client: httpx.AsyncClient, stub: StubConsistency
) -> None:
    app.dependency_overrides[get_current_user] = lambda: user(Role.VIEWER)
    assert (await client.get(URL.format("not-a-uuid"))).status_code == 422
    r = await client.get(URL.format(uuid.UUID(int=0)))
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/problem+json")


def test_the_route_is_tagged_with_its_screen(app: FastAPI) -> None:
    op = openapi_spec()["paths"]["/api/v1/shipments/{shipment_id}/consistency"]["get"]
    assert op["x-screens"] == ["DOC-09"]
    assert op["operationId"] == "get_shipment_consistency"
