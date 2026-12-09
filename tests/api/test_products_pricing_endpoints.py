"""Products-and-pricing routes without a database (ADRs 0081-0083): exact paths in the contract,
closed to anonymous callers, permissions per role, If-Match handling and argument passing, with
services replaced through dependency overrides."""

from __future__ import annotations

import re
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import (
    get_current_user,
    get_price_history_service,
    get_price_list_service,
    get_product_catalog_service,
    get_product_service,
)
from app.core.constants import Role
from app.core.permissions import permissions_for
from app.schemas.auth import CurrentUser
from tests.openapi_spec import openapi_spec

ID = str(uuid.uuid4())
ROUTES = [
    ("POST", "/api/v1/products/{product_id}/duplicate"),
    ("GET", "/api/v1/products/{product_id}/classifications"),
    ("GET", "/api/v1/products/{product_id}/classifications/{country}"),
    ("PUT", "/api/v1/products/{product_id}/classifications/{country}"),
    ("GET", "/api/v1/products/{product_id}/units"),
    ("PUT", "/api/v1/products/{product_id}/units"),
    ("GET", "/api/v1/products/{product_id}/packings"),
    ("POST", "/api/v1/products/{product_id}/packings"),
    ("GET", "/api/v1/products/{product_id}/packings/{packing_id}"),
    ("PATCH", "/api/v1/products/{product_id}/packings/{packing_id}"),
    ("DELETE", "/api/v1/products/{product_id}/packings/{packing_id}"),
    ("GET", "/api/v1/products/{product_id}/price-history"),
    ("GET", "/api/v1/price-lists"),
    ("POST", "/api/v1/price-lists"),
    ("GET", "/api/v1/price-lists/lookup"),
    ("GET", "/api/v1/price-lists/{price_list_id}"),
    ("PATCH", "/api/v1/price-lists/{price_list_id}"),
    ("DELETE", "/api/v1/price-lists/{price_list_id}"),
    ("POST", "/api/v1/price-lists/{price_list_id}/restore"),
    ("PUT", "/api/v1/price-lists/{price_list_id}/lines"),
    ("POST", "/api/v1/price-lists/{price_list_id}/bulk-update"),
    ("POST", "/api/v1/price-lists/{price_list_id}/clone"),
]
_PARAM = re.compile(r"\{[a-z_]+\}")


def _concrete(path: str) -> str:
    return _PARAM.sub(lambda m: "IN" if m.group(0) == "{country}" else ID, path)


def user(role: Role) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        email="someone@example.test",
        permissions=permissions_for(role),
    )


class Recorder:
    """Any service: records the call and returns what the test set."""

    def __init__(self, result: Any = None) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self.result = result

    def __getattr__(self, name: str) -> Any:
        async def call(*args: Any, **kwargs: Any) -> Any:
            self.calls.append((name, args, kwargs))
            return self.result

        return call


@pytest.mark.parametrize(("method", "path"), ROUTES)
async def test_anonymous_callers_get_401(client: httpx.AsyncClient, method: str, path: str) -> None:
    r = await client.request(method, _concrete(path))
    assert r.status_code == 401, r.text


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_routes_are_in_the_contract(app: FastAPI, method: str, path: str) -> None:
    spec = openapi_spec()
    operation = spec["paths"][path][method.lower()]
    assert operation["summary"]
    assert len(operation["tags"]) == 1
    assert operation["x-screens"]


def test_tariff_search_is_public_reference_data(app: FastAPI) -> None:
    operation = openapi_spec()["paths"]["/api/v1/reference/tariff/{country}"]["get"]
    assert operation["x-screens"] == ["PRD-05"]
    assert "security" not in operation


WRITES = [
    ("POST", "/api/v1/products/{product_id}/duplicate", {"sku": "X-1"}),
    ("PUT", "/api/v1/products/{product_id}/classifications/{country}", {"export_code": "29141100"}),
    ("PUT", "/api/v1/products/{product_id}/units", {"conversions": []}),
    ("POST", "/api/v1/products/{product_id}/packings", {"name": "Drum", "package_type": "DR", "quantity_per_package": "160"}),
    ("POST", "/api/v1/price-lists", {"name": "x", "currency": "USD"}),
    ("PUT", "/api/v1/price-lists/{price_list_id}/lines", {"lines": []}),
    ("POST", "/api/v1/price-lists/{price_list_id}/clone", {"name": "x"}),
]  # fmt: skip


@pytest.mark.parametrize(("method", "path", "body"), WRITES)
@pytest.mark.parametrize("role", [Role.VIEWER, Role.FINANCE])
async def test_read_only_roles_cannot_write(
    client: httpx.AsyncClient,
    app: FastAPI,
    method: str,
    path: str,
    body: dict[str, Any],
    role: Role,
) -> None:
    never = Recorder()
    app.dependency_overrides[get_current_user] = lambda: user(role)
    for dep in (get_product_service, get_product_catalog_service, get_price_list_service):
        app.dependency_overrides[dep] = lambda: never
    r = await client.request(method, _concrete(path), json=body, headers={"If-Match": 'W/"1"'})
    assert r.status_code == 403, r.text
    assert never.calls == []


async def test_units_put_without_if_match_is_428(client: httpx.AsyncClient, app: FastAPI) -> None:
    never = Recorder()
    app.dependency_overrides[get_current_user] = lambda: user(Role.SALES)
    app.dependency_overrides[get_product_catalog_service] = lambda: never
    r = await client.put(f"/api/v1/products/{ID}/units", json={"conversions": []})
    assert r.status_code == 428
    assert never.calls == []


async def test_bulk_update_passes_no_version_for_a_preview(
    client: httpx.AsyncClient, app: FastAPI
) -> None:
    from app.schemas.price_list import BulkUpdateResult

    service = Recorder()
    app.dependency_overrides[get_current_user] = lambda: user(Role.SALES)
    app.dependency_overrides[get_price_list_service] = lambda: service
    service.result = BulkUpdateResult.model_validate(
        {
            "applied": False,
            "changes": [],
            "price_list": {
                "id": ID, "ref": "PRL-0001", "name": "x", "status": "draft",
                "status_label": "Draft", "currency": "USD", "incoterm": None,
                "incoterm_place": None, "valid_from": None, "valid_to": None, "buyers": [],
                "countries": [], "notes": None, "cloned_from_id": None, "line_count": 0,
                "version": 4, "created_at": "2026-12-01T00:00:00Z",
                "updated_at": "2026-12-01T00:00:00Z",
            },
        }
    )  # fmt: skip
    r = await client.post(
        f"/api/v1/price-lists/{ID}/bulk-update",
        json={"method": "percent", "value": "5", "preview": True},
    )
    assert r.status_code == 200, r.text
    assert r.headers["etag"] == 'W/"4"'
    ((name, _, kwargs),) = service.calls
    assert (name, kwargs["expected_version"]) == ("bulk_update", None)


async def test_lookup_parses_the_query(client: httpx.AsyncClient, app: FastAPI) -> None:
    from app.schemas.price_list import PriceLookupRead

    service = Recorder(
        PriceLookupRead(
            product_id=uuid.UUID(ID), buyer_id=None, date=date(2026, 6, 1), quantity=None,
            unit="KGM", currency=None, incoterm=None, packing_id=None, found=False, match=None,
            explanation="none", candidates=[],
        )
    )  # fmt: skip
    app.dependency_overrides[get_current_user] = lambda: user(Role.VIEWER)
    app.dependency_overrides[get_price_list_service] = lambda: service
    r = await client.get(
        "/api/v1/price-lists/lookup",
        params={"product": ID, "date": "2026-06-01", "qty": "12.5", "unit": "tne", "currency": "usd", "incoterm": "FOB"},
    )  # fmt: skip
    assert r.status_code == 200, r.text
    ((_, (query,), _),) = service.calls
    assert (query.on, query.quantity, query.unit, query.currency, query.incoterm) == (
        date(2026, 6, 1), Decimal("12.5"), "TNE", "USD", "FOB",
    )  # fmt: skip
    for bad in (
        {"product": "nope"},
        {"product": ID, "qty": "0"},
        {"product": ID, "incoterm": "XXX"},
    ):
        assert (await client.get("/api/v1/price-lists/lookup", params=bad)).status_code == 422


async def test_price_history_needs_trade_read_and_passes_filters(
    client: httpx.AsyncClient, app: FastAPI
) -> None:
    from app.schemas.product_catalog import PriceHistoryPage

    service = Recorder(PriceHistoryPage(items=[], buyers=[]))
    app.dependency_overrides[get_price_history_service] = lambda: service
    app.dependency_overrides[get_current_user] = lambda: user(Role.FINANCE)
    r = await client.get(
        f"/api/v1/products/{ID}/price-history",
        params={"currency": "eur", "kind": "quotation", "include_drafts": "true", "limit": "5"},
    )
    assert r.status_code == 200, r.text
    ((_, _, kwargs),) = service.calls
    assert (kwargs["currency"], kwargs["kind"], kwargs["include_drafts"], kwargs["limit"]) == (
        "EUR", "quotation", True, 5,
    )  # fmt: skip


async def test_product_board_query_validation(client: httpx.AsyncClient, app: FastAPI) -> None:
    service = Recorder()
    app.dependency_overrides[get_current_user] = lambda: user(Role.SALES)
    app.dependency_overrides[get_product_service] = lambda: service
    for params in ({"group_by": "colour"}, {"hs_chapter": "2"}, {"origin_country": "IND"}):
        assert (await client.get("/api/v1/products", params=params)).status_code == 422
    r = await client.get("/api/v1/products", params={"group_by": "category", "cursor": "abc"})
    assert r.status_code == 400
    assert service.calls == []
