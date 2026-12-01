"""Constraint violations that slip past service checks (ADR 0009 §8, ADR 0040): a missing linked
record is a 422 with a stable code; any other conflict a 409. Never a 500."""

from __future__ import annotations

import httpx
import pytest
from fastapi import APIRouter, FastAPI
from sqlalchemy.exc import IntegrityError


class _CauseError(Exception):
    def __init__(self, sqlstate: str, constraint: str) -> None:
        super().__init__(constraint)
        self.sqlstate = sqlstate
        self.constraint_name = constraint


class _OrigError(Exception):
    pass


def _integrity(sqlstate: str, constraint: str) -> IntegrityError:
    orig = _OrigError("db")
    orig.__cause__ = _CauseError(sqlstate, constraint)
    return IntegrityError("INSERT ...", {}, orig)


@pytest.fixture
def app(app: FastAPI) -> FastAPI:
    router = APIRouter()

    @router.get("/api/v1/_test/fk")
    async def fk() -> None:
        raise _integrity("23503", "fk_documents_shipment_id_shipments")

    @router.get("/api/v1/_test/unique")
    async def unique() -> None:
        raise _integrity("23505", "uq_shipments_tenant_ref_live")

    app.include_router(router)
    return app


async def test_foreign_key_violation_is_422(client: httpx.AsyncClient) -> None:
    r = await client.get("/api/v1/_test/fk")
    assert r.status_code == 422
    body = r.json()
    assert body["details"] == {
        "code": "linked_record",
        "constraint": "fk_documents_shipment_id_shipments",
    }
    assert "doesn't exist in your workspace" in body["detail"]


async def test_other_integrity_errors_stay_409(client: httpx.AsyncClient) -> None:
    r = await client.get("/api/v1/_test/unique")
    assert r.status_code == 409


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/v1/operations/summary"),
        ("GET", "/api/v1/shipments/01a00000-0000-7000-8000-000000000001/requirements"),
        ("POST", "/api/v1/shipments/01a00000-0000-7000-8000-000000000001/check-runs"),
        ("POST", "/api/v1/orders/sales-orders/01a00000-0000-7000-8000-000000000001/shipments"),
        ("POST", "/api/v1/documents/01a00000-0000-7000-8000-000000000001/review"),
    ],
)
async def test_new_endpoints_need_a_signed_in_member(
    client: httpx.AsyncClient, method: str, path: str
) -> None:
    r = await client.request(method, path, json={})
    assert r.status_code == 401
