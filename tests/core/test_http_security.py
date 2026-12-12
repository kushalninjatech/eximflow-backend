"""HTTP hardening middleware (ADR 0066): security headers, body limits, strict content types, CORS."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import Settings
from app.core.constants import AppEnv
from app.core.exceptions import ConfigError, install_error_handlers
from app.core.http_security import (
    API_CSP,
    BodyLimit,
    BodySizeLimitMiddleware,
    SecurityHeadersMiddleware,
    StrictContentTypeMiddleware,
    content_type_allowed,
    cors_origins,
    limit_for,
    security_headers,
)
from app.main import body_limits, create_app, upload_paths
from tests.openapi_spec import openapi_spec


def _echo_app() -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)

    @app.post("/json")
    async def json_endpoint(request: Request) -> dict[str, int]:
        return {"size": len(await request.body())}

    @app.post("/upload")
    async def upload(request: Request) -> dict[str, int]:
        return {"size": len(await request.body())}

    @app.post("/hook/x")
    async def hook(request: Request) -> dict[str, int]:
        return {"size": len(await request.body())}

    @app.get("/cached")
    async def cached() -> dict[str, str]:
        from fastapi.responses import JSONResponse

        return JSONResponse({"ok": "yes"}, headers={"cache-control": "public, max-age=60"})  # type: ignore[return-value]

    return app


@pytest.fixture
async def guarded() -> AsyncIterator[httpx.AsyncClient]:
    app = _echo_app()
    app.add_middleware(
        StrictContentTypeMiddleware,
        multipart_paths=[re.compile("/upload")],
        exempt_paths=[re.compile("/hook/.+")],
    )
    app.add_middleware(
        BodySizeLimitMiddleware,
        default_max_bytes=100,
        rules=[BodyLimit.of("/upload", 1000)],
    )
    app.add_middleware(SecurityHeadersMiddleware, hsts=True)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        yield c


# ---------------------------------------------------------------- security headers


async def test_every_response_carries_security_headers(guarded: httpx.AsyncClient) -> None:
    r = await guarded.post("/json", json={"a": 1})
    assert r.status_code == 200
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["content-security-policy"] == API_CSP
    assert r.headers["strict-transport-security"].startswith("max-age=31536000")
    assert r.headers["cache-control"] == "no-store"


async def test_an_endpoint_cache_policy_is_kept(guarded: httpx.AsyncClient) -> None:
    r = await guarded.get("/cached")
    assert r.headers["cache-control"] == "public, max-age=60"


async def test_error_responses_carry_headers_too(guarded: httpx.AsyncClient) -> None:
    r = await guarded.get("/missing")
    assert r.status_code == 404
    assert r.headers["x-frame-options"] == "DENY"


def test_no_hsts_without_tls_and_no_csp_on_docs() -> None:
    names = {k for k, _ in security_headers(hsts=False, path="/docs")}
    assert b"strict-transport-security" not in names
    assert b"content-security-policy" not in names
    assert b"content-security-policy" in {k for k, _ in security_headers(hsts=False, path="/x")}


async def test_real_app_sets_headers_and_hides_server(client: httpx.AsyncClient) -> None:
    r = await client.get("/api/v1/healthz")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "no-store"
    assert "server" not in r.headers


# ---------------------------------------------------------------- body size


async def test_declared_oversize_body_is_413_problem_json(guarded: httpx.AsyncClient) -> None:
    r = await guarded.post(
        "/json", content=b"x" * 101, headers={"content-type": "application/json"}
    )
    assert r.status_code == 413
    assert r.headers["content-type"] == "application/problem+json"
    body = r.json()
    assert body["type"].endswith("/payload-too-large")
    assert body["status"] == 413


async def test_body_at_the_limit_passes(guarded: httpx.AsyncClient) -> None:
    r = await guarded.post(
        "/json", content=b"x" * 100, headers={"content-type": "application/json"}
    )
    assert r.status_code == 200
    assert r.json() == {"size": 100}


async def test_upload_routes_get_their_own_limit(guarded: httpx.AsyncClient) -> None:
    ok = await guarded.post(
        "/upload", content=b"x" * 900, headers={"content-type": "multipart/form-data; boundary=b"}
    )
    assert ok.status_code == 200
    big = await guarded.post(
        "/upload", content=b"x" * 1001, headers={"content-type": "multipart/form-data; boundary=b"}
    )
    assert big.status_code == 413


async def test_chunked_body_without_length_is_cut_off_while_streaming(
    guarded: httpx.AsyncClient,
) -> None:
    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(10):
            yield b"y" * 50

    r = await guarded.post("/json", content=chunks(), headers={"content-type": "application/json"})
    assert r.status_code == 413


async def test_invalid_content_length_is_refused(guarded: httpx.AsyncClient) -> None:
    transport = guarded._transport  # same app
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        req = c.build_request(
            "POST", "/json", content=b"{}", headers={"content-type": "application/json"}
        )
        req.headers["content-length"] = "-5"
        r = await c.send(req)
    assert r.status_code == 413


@pytest.mark.parametrize(
    ("method", "path", "expected"),
    [
        ("POST", "/upload", 1000),
        ("GET", "/upload", 100),
        ("POST", "/upload/extra", 100),
        ("PATCH", "/anything", 100),
    ],
)
def test_limit_for_matches_method_and_full_path(method: str, path: str, expected: int) -> None:
    assert limit_for([BodyLimit.of("/upload", 1000)], 100, method, path) == expected


def test_app_limits_cover_every_upload_route() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    rules = body_limits(settings)
    prefix = settings.api_v1_prefix
    assert limit_for(rules, 1, "POST", f"{prefix}/documents") > settings.document_max_bytes
    assert limit_for(rules, 1, "POST", f"{prefix}/files") > settings.document_max_bytes
    assert limit_for(rules, 1, "POST", f"{prefix}/imports") > settings.import_max_bytes
    assert limit_for(rules, 1, "POST", f"{prefix}/payments/statements") > (
        settings.statement_max_bytes
    )
    assert limit_for(rules, 1, "POST", f"{prefix}/webhooks/composio") == settings.webhook_max_bytes
    assert limit_for(rules, 7, "POST", f"{prefix}/shipments") == 7
    uploads = upload_paths(settings)
    assert any(p.fullmatch(f"{prefix}/documents") for p in uploads)
    assert any(p.fullmatch(f"{prefix}/files") for p in uploads)
    assert not any(p.fullmatch(f"{prefix}/shipments") for p in uploads)


def test_every_multipart_endpoint_is_an_upload_route() -> None:
    """A new File()/Form() endpoint must be added to the upload routes (body limit + type)."""
    spec = openapi_spec()
    uploads = upload_paths(Settings(_env_file=None))  # type: ignore[call-arg]
    form_routes = [
        path
        for path, ops in spec["paths"].items()
        for op in ops.values()
        if any(
            t in op.get("requestBody", {}).get("content", {})
            for t in ("multipart/form-data", "application/x-www-form-urlencoded")
        )
    ]
    assert form_routes, "expected upload endpoints"
    for path in form_routes:
        assert any(p.fullmatch(path) for p in uploads), path


async def test_real_app_refuses_oversize_json(client: httpx.AsyncClient) -> None:
    r = await client.post(
        "/api/v1/parties",
        content=b"{" + b" " * (1024 * 1024 + 1) + b"}",
        headers={"content-type": "application/json"},
    )
    assert r.status_code == 413


# ---------------------------------------------------------------- content types


@pytest.mark.parametrize(
    ("content_type", "multipart", "allowed"),
    [
        ("application/json", False, True),
        ("application/json; charset=utf-8", False, True),
        ("APPLICATION/JSON", False, True),
        ("application/merge-patch+json", False, True),
        ("application/problem+json", False, True),
        ("text/plain", False, False),
        ("application/x-www-form-urlencoded", False, False),
        ("multipart/form-data; boundary=x", False, False),
        ("multipart/form-data; boundary=x", True, True),
        ("application/x-www-form-urlencoded", True, True),
        ("application/xml", True, False),
        (None, False, False),
        ("application/jsonp", False, False),
    ],
)
def test_content_type_allowed(content_type: str | None, multipart: bool, allowed: bool) -> None:
    assert content_type_allowed(content_type, allow_multipart=multipart) is allowed


async def test_text_plain_body_is_415(guarded: httpx.AsyncClient) -> None:
    r = await guarded.post("/json", content=b'{"a":1}', headers={"content-type": "text/plain"})
    assert r.status_code == 415
    assert r.json()["type"].endswith("/unsupported-media-type")


async def test_form_post_to_json_endpoint_is_415(guarded: httpx.AsyncClient) -> None:
    r = await guarded.post("/json", data={"a": "1"})
    assert r.status_code == 415


async def test_empty_body_needs_no_content_type(guarded: httpx.AsyncClient) -> None:
    r = await guarded.post("/json")
    assert r.status_code == 200


async def test_exempt_webhook_paths_take_any_type(guarded: httpx.AsyncClient) -> None:
    r = await guarded.post("/hook/x", content=b"abc", headers={"content-type": "text/plain"})
    assert r.status_code == 200


async def test_real_app_refuses_text_plain_on_a_json_endpoint(client: httpx.AsyncClient) -> None:
    r = await client.post("/api/v1/parties", content=b"{}", headers={"content-type": "text/plain"})
    assert r.status_code == 415


# ---------------------------------------------------------------- CORS


def test_cors_strict_refuses_wildcards_and_http() -> None:
    for bad in (["*"], ["http://app.eximflow.online"], ["https://app.eximflow.online/path"]):
        with pytest.raises(ConfigError):
            cors_origins(bad, strict=True)
    assert cors_origins(["https://app.eximflow.online/"], strict=True) == [
        "https://app.eximflow.online"
    ]
    assert cors_origins(["http://localhost:3000"], strict=False) == ["http://localhost:3000"]


def test_production_app_refuses_a_wildcard_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    prod = Settings(
        _env_file=None,  # type: ignore[call-arg]
        app_env=AppEnv.PRODUCTION,
        cors_origins=["*"],
        auth_provider="fake",
    )
    monkeypatch.setattr("app.main.get_settings", lambda: prod)
    with pytest.raises(ConfigError):
        create_app()


async def test_cors_preflight_allows_portal_workspace_header(client: httpx.AsyncClient) -> None:
    resp = await client.options(
        "/api/v1/portal/me",
        headers={
            "origin": "http://localhost:3000",
            "access-control-request-method": "GET",
            "access-control-request-headers": "authorization,x-portal-workspace",
        },
    )
    assert resp.status_code == 200
    assert "x-portal-workspace" in resp.headers["access-control-allow-headers"].lower()


async def test_cors_preflight_allows_only_listed_headers(client: httpx.AsyncClient) -> None:
    ok = await client.options(
        "/api/v1/parties",
        headers={
            "origin": "http://localhost:3000",
            "access-control-request-method": "POST",
            "access-control-request-headers": "authorization,content-type,idempotency-key",
        },
    )
    assert ok.status_code == 200
    assert ok.headers["access-control-allow-origin"] == "http://localhost:3000"
    bad = await client.options(
        "/api/v1/parties",
        headers={
            "origin": "https://evil.example",
            "access-control-request-method": "POST",
        },
    )
    assert "access-control-allow-origin" not in bad.headers
    odd = await client.options(
        "/api/v1/parties",
        headers={
            "origin": "http://localhost:3000",
            "access-control-request-method": "POST",
            "access-control-request-headers": "x-evil",
        },
    )
    assert odd.status_code == 400


def test_cors_middleware_is_installed() -> None:
    app = create_app()
    assert any(m.cls is CORSMiddleware for m in app.user_middleware)
