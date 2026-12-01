"""Access and company setup routes: registered, documented and closed to anonymous callers."""

from __future__ import annotations

import uuid

import httpx
import pytest
from fastapi import FastAPI

ID = str(uuid.uuid4())
ROUTES = [
    ("PATCH", "/api/v1/me"),
    ("PUT", "/api/v1/me/signature"),
    ("GET", "/api/v1/me/workspaces"),
    ("GET", "/api/v1/workspace/invitations"),
    ("POST", "/api/v1/workspace/invitations"),
    ("DELETE", f"/api/v1/workspace/invitations/{ID}"),
    ("DELETE", f"/api/v1/workspace/members/{ID}"),
    ("GET", "/api/v1/roles"),
    ("GET", "/api/v1/settings/approval-limits"),
    ("PUT", "/api/v1/settings/approval-limits"),
    ("GET", "/api/v1/workspace/brand"),
    ("PUT", "/api/v1/workspace/logo"),
    ("PUT", "/api/v1/workspace/letterhead"),
    ("GET", "/api/v1/registrations"),
    ("GET", "/api/v1/registrations/types"),
    ("POST", "/api/v1/registrations"),
    ("PATCH", f"/api/v1/registrations/{ID}"),
    ("DELETE", f"/api/v1/registrations/{ID}"),
    ("GET", "/api/v1/bank-accounts"),
    ("POST", "/api/v1/bank-accounts"),
    ("PATCH", f"/api/v1/bank-accounts/{ID}"),
    ("DELETE", f"/api/v1/bank-accounts/{ID}"),
    ("GET", f"/api/v1/parties/{ID}/bank-accounts"),
    ("POST", f"/api/v1/parties/{ID}/bank-accounts"),
    ("PATCH", f"/api/v1/parties/{ID}/bank-accounts/{ID}"),
    ("DELETE", f"/api/v1/parties/{ID}/bank-accounts/{ID}"),
    ("POST", f"/api/v1/parties/{ID}/bank-accounts/{ID}/verify"),
    ("GET", f"/api/v1/parties/{ID}/summary"),
    ("GET", "/api/v1/payment-terms"),
    ("POST", "/api/v1/payment-terms"),
    ("PATCH", f"/api/v1/payment-terms/{ID}"),
    ("DELETE", f"/api/v1/payment-terms/{ID}"),
]


@pytest.mark.parametrize(("method", "path"), ROUTES)
async def test_anonymous_callers_get_401(client: httpx.AsyncClient, method: str, path: str) -> None:
    r = await client.request(method, path)
    assert r.status_code == 401, r.text
    assert r.headers["content-type"].startswith("application/problem+json")


def test_routes_are_in_the_contract(app: FastAPI) -> None:
    spec = app.openapi()
    for method, path in ROUTES:
        template = path.replace(ID, "{x}")
        found = [
            p
            for p in spec["paths"]
            if p.count("/") == template.count("/")
            and all(
                a == b or (a.startswith("{") and b.startswith("{"))
                for a, b in zip(p.split("/"), template.split("/"), strict=True)
            )
        ]
        assert found, path
        assert method.lower() in spec["paths"][found[0]], path
