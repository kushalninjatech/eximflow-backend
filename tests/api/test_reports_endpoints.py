"""Report endpoints without a database (dependency overrides): parameters reach the service as
given, bounds are checked before it, responses aren't cached, auth is required."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_current_user, get_report_service
from app.core.constants import Role
from app.core.exceptions import ValidationFailedError
from app.core.permissions import permissions_for
from app.core.report_constants import ReportKey
from app.schemas.auth import CurrentUser
from app.schemas.report import ReportCatalogue, ReportData, ReportTotalsRead

USER = CurrentUser(
    user_id=uuid.uuid4(),
    tenant_id=uuid.uuid4(),
    membership_id=uuid.uuid4(),
    role=Role.VIEWER,
    email="viewer@example.test",
    permissions=permissions_for(Role.VIEWER),
)


class StubReports:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def catalogue(self) -> ReportCatalogue:
        return ReportCatalogue(items=[], base_currency="INR", time_zone="Asia/Kolkata")

    async def data(self, key: str, **kw: Any) -> ReportData:
        self.calls.append({"key": key, **kw})
        if kw.get("filters") == "bad":
            raise ValidationFailedError(
                "Filters must be a JSON object.", details={"code": "not_json"}
            )
        return ReportData(
            key=ReportKey.ORDER_BOOK,
            title="Order book",
            as_of=date(2026, 12, 1),
            time_zone="Asia/Kolkata",
            generated_at=datetime(2026, 12, 1, tzinfo=UTC),
            base_currency="INR",
            filters={},
            group_by=None,
            sort="latest_ship_date",
            columns=[],
            costs_visible=False,
            amounts_visible=False,
            rows=[],
            groups=[],
            totals=ReportTotalsRead(count=0, values={}),
            rates=[],
            missing_rates=[],
            notes=[],
        )


@pytest.fixture
def stub(app: FastAPI) -> Iterator[StubReports]:
    reports = StubReports()
    app.dependency_overrides[get_current_user] = lambda: USER
    app.dependency_overrides[get_report_service] = lambda: reports
    yield reports
    app.dependency_overrides.clear()


async def test_catalogue(client: httpx.AsyncClient, stub: StubReports) -> None:
    r = await client.get("/api/v1/reports")
    assert r.status_code == 200
    assert r.json()["time_zone"] == "Asia/Kolkata"


async def test_parameters_reach_the_service(client: httpx.AsyncClient, stub: StubReports) -> None:
    r = await client.get(
        "/api/v1/reports/order-book",
        params={
            "filters": '{"currency": "USD"}',
            "group_by": "customer",
            "sort": "-balance_value",
            "cursor": "abc",
            "limit": "25",
        },
    )
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    assert stub.calls == [
        {
            "key": "order-book",
            "filters": '{"currency": "USD"}',
            "group_by": "customer",
            "sort": "-balance_value",
            "cursor": "abc",
            "limit": 25,
            "groups_only": False,
        }
    ]


@pytest.mark.parametrize(
    "params",
    [
        {"limit": "0"},
        {"limit": "201"},
        {"group_by": "Customer"},
        {"sort": "--x"},
        {"sort": "drop table"},
        {"filters": "x" * 8001},
    ],
)
async def test_bounds_are_checked_first(
    client: httpx.AsyncClient, stub: StubReports, params: dict[str, str]
) -> None:
    r = await client.get("/api/v1/reports/order-book", params=params)
    assert r.status_code == 422
    assert stub.calls == []


async def test_bad_keys_and_service_errors(client: httpx.AsyncClient, stub: StubReports) -> None:
    assert (await client.get("/api/v1/reports/ORDER_BOOK")).status_code == 422
    r = await client.get("/api/v1/reports/order-book", params={"filters": "bad"})
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "not_json"


async def test_auth_is_required(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/v1/reports")).status_code == 401
    assert (await client.get("/api/v1/reports/order-book")).status_code == 401
