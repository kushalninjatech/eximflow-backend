"""Buying and stock endpoints without a database (ADRs 0139-0141): services and auth replaced via
dependency overrides. Filters reach the services, the role matrix holds, If-Match is parsed and
bad input never reaches a service."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import (
    get_current_user,
    get_goods_receipt_service,
    get_purchasing_settings_service,
    get_stock_service,
    get_vendor_bill_service,
)
from app.core.buying_constants import (
    GoodsReceiptStatus,
    LotStatus,
    MatchStatus,
    StockGroupBy,
    VendorBillStatus,
)
from app.core.constants import Role
from app.core.exceptions import NotFoundError
from app.core.permissions import permissions_for
from app.schemas.auth import CurrentUser
from app.schemas.pagination import Page

API = "/api/v1"
ID = uuid.UUID(int=42)


def user(role: Role) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        email="someone@example.test",
        permissions=permissions_for(role),
    )


LISTS = frozenset({"list", "list_lots", "stock"})


class Fake:
    """Records every call: lists answer an empty page, anything else 404 (so a test sees that
    the request passed auth and validation, and with which arguments)."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def __getattr__(self, name: str) -> Any:
        async def call(*args: Any, **kw: Any) -> Any:
            self.calls.append((name, args, kw))
            if name in LISTS:
                return Page(items=[], next_cursor=None)
            raise NotFoundError("stub")

        return call


@pytest.fixture
def fake(app: FastAPI) -> Fake:
    service = Fake()
    for dep in (
        get_goods_receipt_service,
        get_stock_service,
        get_vendor_bill_service,
        get_purchasing_settings_service,
    ):
        app.dependency_overrides[dep] = lambda: service
    return service


def as_role(app: FastAPI, role: Role) -> None:
    app.dependency_overrides[get_current_user] = lambda: user(role)


async def test_receipt_list_filters_reach_the_service(
    app: FastAPI, client: httpx.AsyncClient, fake: Fake
) -> None:
    as_role(app, Role.VIEWER)
    r = await client.get(
        f"{API}/goods-receipts",
        params=[
            ("purchase_order_id", str(ID)),
            ("status", "posted"),
            ("status", "reversed"),
            ("q", "GRN"),
            ("limit", "7"),
        ],
    )
    assert r.status_code == 200, r.text
    name, _, kw = fake.calls[0]
    assert name == "list"
    assert kw["purchase_order_id"] == ID
    assert kw["statuses"] == [GoodsReceiptStatus.POSTED, GoodsReceiptStatus.REVERSED]
    assert (kw["q"], kw["limit"]) == ("GRN", 7)


async def test_stock_and_lot_filters_reach_the_service(
    app: FastAPI, client: httpx.AsyncClient, fake: Fake
) -> None:
    as_role(app, Role.VIEWER)
    r = await client.get(
        f"{API}/stock",
        params={"group_by": "lot", "expiring_within_days": "30", "include_empty": "true"},
    )
    assert r.status_code == 200, r.text
    name, _, kw = fake.calls[-1]
    assert name == "stock"
    assert (kw["group_by"], kw["expiring_within_days"], kw["include_empty"]) == (
        StockGroupBy.LOT,
        30,
        True,
    )
    r = await client.get(f"{API}/lots", params={"status": "on_hold", "with_stock": "true"})
    assert r.status_code == 200
    name, _, kw = fake.calls[-1]
    assert (name, kw["statuses"], kw["with_stock"]) == ("list_lots", [LotStatus.ON_HOLD], True)


async def test_fefo_query_is_validated_and_exact(
    app: FastAPI, client: httpx.AsyncClient, fake: Fake
) -> None:
    as_role(app, Role.OPS)
    url = f"{API}/stock/fefo-suggestion"
    for params in (
        {"product_id": str(ID), "quantity": "0"},
        {"product_id": str(ID), "quantity": "1.00001"},
        {"product_id": "nope", "quantity": "1"},
        {"quantity": "1"},
    ):
        assert (await client.get(url, params=params)).status_code == 422, params
    assert fake.calls == []
    await client.get(url, params={"product_id": str(ID), "quantity": "12.5", "unit": "xbg"})
    name, _, kw = fake.calls[0]
    assert (name, kw["quantity"], kw["unit"]) == ("fefo", Decimal("12.5"), "XBG")


async def test_bill_filters_and_archived_needs_admins(
    app: FastAPI, client: httpx.AsyncClient, fake: Fake
) -> None:
    as_role(app, Role.FINANCE)
    r = await client.get(
        f"{API}/vendor-bills",
        params=[("status", "approved"), ("match_status", "mismatch"), ("due_by", "2027-01-31")],
    )
    assert r.status_code == 200, r.text
    _, _, kw = fake.calls[0]
    assert kw["statuses"] == [VendorBillStatus.APPROVED]
    assert kw["match_statuses"] == [MatchStatus.MISMATCH]
    assert str(kw["due_by"]) == "2027-01-31"
    assert (
        await client.get(f"{API}/vendor-bills", params={"include_archived": "true"})
    ).status_code == 403
    as_role(app, Role.ADMIN)
    assert (
        await client.get(f"{API}/vendor-bills", params={"include_archived": "true"})
    ).status_code == 200


@pytest.mark.parametrize(
    ("role", "read", "write", "bills_write", "settings_write"),
    [
        (Role.OWNER, 200, True, True, True),
        (Role.ADMIN, 200, True, False, True),
        (Role.OPS, 200, True, False, False),
        (Role.PURCHASING, 200, True, False, False),
        (Role.FINANCE, 200, False, True, False),
        (Role.VIEWER, 200, False, False, False),
    ],
)
async def test_role_matrix(
    app: FastAPI,
    client: httpx.AsyncClient,
    fake: Fake,
    role: Role,
    read: int,
    write: bool,
    bills_write: bool,
    settings_write: bool,
) -> None:
    as_role(app, role)
    assert (await client.get(f"{API}/goods-receipts")).status_code == read
    assert (await client.get(f"{API}/stock")).status_code == read
    reverse = await client.post(f"{API}/goods-receipts/{ID}/reverse", json={"reason": "x"})
    assert (reverse.status_code == 403) is not write
    release = await client.delete(f"{API}/lots/{ID}/allocations/{ID}")
    assert (release.status_code == 403) is not write
    match = await client.post(f"{API}/vendor-bills/{ID}/match")
    assert (match.status_code == 403) is not bills_write
    settings = await client.put(
        f"{API}/settings/purchasing",
        json={
            "quantity_tolerance_pct": "0",
            "price_tolerance_pct": "0",
            "amount_tolerance_pct": "0",
            "over_receipt_pct": "0",
            "default_match_type": "three_way",
            "expiry_alert_days": 30,
        },
    )
    assert (settings.status_code == 403) is not settings_write


async def test_if_match_is_parsed_before_the_service(
    app: FastAPI, client: httpx.AsyncClient, fake: Fake
) -> None:
    as_role(app, Role.OPS)
    r = await client.post(
        f"{API}/lots/{ID}/allocations",
        json={"sales_order_line_id": str(ID), "quantity": "1"},
        headers={"If-Match": 'W/"3"'},
    )
    assert r.status_code == 404
    name, args, kw = fake.calls[-1]
    assert (name, args[0], kw["expected_version"]) == ("allocate", ID, 3)
    bad = await client.post(
        f"{API}/lots/{ID}/allocations",
        json={"sales_order_line_id": str(ID), "quantity": "1"},
        headers={"If-Match": "garbage"},
    )
    assert bad.status_code in (400, 412, 428)
    r = await client.patch(f"{API}/lots/{ID}", json={"notes": "x"})
    assert r.status_code == 428
    r = await client.delete(f"{API}/lots/{ID}/allocations/{ID}", params={"reason": "x"})
    _, _, kw = fake.calls[-1]
    assert (kw["reason"], kw["expected_version"]) == ("x", None)


async def test_bad_bodies_never_reach_a_service(
    app: FastAPI, client: httpx.AsyncClient, fake: Fake
) -> None:
    as_role(app, Role.OWNER)
    # (Creates also need the idempotency store, a database: covered by the integration tests.)
    cases = [
        ("patch", f"{API}/lots/{ID}", {"status": "reversed"}),
        ("post", f"{API}/lots/{ID}/allocations", {"quantity": "1"}),
        (
            "post",
            f"{API}/lots/{ID}/movements",
            {"kind": "teleport", "quantity": "1", "reason": "x"},
        ),
        ("post", f"{API}/lots/{ID}/movements", {"kind": "issue", "quantity": 1.5, "reason": "x"}),
        ("post", f"{API}/vendor-bills/{ID}/transitions", {"to": "paid"}),
        ("post", f"{API}/goods-receipts/{ID}/reverse", {}),
        ("patch", f"{API}/goods-receipts/{ID}", {}),
    ]
    for method, url, body in cases:
        r = await getattr(client, method)(url, json=body, headers={"If-Match": 'W/"1"'})
        assert r.status_code == 422, (url, r.text)
    assert fake.calls == []
