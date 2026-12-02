"""The checks an API key passes after it is recognised (ADR 0146): public operation, scope, IP
allow-list, rate limit — in that order, each with its own outcome for the request log."""

from __future__ import annotations

import uuid

from app.clients.ratelimit.fake import MemoryRateLimiter
from app.core.access_policy import AccessPolicy, FieldClass, SensitiveResource
from app.core.constants import Role
from app.core.exceptions import PermissionDeniedError, TooManyRequestsError
from app.core.permissions import Permission
from app.core.platform_constants import ApiKeyOutcome, ApiScope
from app.db.session import SessionFactory
from app.models.platform_access import ApiKey
from app.services.api_key_auth import (
    ApiKeyAuthenticator,
    KeyRequest,
    RateSettings,
    key_policy,
    key_scopes,
)


def _key(**kw: object) -> ApiKey:
    values: dict[str, object] = {
        "id": uuid.uuid4(),
        "key_id": "abcdefghijklmnop",
        "scopes": ["shipments:read"],
        "ip_allowlist": [],
        "rate_limit_per_minute": None,
    }
    values.update(kw)
    return ApiKey(**values)


def _request(operation: str | None, ip: str = "203.0.113.9") -> KeyRequest:
    return KeyRequest(method="GET", path="/x", operation=operation, ip=ip, request_id="r1")


def _auth(*, enabled: bool = False, per_minute: int = 300) -> ApiKeyAuthenticator:
    return ApiKeyAuthenticator(
        SessionFactory,
        MemoryRateLimiter(),
        RateSettings(enabled=enabled, default_per_minute=per_minute),
    )


async def test_allowed_when_public_scoped_and_from_an_allowed_address() -> None:
    key = _key(ip_allowlist=["203.0.113.0/24"])
    outcome, error = await _auth()._check(key, key_scopes(key), _request("list_shipments"))
    assert (outcome, error) == (ApiKeyOutcome.ALLOWED, None)


async def test_non_public_operations_are_refused_first() -> None:
    key = _key(scopes=list(s.value for s in ApiScope), ip_allowlist=["198.51.100.0/24"])
    outcome, error = await _auth()._check(key, key_scopes(key), _request("create_api_key"))
    assert outcome is ApiKeyOutcome.ROUTE_NOT_PUBLIC
    assert isinstance(error, PermissionDeniedError)
    assert error.details == {"code": "api_key_route_not_public"}
    outcome, _ = await _auth()._check(key, key_scopes(key), _request(None))
    assert outcome is ApiKeyOutcome.ROUTE_NOT_PUBLIC


async def test_a_missing_scope_names_the_scope() -> None:
    key = _key()
    outcome, error = await _auth()._check(key, key_scopes(key), _request("create_shipment"))
    assert outcome is ApiKeyOutcome.SCOPE_MISSING
    assert isinstance(error, PermissionDeniedError)
    assert error.details == {"code": "api_key_scope_missing", "scope": "shipments:write"}


async def test_addresses_outside_the_allow_list_are_refused() -> None:
    key = _key(ip_allowlist=["198.51.100.0/24"])
    outcome, error = await _auth()._check(key, key_scopes(key), _request("list_shipments"))
    assert outcome is ApiKeyOutcome.IP_DENIED
    assert isinstance(error, PermissionDeniedError)


async def test_the_rate_limit_is_per_key_and_uses_the_keys_own_limit() -> None:
    auth = _auth(enabled=True, per_minute=100)
    key = _key(rate_limit_per_minute=2)
    for _ in range(2):
        assert (await auth._check(key, key_scopes(key), _request("list_shipments")))[1] is None
    outcome, error = await auth._check(key, key_scopes(key), _request("list_shipments"))
    assert outcome is ApiKeyOutcome.RATE_LIMITED
    assert isinstance(error, TooManyRequestsError)
    assert error.retry_after_s >= 1
    other = _key(key_id="qrstuvwxyz234567")
    assert (await auth._check(other, key_scopes(other), _request("list_shipments")))[1] is None


async def test_rate_limits_off_never_refuse() -> None:
    auth = _auth(enabled=False)
    key = _key(rate_limit_per_minute=1)
    for _ in range(5):
        assert (await auth._check(key, key_scopes(key), _request("list_shipments")))[1] is None


def test_unknown_stored_scopes_are_ignored() -> None:
    assert key_scopes(_key(scopes=["shipments:read", "rockets:launch"])) == {
        ApiScope.SHIPMENTS_READ
    }


def test_a_key_narrows_permissions_but_not_how_its_member_sees_fields() -> None:
    member = AccessPolicy.for_role(Role.OPERATIONS)
    policy = key_policy(member, frozenset({ApiScope.SHIPMENTS_READ}))
    assert Permission.TRADE_WRITE not in policy.permissions
    assert Permission.TRADE_READ in policy.permissions
    # Operations sees costs; a read-only key of theirs still does (field policy is the member's).
    assert policy.sees(FieldClass.COST, SensitiveResource.QUOTATION)
    viewer = key_policy(AccessPolicy.for_role(Role.VIEWER), frozenset(ApiScope))
    assert not viewer.sees(FieldClass.COST, SensitiveResource.QUOTATION)
    assert Permission.TRADE_WRITE not in viewer.permissions
