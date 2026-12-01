"""Request rate limits on auth-sensitive and webhook endpoints (ADR 0066)."""

from __future__ import annotations

import uuid

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_current_user, get_integration_service
from app.api.ratelimits import enforce, get_request_rate_limiter
from app.clients.ratelimit.base import RateDecision, RateLimiterUnavailableError
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.core.config import get_settings
from app.core.constants import Role
from app.core.exceptions import TooManyRequestsError
from app.core.permissions import permissions_for
from app.schemas.auth import CurrentUser


class DownLimiter:
    async def hit(self, key: str, *, limit: int, window_s: int) -> RateDecision:
        raise RateLimiterUnavailableError("down")


@pytest.fixture
def limits_on(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "http_rate_limits", True)
    monkeypatch.setattr(settings, "auth_failures_per_minute", 3)
    monkeypatch.setattr(settings, "webhook_requests_per_minute", 2)
    monkeypatch.setattr(settings, "sensitive_actions_per_hour", 2)


@pytest.fixture
def limiter(app: FastAPI) -> MemoryRateLimiter:
    memory = MemoryRateLimiter()
    app.dependency_overrides[get_request_rate_limiter] = lambda: memory
    return memory


@pytest.mark.usefixtures("limits_on")
async def test_bad_tokens_are_401_then_429_with_retry_after(
    client: httpx.AsyncClient, limiter: MemoryRateLimiter
) -> None:
    statuses = []
    for _ in range(5):
        r = await client.get("/api/v1/me", headers={"Authorization": "Bearer nonsense"})
        statuses.append(r.status_code)
    assert statuses == [401, 401, 401, 429, 429]
    assert int(r.headers["retry-after"]) >= 1
    assert r.json()["type"].endswith("/rate-limited")


@pytest.mark.usefixtures("limits_on")
async def test_missing_token_is_not_counted(
    client: httpx.AsyncClient, limiter: MemoryRateLimiter
) -> None:
    for _ in range(5):
        r = await client.get("/api/v1/me")
        assert r.status_code == 401


@pytest.mark.usefixtures("limits_on")
async def test_webhooks_are_limited_per_provider(
    client: httpx.AsyncClient, limiter: MemoryRateLimiter
) -> None:
    codes = [
        (await client.post("/api/v1/webhooks/clerk", content=b"{}")).status_code for _ in range(3)
    ]
    assert codes[:2] != [429, 429]
    assert codes[2] == 429
    # Another provider has its own budget.
    other = await client.post("/api/v1/webhooks/composio", content=b"{}")
    assert other.status_code != 429


@pytest.mark.usefixtures("limits_on")
async def test_webhooks_fail_open_when_the_counter_store_is_down(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    app.dependency_overrides[get_request_rate_limiter] = DownLimiter
    for _ in range(4):
        r = await client.post("/api/v1/webhooks/clerk", content=b"{}")
        assert r.status_code != 429


def _owner() -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=Role.OWNER,
        email="owner@example.test",
        permissions=permissions_for(Role.OWNER),
    )


class StubIntegrations:
    async def disconnect(self, provider: object) -> None:
        return None


@pytest.mark.usefixtures("limits_on")
async def test_sensitive_actions_are_limited_per_user(
    app: FastAPI, client: httpx.AsyncClient, limiter: MemoryRateLimiter
) -> None:
    owner = _owner()
    app.dependency_overrides[get_current_user] = lambda: owner
    app.dependency_overrides[get_integration_service] = StubIntegrations
    codes = [(await client.delete("/api/v1/integrations/gmail")).status_code for _ in range(3)]
    assert codes == [204, 204, 429]


@pytest.mark.usefixtures("limits_on")
async def test_sensitive_actions_fail_closed_when_the_store_is_down(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    app.dependency_overrides[get_current_user] = _owner
    app.dependency_overrides[get_integration_service] = StubIntegrations
    app.dependency_overrides[get_request_rate_limiter] = DownLimiter
    r = await client.delete("/api/v1/integrations/gmail")
    assert r.status_code == 429


async def test_limits_can_be_switched_off() -> None:
    # The hermetic suite runs with HTTP_RATE_LIMITS=false.
    assert get_settings().http_rate_limits is False
    for _ in range(10):
        await enforce(DownLimiter(), "k", limit=1, window_s=60, fail_open=False)


@pytest.mark.usefixtures("limits_on")
async def test_enforce_raises_with_retry_after() -> None:
    memory = MemoryRateLimiter()
    await enforce(memory, "k", limit=1, window_s=60, fail_open=False)
    with pytest.raises(TooManyRequestsError) as err:
        await enforce(memory, "k", limit=1, window_s=60, fail_open=False)
    assert 1 <= err.value.retry_after_s <= 60
    assert err.value.http_status == 429
