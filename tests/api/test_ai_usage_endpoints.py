"""AI usage endpoints (screen AI-14, ADR 0214) with a stub service: owners and admins only, the
CSV download's headers, request validation; and every AI-only endpoint answering 409
`allowance_exhausted` while its meter's `pause` allowance is used up."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_ai_feature_service, get_ai_usage_service, get_current_user
from app.core.ai_features import AIFeature
from app.core.ai_usage import AllowanceBehaviour
from app.core.constants import Role
from app.schemas.ai_usage import AIUsageRead, UsageExport
from tests.ai_switches import StubFeatures
from tests.api.test_ai_switch_endpoints import AI_ONLY, API, user

VIEW = AIUsageRead(
    period="2027-01",
    period_start=datetime(2027, 1, 1, tzinfo=UTC),
    period_end=datetime(2027, 2, 1, tzinfo=UTC),
    time_zone="UTC",
    current=True,
    meters=[],
    paused_features=[],
)


class StubUsage:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    async def overview(self, period: str | None = None) -> AIUsageRead:
        self.calls.append(("overview", period))
        return VIEW

    async def export(self, period: str | None = None, meter: str | None = None) -> UsageExport:
        self.calls.append(("export", (period, meter)))
        return UsageExport("ai-usage-2027-01.csv", "text/csv; charset=utf-8", b"meter\r\n", 0)

    async def set_behaviour(self, meter: str, behaviour: AllowanceBehaviour) -> AIUsageRead:
        self.calls.append(("behaviour", (meter, behaviour)))
        return VIEW


@pytest.fixture
def usage(app: FastAPI) -> StubUsage:
    stub = StubUsage()
    app.dependency_overrides[get_ai_usage_service] = lambda: stub
    return stub


def as_role(app: FastAPI, role: Role) -> None:
    app.dependency_overrides[get_current_user] = lambda: user(role)


async def test_owner_reads_usage_for_a_month(
    app: FastAPI, client: httpx.AsyncClient, usage: StubUsage
) -> None:
    as_role(app, Role.OWNER)
    r = await client.get(f"{API}/ai/usage?period=2027-01")
    assert r.status_code == 200, r.text
    assert r.json()["period"] == "2027-01"
    assert usage.calls == [("overview", "2027-01")]


async def test_export_is_a_csv_download(
    app: FastAPI, client: httpx.AsyncClient, usage: StubUsage
) -> None:
    as_role(app, Role.ADMIN)
    r = await client.get(f"{API}/ai/usage/export?meter=ai_drafts")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert r.headers["content-disposition"] == 'attachment; filename="ai-usage-2027-01.csv"'
    assert r.headers["x-content-type-options"] == "nosniff"
    assert usage.calls == [("export", (None, "ai_drafts"))]


async def test_behaviour_choice(app: FastAPI, client: httpx.AsyncClient, usage: StubUsage) -> None:
    as_role(app, Role.OWNER)
    r = await client.put(f"{API}/ai/usage/allowances/ai_drafts", json={"behaviour": "continue"})
    assert r.status_code == 200
    assert usage.calls == [("behaviour", ("ai_drafts", AllowanceBehaviour.CONTINUE))]


@pytest.mark.parametrize("role", [Role.VIEWER, Role.OPS, Role.SALES, Role.FINANCE, Role.PURCHASING])
async def test_other_roles_are_refused_before_the_service(
    app: FastAPI, client: httpx.AsyncClient, usage: StubUsage, role: Role
) -> None:
    as_role(app, role)
    assert (await client.get(f"{API}/ai/usage")).status_code == 403
    assert (await client.get(f"{API}/ai/usage/export")).status_code == 403
    r = await client.put(f"{API}/ai/usage/allowances/ai_drafts", json={"behaviour": "pause"})
    assert r.status_code == 403
    assert usage.calls == []


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/ai/usage?period=27-01", None),
        ("GET", "/ai/usage/export?meter=Bad-Meter", None),
        ("PUT", "/ai/usage/allowances/ai_drafts", {"behaviour": "sometimes"}),
        ("PUT", "/ai/usage/allowances/ai_drafts", {}),
        ("PUT", "/ai/usage/allowances/AI-DRAFTS", {"behaviour": "pause"}),
    ],
)
async def test_bad_requests_are_422(
    app: FastAPI,
    client: httpx.AsyncClient,
    usage: StubUsage,
    method: str,
    path: str,
    body: dict[str, Any] | None,
) -> None:
    as_role(app, Role.OWNER)
    r = await client.request(method, API + path, json=body)
    assert r.status_code == 422, r.text
    assert usage.calls == []


@pytest.mark.parametrize(("feature", "method", "path", "body"), AI_ONLY)
async def test_ai_only_endpoints_answer_allowance_exhausted(
    app: FastAPI,
    client: httpx.AsyncClient,
    feature: AIFeature,
    method: str,
    path: str,
    body: dict[str, Any] | None,
) -> None:
    app.dependency_overrides[get_current_user] = lambda: user(Role.OWNER)
    app.dependency_overrides[get_ai_feature_service] = lambda: StubFeatures(paused={feature})
    r = await client.request(method, API + path, json=body)
    assert r.status_code == 409, r.text
    assert r.json()["details"] == {
        "code": "ai_feature_disabled",
        "feature": feature.value,
        "reason": "allowance_exhausted",
    }
    assert "paused until next month" in r.json()["detail"]
