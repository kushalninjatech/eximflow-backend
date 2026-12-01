"""Reference endpoints without a database: wiring, validation, caching headers, errors."""

from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_reference_service
from tests.services.fake_reference import fake_service

PREFIX = "/api/v1/reference"


@pytest.fixture
def app(app: FastAPI) -> FastAPI:
    service, _ = fake_service()
    app.dependency_overrides[get_reference_service] = lambda: service
    return app


@pytest.mark.parametrize(
    "path",
    [
        "countries",
        "currencies",
        "ports",
        "ports/DEHAM",
        "incoterms",
        "units",
        "package-types",
        "container-types",
        "imdg-classes",
        "hs",
    ],
)
async def test_success_is_publicly_cacheable(client: httpx.AsyncClient, path: str) -> None:
    r = await client.get(f"{PREFIX}/{path}")
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "public, max-age=86400"


async def test_unknown_port_is_problem_json_and_not_cached(client: httpx.AsyncClient) -> None:
    r = await client.get(f"{PREFIX}/ports/XXZZZ")
    assert r.status_code == 404
    assert r.headers["content-type"] == "application/problem+json"
    assert r.json()["detail"] == "We couldn't find a port with that UN/LOCODE."
    assert r.headers.get("cache-control", "no-store") == "no-store"  # errors are never cached


async def test_ports_page_shape(client: httpx.AsyncClient) -> None:
    body = (await client.get(f"{PREFIX}/ports", params={"q": "ham"})).json()
    assert body["next_cursor"] == "next-page"
    assert body["items"][0]["unlocode"] == "DEHAM"
    assert body["items"][0]["functions"] == ["seaport", "airport"]


@pytest.mark.parametrize(
    ("path", "params"),
    [
        ("ports", {"country": "IND"}),
        ("ports", {"country": "1N"}),
        ("ports", {"function": "spaceport"}),
        ("ports", {"limit": "0"}),
        ("ports", {"limit": "201"}),
        ("ports", {"q": "x" * 101}),
        ("ports", {"cursor": "c" * 513}),
        ("ports/DEHAMB", {}),
        ("ports/DE-HA", {}),
        ("units", {"kind": "time"}),
        ("hs", {"level": "subheading"}),
    ],
)
async def test_invalid_input_is_422(
    client: httpx.AsyncClient, path: str, params: dict[str, str]
) -> None:
    r = await client.get(f"{PREFIX}/{path}", params=params)
    assert r.status_code == 422, r.text
    assert r.headers.get("cache-control", "no-store") == "no-store"  # errors are never cached


async def test_units_kind_filter(client: httpx.AsyncClient) -> None:
    body = (await client.get(f"{PREFIX}/units", params={"kind": "weight"})).json()
    assert [u["code"] for u in body] == ["KGM"]
    assert body[0]["factor_to_base"] == "1"


async def test_reference_routes_are_in_openapi(client: httpx.AsyncClient) -> None:
    paths = (await client.get("/openapi.json")).json()["paths"]
    for p in ("countries", "ports", "ports/{unlocode}", "hs", "units", "package-types"):
        assert f"{PREFIX}/{p}" in paths
