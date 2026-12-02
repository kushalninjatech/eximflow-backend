"""What the modules' opening-balance entry points refuse on their own (ADR 0114), whoever calls
them: taken numbers, amounts that don't fit, links that disagree, a realisation beyond what was
settled before or at its last stage, an LC drawn beyond its limit. Synthetic data."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest

from app.api.deps import _opening_kit, get_numbering_service
from app.core.constants import Role
from app.core.exceptions import AppError, ConflictError, NotFoundError, UnprocessableError
from app.core.integration_constants import ImportKind
from app.core.permissions import permissions_for
from app.core.rules_constants import LCStatus
from app.db.session import tenant_session
from app.schemas.auth import CurrentUser
from app.schemas.letter_of_credit import LCCreate, LCOpening
from app.schemas.orders import SalesOrderCreate, SalesOrderLineIn, SalesOrderOpening
from app.schemas.payments import InvoiceOpening, RealisationOpening
from app.services.imports.opening.kit import OpeningKit
from tests.integration.conftest import Workspace
from tests.integration.imports.opening import (
    invoice_row,
    master_data,
    order_rows,
    run,
    shipment_row,
)
from tests.integration.shipments.helpers import system_ctx


@asynccontextmanager
async def kit(ws: Workspace) -> AsyncIterator[OpeningKit]:
    ctx = system_ctx(ws)
    current = CurrentUser(
        user_id=ws.owner_id,
        tenant_id=ws.tenant_id,
        membership_id=uuid.uuid4(),
        role=Role.OWNER,
        email="owner@example.test",
        permissions=permissions_for(Role.OWNER),
    )
    async with tenant_session(ctx, ws.sessions) as s:
        numbering = await get_numbering_service(s, ctx)
        yield _opening_kit(s, ctx, current, numbering)


async def refused(ws: Workspace, call: Any) -> AppError:
    with pytest.raises(AppError) as exc:
        async with kit(ws) as k:
            await call(k)
    return exc.value


@pytest.fixture
async def booked(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    h = ws.headers()
    ids = await master_data(client, h)
    _, order_lines = await run(client, h, ImportKind.OPEN_ORDERS, *order_rows())
    _, ship_lines = await run(client, h, ImportKind.OPEN_SHIPMENTS, shipment_row())
    _, invoice_lines = await run(client, h, ImportKind.OPEN_INVOICES, invoice_row())
    r = await client.get("/api/v1/products", params={"q": "CUM-01"}, headers=h)
    return {
        **ids,
        "order_id": uuid.UUID(order_lines[0]["entity_id"]),
        "shipment_id": uuid.UUID(ship_lines[0]["entity_id"]),
        "invoice_id": uuid.UUID(invoice_lines[0]["entity_id"]),
        "product_id": r.json()["items"][0]["id"],
    }


def order(b: dict[str, Any], ref: str, *, shipped: str = "0", pi: str | None = None) -> Any:
    return SalesOrderOpening(
        order=SalesOrderCreate(
            customer_id=b["customer_id"],
            currency="USD",
            incoterm="FOB",
            lines=[
                SalesOrderLineIn(
                    product_id=b["product_id"],
                    description="Cumin",
                    quantity=Decimal(100),
                    unit="KGM",
                    unit_price=Decimal(2),
                )
            ],
        ),
        ref=ref,
        pi_number=pi,
        shipped=[Decimal(shipped)],
    )


async def test_orders(ws: Workspace, booked: dict[str, Any]) -> None:
    taken = await refused(ws, lambda k: k.sales_orders.open_balance(order(booked, "ob-so-101")))
    assert taken.details["code"] == "order_number_taken"
    async with kit(ws) as k:
        created = await k.sales_orders.open_balance(order(booked, "N-1", pi="OB-PI-X"))
    assert (created.ref, created.status, created.pi_number) == ("N-1", "confirmed", "OB-PI-X")
    pi = await refused(
        ws, lambda k: k.sales_orders.open_balance(order(booked, "N-2", pi="ob-pi-x"))
    )
    assert pi.details["code"] == "pi_number_taken"


async def test_order_amounts(ws: Workspace, booked: dict[str, Any]) -> None:
    above = await refused(
        ws, lambda k: k.sales_orders.open_balance(order(booked, "N-2", shipped="101"))
    )
    assert isinstance(above, UnprocessableError)
    assert above.details["code"] == "shipped_above_ordered"
    full = await refused(
        ws, lambda k: k.sales_orders.open_balance(order(booked, "N-3", shipped="100"))
    )
    assert isinstance(full, ConflictError)
    assert full.details["code"] == "order_not_open"


def invoice(b: dict[str, Any], ref: str, **kw: Any) -> InvoiceOpening:
    data: dict[str, Any] = {
        "ref": ref,
        "customer_id": b["customer_id"],
        "currency": "USD",
        "issue_date": date(2026, 11, 1),
        "total_amount": Decimal(100),
        "outstanding_amount": Decimal(100),
        **kw,
    }
    return InvoiceOpening.model_validate(data)


async def test_invoices(ws: Workspace, booked: dict[str, Any]) -> None:
    async def call(data: InvoiceOpening) -> AppError:
        return await refused(ws, lambda k: k.invoices.open_balance(data))

    assert (await call(invoice(booked, "ob-inv-301"))).details["code"] == "invoice_number_taken"
    stranger = invoice(booked, "N-1", customer_id=uuid.uuid4())
    assert (await call(stranger)).details["code"] == "customer_not_found"
    jpy = invoice(
        booked, "N-2", currency="JPY", total_amount=Decimal("10.5"), outstanding_amount=Decimal(1)
    )
    assert (await call(jpy)).details["code"] == "amount_precision"
    other_currency = invoice(booked, "N-3", currency="EUR", sales_order_id=booked["order_id"])
    assert (await call(other_currency)).details["code"] == "order_other_currency"
    assert isinstance(
        await call(invoice(booked, "N-4", sales_order_id=uuid.uuid4())), NotFoundError
    )
    assert isinstance(await call(invoice(booked, "N-5", shipment_id=uuid.uuid4())), NotFoundError)


async def test_invoice_links_to_another_customer(
    client: httpx.AsyncClient, ws: Workspace, booked: dict[str, Any]
) -> None:
    r = await client.get("/api/v1/parties", params={"q": "Gulf"}, headers=ws.headers())
    other = r.json()["items"][0]["id"]

    async def call(**kw: Any) -> AppError:
        data = invoice(booked, "N-9", customer_id=other, **kw)
        return await refused(ws, lambda k: k.invoices.open_balance(data))

    assert (await call(sales_order_id=booked["order_id"])).details["code"] == "order_other_customer"
    assert (await call(shipment_id=booked["shipment_id"])).details["code"] == (
        "shipment_other_customer"
    )


def entry(b: dict[str, Any], **kw: Any) -> RealisationOpening:
    data: dict[str, Any] = {
        "invoice_id": b["invoice_id"],
        "amount": Decimal("100.00"),
        "realised_on": date(2026, 11, 25),
        "stage": "bank_advice",
        **kw,
    }
    return RealisationOpening.model_validate(data)


async def test_realisations(ws: Workspace, booked: dict[str, Any]) -> None:
    async def call(data: RealisationOpening) -> AppError:
        return await refused(ws, lambda k: k.realisations.open_balance(data))

    assert isinstance(await call(entry(booked, invoice_id=uuid.uuid4())), NotFoundError)
    assert (await call(entry(booked, amount=Decimal("2205.01")))).details["code"] == (
        "realisation_above_settled"
    )
    assert (await call(entry(booked, amount=Decimal("1.001")))).details["code"] == (
        "amount_precision"
    )
    assert (await call(entry(booked, stage="shipped"))).details["code"] == "stage_unknown"
    assert (await call(entry(booked, stage="ebrc_issued"))).details["code"] == (
        "realisation_complete"
    )


async def test_realisation_needs_a_realising_pack(
    client: httpx.AsyncClient, make_workspace: Any
) -> None:
    de = await make_workspace(country="DE", currency="EUR", fiscal_year_start_month=1)
    h = de.headers()
    ids = await master_data(client, h)
    _, lines = await run(
        client,
        h,
        ImportKind.OPEN_INVOICES,
        invoice_row(order_number="", shipment_number="", fx_rate="", outstanding_amount="1"),
    )
    data = entry({**ids, "invoice_id": uuid.UUID(lines[0]["entity_id"])})
    error = await refused(de, lambda k: k.realisations.open_balance(data))
    assert error.details["code"] == "realisation_not_tracked"


async def test_an_lc_drawn_beyond_its_limit(ws: Workspace) -> None:
    lc = LCCreate(
        lc_number="OB-LC-999",
        currency="USD",
        amount=Decimal(1000),
        tolerance_plus_pct=Decimal(10),
        expiry_date=date(2027, 1, 31),
    )
    opening = LCOpening(
        drawn=Decimal("1100.01"), settled=Decimal(0), status=LCStatus.ACCEPTED, reason="x"
    )
    error = await refused(ws, lambda k: k.lcs.create(lc, opening=opening))
    assert error.details["code"] == "lc_drawn_above_maximum"
    async with kit(ws) as k:
        fine = await k.lcs.create(
            lc,
            opening=opening.model_copy(
                update={"drawn": Decimal(1100), "status": LCStatus.RECEIVED}
            ),
        )
    assert (fine.status, fine.opening_drawn_amount, fine.balance) == (
        LCStatus.RECEIVED,
        Decimal(1100),
        Decimal(0),
    )
