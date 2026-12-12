"""Access and company setup routes: registered under the ADR 0081 path scheme, documented, and
closed to anonymous callers; the paths they replaced are gone (no aliases)."""

from __future__ import annotations

import re
import uuid

import httpx
import pytest
from fastapi import FastAPI

from tests.openapi_spec import openapi_spec

ID = str(uuid.uuid4())
# (method, path template exactly as published). Path parameters follow `{<singular>_id}`.
ROUTES = [
    ("PATCH", "/api/v1/me"),
    ("PUT", "/api/v1/me/signature"),
    ("GET", "/api/v1/me/workspaces"),
    ("GET", "/api/v1/workspace/invitations"),
    ("POST", "/api/v1/workspace/invitations"),
    ("DELETE", "/api/v1/workspace/invitations/{invitation_id}"),
    ("PATCH", "/api/v1/workspace/members/{member_id}"),
    ("DELETE", "/api/v1/workspace/members/{member_id}"),
    ("POST", "/api/v1/workspace/exports"),
    ("POST", "/api/v1/workspace/deletion-request"),
    ("GET", "/api/v1/workspace/deletion-request"),
    ("DELETE", "/api/v1/workspace/deletion-request"),
    ("GET", "/api/v1/workspace/data-requests"),
    ("GET", "/api/v1/workspace/data-requests/{data_request_id}"),
    ("GET", "/api/v1/roles"),
    ("GET", "/api/v1/settings/approval-limits"),
    ("PUT", "/api/v1/settings/approval-limits"),
    ("GET", "/api/v1/workspace/brand"),
    ("PUT", "/api/v1/workspace/logo"),
    ("PUT", "/api/v1/workspace/letterhead"),
    ("GET", "/api/v1/registration-types"),
    ("GET", "/api/v1/registrations"),
    ("POST", "/api/v1/registrations"),
    ("GET", "/api/v1/registrations/{registration_id}"),
    ("PATCH", "/api/v1/registrations/{registration_id}"),
    ("DELETE", "/api/v1/registrations/{registration_id}"),
    ("GET", "/api/v1/bank-accounts"),
    ("POST", "/api/v1/bank-accounts"),
    ("GET", "/api/v1/bank-accounts/{bank_account_id}"),
    ("PATCH", "/api/v1/bank-accounts/{bank_account_id}"),
    ("DELETE", "/api/v1/bank-accounts/{bank_account_id}"),
    ("GET", "/api/v1/parties/{party_id}/bank-accounts"),
    ("POST", "/api/v1/parties/{party_id}/bank-accounts"),
    ("GET", "/api/v1/parties/{party_id}/bank-accounts/{bank_account_id}"),
    ("PATCH", "/api/v1/parties/{party_id}/bank-accounts/{bank_account_id}"),
    ("DELETE", "/api/v1/parties/{party_id}/bank-accounts/{bank_account_id}"),
    ("POST", "/api/v1/parties/{party_id}/bank-accounts/{bank_account_id}/verify"),
    ("GET", "/api/v1/parties/{party_id}/summary"),
    ("GET", "/api/v1/payment-terms"),
    ("POST", "/api/v1/payment-terms"),
    ("GET", "/api/v1/payment-terms/{payment_term_id}"),
    ("PATCH", "/api/v1/payment-terms/{payment_term_id}"),
    ("DELETE", "/api/v1/payment-terms/{payment_term_id}"),
]

# Replaced by the routes above (ADR 0081 §2): no aliases, so they no longer route.
REMOVED = [
    ("POST", "/api/v1/workspace/export"),
    ("POST", "/api/v1/workspace/delete"),
    ("POST", "/api/v1/workspace/delete/cancel"),
    ("GET", "/api/v1/registrations/types"),
]

_PARAM = re.compile(r"\{[a-z_]+\}")


def _concrete(path: str) -> str:
    return _PARAM.sub(ID, path)


@pytest.mark.parametrize(("method", "path"), ROUTES)
async def test_anonymous_callers_get_401(client: httpx.AsyncClient, method: str, path: str) -> None:
    r = await client.request(method, _concrete(path))
    assert r.status_code == 401, r.text
    assert r.headers["content-type"].startswith("application/problem+json")


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_routes_are_in_the_contract_with_their_exact_path(
    app: FastAPI, method: str, path: str
) -> None:
    spec = openapi_spec()
    assert path in spec["paths"], path
    operation = spec["paths"][path][method.lower()]
    assert operation["summary"]
    assert len(operation["tags"]) == 1


def test_path_parameters_follow_the_singular_id_scheme() -> None:
    for method, path in ROUTES:
        for param in _PARAM.findall(path):
            assert param.endswith("_id}"), (method, path)
            assert param not in {"{id}", "{membership_id}", "{request_id}", "{bank_id}"}


@pytest.mark.parametrize(("method", "path"), REMOVED)
def test_replaced_paths_are_gone(app: FastAPI, method: str, path: str) -> None:
    spec = openapi_spec()
    assert method.lower() not in spec["paths"].get(path, {}), path


@pytest.mark.parametrize(
    "path",
    ["/api/v1/workspace/export", "/api/v1/workspace/delete", "/api/v1/workspace/delete/cancel"],
)
async def test_replaced_workspace_actions_answer_404(client: httpx.AsyncClient, path: str) -> None:
    r = await client.post(path)
    assert r.status_code == 404, r.text
