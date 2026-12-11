"""Shipment and view endpoints without a database: query parsing, If-Match handling and
permissions, with the services replaced by fakes."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_current_user, get_shipment_service, get_view_service
from app.core.constants import Role
from app.core.permissions import permissions_for
from app.core.shipment_constants import ShipmentGroupBy
from app.schemas.auth import CurrentUser
from app.schemas.shipment import ShipmentFilters, ShipmentList, ShipmentMap

SID = uuid.UUID("01936f1e-0000-7000-8000-000000000001")


class FakeShipments:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    async def list(self, filters: ShipmentFilters, **kw: Any) -> ShipmentList:
        self.calls.append(("list", (filters, kw)))
        return ShipmentList(items=[])

    async def map(self) -> ShipmentMap:
        return ShipmentMap(lanes=[], unplaced_count=0)

    async def update(self, shipment_id: uuid.UUID, body: Any, **kw: Any) -> Any:
        self.calls.append(("update", kw))
        raise RuntimeError("stop here")

    async def transition(self, shipment_id: uuid.UUID, body: Any, **kw: Any) -> Any:
        self.calls.append(("transition", kw))
        raise RuntimeError("stop here")


def user(role: Role) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        email="x@example.test",
        permissions=permissions_for(role),
    )


@pytest.fixture
def fake(app: FastAPI) -> FakeShipments:
    service = FakeShipments()
    app.dependency_overrides[get_shipment_service] = lambda: service
    app.dependency_overrides[get_current_user] = lambda: user(Role.OPS)
    return service


async def test_list_parses_repeated_filters(client: httpx.AsyncClient, fake: FakeShipments) -> None:
    r = await client.get(
        "/api/v1/shipments",
        params=[
            ("phase", "pre_shipment"),
            ("phase", "in_transit"),
            ("ops", "booked"),
            ("documents", "approved"),
            ("money", "partly_paid"),
            ("money", "paid"),
            ("regulatory", "filed"),
            ("risk", "watch"),
            ("cargo", "agri"),
            ("trade_direction", "import"),
            ("q", " EXP "),
            ("group_by", "risk"),
            ("show_empty", "true"),
            ("limit", "5"),
        ],
    )
    assert r.status_code == 200, r.text
    filters, kw = fake.calls[0][1]
    assert [s.value for s in filters.phase] == ["pre_shipment", "in_transit"]
    assert [s.value for s in filters.ops] == ["booked"]
    assert [s.value for s in filters.documents] == ["approved"]
    assert [s.value for s in filters.money] == ["partly_paid", "paid"]
    assert [s.value for s in filters.regulatory] == ["filed"]
    assert [x.value for x in filters.risk] == ["watch"]
    assert filters.cargo.value == "agri"
    assert filters.trade_direction.value == "import"
    assert filters.q == "EXP"
    assert kw == {
        "group_by": ShipmentGroupBy.RISK,
        "show_empty": True,
        "cursor": None,
        "limit": 5,
    }


@pytest.mark.parametrize(
    "params",
    [
        {"limit": "0"},
        {"limit": "500"},
        {"group_by": "colour"},
        {"group_by": "stage"},
        {"q": "x" * 101},
        {"stage": "docs", "phase": "docks"},
        {"ops": "at_sea"},
        {"money": "realized"},
    ],
)
async def test_list_rejects_bad_query(
    client: httpx.AsyncClient, fake: FakeShipments, params: dict[str, str]
) -> None:
    assert (await client.get("/api/v1/shipments", params=params)).status_code == 422


async def test_malformed_if_match_is_412_before_the_service_runs(
    client: httpx.AsyncClient, fake: FakeShipments
) -> None:
    r = await client.post(
        f"/api/v1/shipments/{SID}/transitions",
        json={"track": "shipment", "to": "on_hold", "reason": "x"},
        headers={"If-Match": "v1"},
    )
    assert r.status_code == 412
    assert fake.calls == []


async def test_patch_without_if_match_is_428(
    client: httpx.AsyncClient, fake: FakeShipments
) -> None:
    r = await client.patch(f"/api/v1/shipments/{SID}", json={"notes": "x"})
    assert r.status_code == 428
    assert fake.calls == []


async def test_viewer_is_refused_writes(client: httpx.AsyncClient, app: FastAPI) -> None:
    app.dependency_overrides[get_shipment_service] = FakeShipments
    app.dependency_overrides[get_current_user] = lambda: user(Role.VIEWER)
    assert (await client.get("/api/v1/shipments/map")).status_code == 200
    r = await client.post(
        f"/api/v1/shipments/{SID}/transitions",
        json={"track": "shipment", "to": "on_hold", "reason": "x"},
    )
    assert r.status_code == 403


async def test_team_view_default_needs_settings_permission(
    client: httpx.AsyncClient, app: FastAPI
) -> None:
    app.dependency_overrides[get_view_service] = object
    app.dependency_overrides[get_current_user] = lambda: user(Role.OPS)
    r = await client.put("/api/v1/view-preferences/shipments/team", json={"layout": "board"})
    assert r.status_code == 403


async def test_unauthenticated_is_401(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/v1/shipments")).status_code == 401
    assert (await client.get("/api/v1/me/view-preferences/shipments")).status_code == 401


# ---------------------------------------------------------------- entity_id (#1009)


async def test_openapi_exposes_entity_id_on_read_detail_and_row(client: httpx.AsyncClient) -> None:
    schemas = (await client.get("/openapi.json")).json()["components"]["schemas"]
    for name in ("ShipmentRead", "ShipmentDetail", "ShipmentRow"):
        prop = schemas[name]["properties"]["entity_id"]
        assert {"type": "string", "format": "uuid"} in prop["anyOf"], name
        assert {"type": "null"} in prop["anyOf"], name
    assert "entity_id" not in schemas["ShipmentUpdate"]["properties"]


async def test_openapi_exposes_origin_country_on_the_row(client: httpx.AsyncClient) -> None:
    schemas = (await client.get("/openapi.json")).json()["components"]["schemas"]
    prop = schemas["ShipmentRow"]["properties"]["origin_country"]
    assert {"type": "string"} in prop["anyOf"]
    assert {"type": "null"} in prop["anyOf"]


def test_read_and_row_declare_entity_id_as_optional_uuid() -> None:
    from app.schemas.shipment import ShipmentDetail, ShipmentRead, ShipmentRow

    for model in (ShipmentRead, ShipmentDetail, ShipmentRow):
        field = model.model_fields["entity_id"]
        assert field.annotation == uuid.UUID | None, model
        assert field.default is None, model


async def test_patch_with_entity_id_is_refused_and_never_reaches_the_service(
    client: httpx.AsyncClient, fake: FakeShipments
) -> None:
    r = await client.patch(
        f"/api/v1/shipments/{SID}",
        json={"entity_id": str(uuid.uuid4())},
        headers={"If-Match": '"1"'},
    )
    assert r.status_code == 422, r.text
    assert fake.calls == []
