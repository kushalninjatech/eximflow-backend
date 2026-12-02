"""Every error leaves the API as RFC 9457 problem+json with a trace id; internals never leak."""

from __future__ import annotations

import httpx
import pytest
from fastapi import APIRouter, FastAPI

from app.core.exceptions import NotFoundError, UnprocessableError


@pytest.fixture
def app(app: FastAPI) -> FastAPI:
    router = APIRouter()

    @router.get("/api/v1/_test/missing")
    async def missing() -> None:
        raise NotFoundError(
            "Shipment EXP-0000 does not exist.", context={"shipment_ref": "EXP-0000"}
        )

    @router.get("/api/v1/_test/crash")
    async def crash() -> None:
        raise RuntimeError("secret internals")

    @router.get("/api/v1/_test/rule")
    async def rule() -> None:
        raise UnprocessableError(
            "GSTIN: wrong check character.",
            details={"code": "tax_id_invalid"},
            errors=[
                {
                    "loc": ["body", "tax_ids", 0, "value"],
                    "msg": "GSTIN: wrong check character.",
                    "type": "tax_id.checksum",
                }
            ],
        )

    @router.get("/api/v1/_test/typed/{n}")
    async def typed(n: int) -> int:
        return n

    app.include_router(router)
    return app


async def test_app_error_is_problem_json(client: httpx.AsyncClient) -> None:
    r = await client.get("/api/v1/_test/missing", headers={"x-request-id": "lb-123"})
    assert r.status_code == 404
    assert r.headers["content-type"] == "application/problem+json"
    assert r.json() == {
        "type": "https://eximflow.online/problems/not-found",
        "title": "Not found",
        "status": 404,
        "detail": "Shipment EXP-0000 does not exist.",
        "instance": "/api/v1/_test/missing",
        "traceId": "lb-123",
    }


async def test_unhandled_error_hides_internals(client: httpx.AsyncClient) -> None:
    r = await client.get("/api/v1/_test/crash")
    assert r.status_code == 500
    assert "secret internals" not in r.text
    assert r.json()["detail"] == "Internal server error."
    assert r.json()["traceId"] == r.headers["x-request-id"]


async def test_validation_error_lists_fields(client: httpx.AsyncClient) -> None:
    r = await client.get("/api/v1/_test/typed/abc")
    assert r.status_code == 422
    body = r.json()
    assert body["type"].endswith("/validation")
    assert body["errors"][0]["loc"] == ["path", "n"]


async def test_business_rule_field_errors_share_the_validation_shape(
    client: httpx.AsyncClient,
) -> None:
    r = await client.get("/api/v1/_test/rule")
    assert r.status_code == 422
    body = r.json()
    assert body["type"].endswith("/validation")
    assert body["details"] == {"code": "tax_id_invalid"}
    assert body["errors"] == [
        {
            "loc": ["body", "tax_ids", 0, "value"],
            "msg": "GSTIN: wrong check character.",
            "type": "tax_id.checksum",
        }
    ]


async def test_unknown_route_is_problem_json(client: httpx.AsyncClient) -> None:
    r = await client.get("/api/v1/nope")
    assert r.status_code == 404
    assert r.headers["content-type"] == "application/problem+json"


async def test_unsafe_request_id_is_replaced(client: httpx.AsyncClient) -> None:
    r = await client.get("/api/v1/healthz", headers={"x-request-id": "bad id!"})
    assert r.headers["x-request-id"] != "bad id!"


async def test_openapi_is_3_1(client: httpx.AsyncClient) -> None:
    spec = (await client.get("/openapi.json")).json()
    assert spec["openapi"].startswith("3.1")
    assert "/api/v1/readyz" in spec["paths"]
