"""Who reaches `/ops/v1` (#168 AC1, AC2): tenant tokens, API keys and tokens without an
organisation never do; staff-org users need an active allow-list row, then a recent second
factor. Every route under `/ops/v1` is enumerated from `app.routes`, so later routes are covered."""

from __future__ import annotations

import re
import uuid

import httpx
import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute, iter_route_contexts

from app.api import ratelimits
from app.api.deps import get_auth
from app.clients.auth.base import Principal
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.core.config import get_settings
from app.core.constants import Role
from app.core.platform_ops_constants import OperatorRole
from app.services.platform_ops_service import PlatformOpsService, recent_step_up
from tests.integration.conftest import Workspace
from tests.integration.ops.conftest import PersonFactory

ME = "/ops/v1/me"
API_KEY = "efk_" + "a" * 16 + "." + "B" * 43
_PARAM = re.compile(r"\{[^}]+\}")


def ops_operations(app: FastAPI) -> list[tuple[str, str]]:
    found = [
        (method, _PARAM.sub(str(uuid.uuid4()), str(ctx.path)))
        for ctx in iter_route_contexts(app.routes)
        if isinstance(ctx.original_route, APIRoute) and (ctx.path or "").startswith("/ops/")
        for method in sorted(ctx.methods or ())
    ]
    assert ("GET", ME) in found
    return found


class StubAuth:
    """An `AuthProvider` returning a fixed principal for any token."""

    def __init__(self, principal: Principal) -> None:
        self.principal = principal

    async def verify(self, bearer_token: str) -> Principal:
        return self.principal


def stub(
    app: FastAPI,
    *,
    org: str | None,
    subject: str,
    verified: bool,
    age: int | None,
) -> dict[str, str]:
    principal = Principal(
        provider="fake",
        subject=subject,
        org_external_id=org,
        second_factor_verified=verified,
        second_factor_age_minutes=age,
    )
    app.dependency_overrides[get_auth] = lambda: StubAuth(principal)
    return {"Authorization": "Bearer stubbed"}


def assert_code(r: httpx.Response, status: int, code: str) -> dict[str, object]:
    assert r.status_code == status, r.text
    assert r.headers["content-type"] == "application/problem+json"
    body: dict[str, object] = r.json()
    details = body["details"]
    assert isinstance(details, dict)
    assert details["code"] == code
    return details


# ---------------------------------------------------------------- AC1


async def test_ac1_tenant_tokens_refused_on_every_ops_route(
    app: FastAPI,
    client: httpx.AsyncClient,
    ws: Workspace,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    member = await ws.add_member(Role.ADMIN)
    tokens = [
        ws.headers(),  # the owner, no second factor
        {"Authorization": f"Bearer fake:{ws.org}:{ws.owner_subject}:mfa"},  # owner with MFA
        member,
        # Even an operator, when the token's organisation is a workspace: the org decides.
        operator.headers(ws.org),
        operator.headers("org_unknown_workspace"),
    ]
    for method, path in ops_operations(app):
        for headers in tokens:
            r = await client.request(method, path, headers=headers)
            assert_code(r, 403, "operator_only")
            assert r.json()["detail"] == "This area is for EximFlow staff only."
            assert "max_age_minutes" not in r.json()["details"]
    # A verified token with no organisation at all.
    headers = stub(app, org=None, subject=operator.subject, verified=True, age=0)
    for method, path in ops_operations(app):
        assert_code(await client.request(method, path, headers=headers), 403, "operator_only")


async def test_ac1_api_keys_and_missing_tokens(
    app: FastAPI, client: httpx.AsyncClient, staff_org: str, make_person: PersonFactory
) -> None:
    await make_person(OperatorRole.OPERATOR)
    for method, path in ops_operations(app):
        r = await client.request(method, path, headers={"Authorization": f"Bearer {API_KEY}"})
        assert_code(r, 403, "operator_only")
        r = await client.request(method, path)
        assert r.status_code == 401
        assert r.headers["content-type"] == "application/problem+json"
        for bad in ("garbage", "fake:only-two", "fake::x"):
            r = await client.request(method, path, headers={"Authorization": f"Bearer {bad}"})
            assert r.status_code == 401
            assert (r.json().get("details") or {}).get("code") != "step_up_required"


async def test_ac1_refusals_are_rate_limited(
    app: FastAPI,
    client: httpx.AsyncClient,
    ws: Workspace,
    staff_org: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = get_settings()
    monkeypatch.setattr(
        ratelimits,
        "get_settings",
        lambda: real.model_copy(update={"http_rate_limits": True, "auth_failures_per_minute": 3}),
    )
    limiter = MemoryRateLimiter()
    app.dependency_overrides[ratelimits.get_request_rate_limiter] = lambda: limiter
    for _ in range(3):
        assert (await client.get(ME, headers=ws.headers())).status_code == 403
    assert (await client.get(ME, headers=ws.headers())).status_code == 429


# ---------------------------------------------------------------- AC2


async def test_ac2_allow_list_and_step_up(
    app: FastAPI,
    client: httpx.AsyncClient,
    staff_org: str,
    make_person: PersonFactory,
    ops_service: PlatformOpsService,
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    stranger = await make_person()  # staff-org member, never added
    revoked = await make_person(OperatorRole.REVIEWER)
    await ops_service.revoke(revoked.email)
    inactive = await make_person(OperatorRole.OPERATOR, active=False)

    # Not on the allow-list (never added, revoked, inactive, no identity): 403, nothing about
    # step-up, even with a fresh second factor or none at all.
    for person in (stranger, revoked, inactive):
        for mfa in (True, False):
            assert_code(
                await client.get(ME, headers=person.headers(staff_org, mfa=mfa)),
                403,
                "operator_only",
            )
    r = await client.get(ME, headers={"Authorization": f"Bearer fake:{staff_org}:user_nobody:mfa"})
    assert_code(r, 403, "operator_only")

    # An operator without a second factor in this session.
    details = assert_code(
        await client.get(ME, headers=operator.headers(staff_org, mfa=False)),
        401,
        "step_up_required",
    )
    assert details["max_age_minutes"] == 10
    assert (await client.get(ME, headers=operator.headers(staff_org, mfa=False))).json()[
        "detail"
    ] == "Confirm it's you with your second factor to continue."

    # Too old (30, 11 > 10) or `amr` only (no age): not recent.
    for verified, age in ((True, 30), (True, 11), (True, None), (False, 0), (True, -1)):
        headers = stub(app, org=staff_org, subject=operator.subject, verified=verified, age=age)
        details = assert_code(await client.get(ME, headers=headers), 401, "step_up_required")
        assert details == {"code": "step_up_required", "max_age_minutes": 10}

    # Exactly at the limit is recent.
    headers = stub(app, org=staff_org, subject=operator.subject, verified=True, age=10)
    r = await client.get(ME, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["step_up_age_minutes"] == 10
    app.dependency_overrides.pop(get_auth)

    # A fresh second factor: the contract body.
    r = await client.get(ME, headers=operator.headers(staff_org))
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {
        "user_id",
        "email",
        "full_name",
        "role",
        "added_at",
        "step_up_age_minutes",
    }
    assert body["user_id"] == str(operator.user_id)
    assert body["email"] == operator.email
    assert body["full_name"] == "Synthetic Operator"
    assert body["role"] == "operator"
    assert body["step_up_age_minutes"] == 0
    assert body["added_at"]


async def test_ac2_step_up_window_follows_the_setting(
    app: FastAPI,
    client: httpx.AsyncClient,
    staff_org: str,
    make_person: PersonFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    operator = await make_person(OperatorRole.REVIEWER)
    monkeypatch.setenv("OPS_STEP_UP_MAX_AGE_MINUTES", "30")
    get_settings.cache_clear()
    headers = stub(app, org=staff_org, subject=operator.subject, verified=True, age=30)
    r = await client.get(ME, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["role"] == "reviewer"
    headers = stub(app, org=staff_org, subject=operator.subject, verified=True, age=31)
    details = assert_code(await client.get(ME, headers=headers), 401, "step_up_required")
    assert details["max_age_minutes"] == 30


def test_ac2_step_up_arithmetic() -> None:
    def p(verified: bool, age: int | None) -> Principal:
        return Principal(
            provider="fake",
            subject="s",
            org_external_id="o",
            second_factor_verified=verified,
            second_factor_age_minutes=age,
        )

    assert recent_step_up(p(True, 0), 10)
    assert recent_step_up(p(True, 10), 10)
    assert not recent_step_up(p(True, 11), 10)
    assert not recent_step_up(p(True, None), 10)
    assert not recent_step_up(p(True, -1), 10)
    assert not recent_step_up(p(False, 0), 10)


@pytest.mark.parametrize("value", [None, "", "   "])
async def test_ac2_unconfigured_staff_org_closes_ops(
    client: httpx.AsyncClient,
    make_person: PersonFactory,
    monkeypatch: pytest.MonkeyPatch,
    value: str | None,
) -> None:
    org = f"org_staff_{uuid.uuid4().hex[:10]}"
    monkeypatch.setenv("OPS_STAFF_ORG_ID", org)
    get_settings.cache_clear()
    operator = await make_person(OperatorRole.OPERATOR)
    assert (await client.get(ME, headers=operator.headers(org))).status_code == 200
    if value is None:
        monkeypatch.delenv("OPS_STAFF_ORG_ID")
    else:
        monkeypatch.setenv("OPS_STAFF_ORG_ID", value)
    get_settings.cache_clear()
    try:
        for headers in (operator.headers(org), operator.headers(org, mfa=False)):
            assert_code(await client.get(ME, headers=headers), 403, "operator_only")
        # A blank org in the token can't match a blank setting either.
        r = await client.get(ME, headers={"Authorization": f"Bearer fake: :{operator.subject}:mfa"})
        assert r.status_code in (401, 403)
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
