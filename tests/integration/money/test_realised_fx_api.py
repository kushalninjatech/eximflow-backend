"""Realised FX gain or loss over HTTP (ADR 0123): the booked rate copied at issue, the realised
rate from the recorded rates or the bank's own conversion, the figures on the invoice and the
receipt, the period summary with its groups, missing rates, and who may read it. Synthetic data."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.money.support import REALISED_FX, fx_rate
from tests.integration.payments.money_support import allocate
from tests.integration.payments.support import (
    INVOICES,
    NOW,
    PAYMENTS,
    customer,
    invoice,
    ok,
    payment,
    sales_order,
)

NOVEMBER = {"date_from": "2026-11-01", "date_to": "2026-11-30"}


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def _usd_invoice(client: httpx.AsyncClient, ws: Workspace) -> tuple[str, dict[str, Any]]:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    return cust, await invoice(client, ws, so["id"], amount="10000.00", issue_date="2026-11-01")


async def test_gain_and_loss_on_the_invoice_the_receipt_and_the_summary(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await fx_rate(client, ws, "USD", "INR", "83.10", "2026-11-01", source="bank")
    cust, inv = await _usd_invoice(client, ws)
    # Rates recorded later never change the rate the invoice was booked at.
    await fx_rate(client, ws, "USD", "INR", "99", "2026-11-01", source="reference")
    detail = ok(await client.get(f"{INVOICES}/{inv['id']}", headers=ws.headers()))
    assert detail["booked_rate"]["rate"] == "83.10000000"
    assert (detail["booked_rate"]["basis"], detail["booked_rate"]["source"]) == ("stored", "bank")
    assert detail["realised_fx"]["lines"] == []

    await fx_rate(client, ws, "USD", "INR", "84.25", "2026-11-20")
    p1 = await payment(client, ws, "4000.00", value_date="2026-11-20", bank_reference="SYN-FX-1")
    await allocate(client, ws, p1["id"], inv["id"], "4000.00")
    # Credited by the bank in rupees: its own rate wins.
    p2 = await payment(
        client,
        ws,
        "3000.00",
        value_date="2026-11-25",
        converted_amount="249000.00",
        converted_currency="INR",
        fx_rate="83.00",
        fx_rate_date="2026-11-25",
    )
    await allocate(client, ws, p2["id"], inv["id"], "3000.00")

    detail = ok(await client.get(f"{INVOICES}/{inv['id']}", headers=ws.headers()))
    fx = detail["realised_fx"]
    assert fx["totals"] == {
        "base_currency": "INR",
        "net": "4300.0000",
        "gains": "4600.0000",
        "losses": "300.0000",
        "count": 2,
        "missing": 0,
    }
    first, second = fx["lines"]
    assert (first["booked_base"], first["realised_base"], first["gain"]) == (
        "332400.0000",
        "337000.0000",
        "4600.0000",
    )
    assert (first["realised_rate"]["rate"], first["realised_rate"]["basis"]) == (
        "84.25000000",
        "rate_table",
    )
    assert (second["realised_rate"]["basis"], second["gain"]) == ("bank_conversion", "-300.0000")
    assert second["realised_rate"]["rate_date"] == "2026-11-25"

    receipt = ok(await client.get(f"{PAYMENTS}/{p1['id']}", headers=ws.headers()))
    assert receipt["realised_fx"]["totals"]["net"] == "4600.0000"
    assert [line["invoice_id"] for line in receipt["realised_fx"]["lines"]] == [inv["id"]]

    report = ok(
        await client.get(
            REALISED_FX,
            params={**NOVEMBER, "group_by": "customer", "lines": "true"},
            headers=ws.headers(),
        )
    )
    assert report["totals"]["net"] == "4300.0000"
    (group,) = report["groups"]
    assert group["key"] == cust
    assert group["label"].startswith("Rhein Chemie Synthetic")
    assert len(report["lines"]) == 2
    bases = {(r["basis"], r["rate"]) for r in report["rates"]}
    assert bases == {
        ("stored", "83.10000000"),
        ("rate_table", "84.25000000"),
        ("bank_conversion", "83.00000000"),
    }
    by_month = ok(
        await client.get(
            REALISED_FX, params={**NOVEMBER, "group_by": "month"}, headers=ws.headers()
        )
    )
    assert [(g["key"], g["totals"]["net"]) for g in by_month["groups"]] == [
        ("2026-11", "4300.0000")
    ]
    assert by_month["lines"] == []
    by_payment = ok(
        await client.get(
            REALISED_FX, params={**NOVEMBER, "group_by": "payment"}, headers=ws.headers()
        )
    )
    labels = sorted(g["label"] for g in by_payment["groups"])
    assert labels == ["Payment of 2026-11-25", "SYN-FX-1 (2026-11-20)"]
    by_invoice = ok(
        await client.get(
            REALISED_FX, params={**NOVEMBER, "group_by": "invoice"}, headers=ws.headers()
        )
    )
    assert [g["label"] for g in by_invoice["groups"]] == [inv["ref"]]
    no_shipment = ok(
        await client.get(
            REALISED_FX, params={**NOVEMBER, "group_by": "shipment"}, headers=ws.headers()
        )
    )
    assert [g["key"] for g in no_shipment["groups"]] == ["none"]
    # Only the receipts dated in the range count.
    late = ok(
        await client.get(
            REALISED_FX,
            params={"date_from": "2026-11-21", "date_to": "2026-11-30"},
            headers=ws.headers(),
        )
    )
    assert late["totals"]["net"] == "-300.0000"
    # The default period is this month: nothing yet in December.
    now = ok(await client.get(REALISED_FX, headers=ws.headers()))
    assert (now["date_from"], now["date_to"], now["totals"]["count"]) == (
        "2026-12-01",
        "2026-12-01",
        0,
    )


async def test_a_missing_rate_names_what_to_record_and_never_guesses(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust, currency="EUR")
    inv = await invoice(client, ws, so["id"], amount="1000.00", issue_date="2026-11-03")
    p = await payment(client, ws, "1000.00", currency="EUR", value_date="2026-11-10")
    await allocate(client, ws, p["id"], inv["id"], "1000.00")
    report = ok(
        await client.get(REALISED_FX, params={**NOVEMBER, "lines": "true"}, headers=ws.headers())
    )
    assert report["totals"]["missing"] == 1
    assert report["totals"]["net"] == "0.0000"
    (line,) = report["lines"]
    assert (line["status"], line["gain"], line["booked_base"]) == (
        "booked_rate_missing",
        None,
        None,
    )
    assert report["missing_rates"] == [
        {"currency": "EUR", "base_currency": "INR", "on": "2026-11-03"}
    ]
    # Recording the rate for the issue date completes it (the invoice had no copy).
    await fx_rate(client, ws, "EUR", "INR", "90", "2026-11-03")
    report = ok(
        await client.get(REALISED_FX, params={**NOVEMBER, "lines": "true"}, headers=ws.headers())
    )
    (line,) = report["lines"]
    assert (line["status"], line["gain"], line["booked_rate"]["basis"]) == (
        "computed",
        "0.0000",
        "rate_table",
    )


async def test_same_currency_as_the_base_has_no_fx(
    client: httpx.AsyncClient, make_workspace: Any
) -> None:
    us = await make_workspace(country="US", currency="USD", fiscal_year_start_month=1)
    cust = await customer(client, us)
    so = await sales_order(client, us, cust, export_control_cleared=True)  # #497: US seller, EAR
    inv = await invoice(client, us, so["id"], amount="100.00")
    p = await payment(client, us, "100.00")
    await allocate(client, us, p["id"], inv["id"], "100.00")
    detail = ok(await client.get(f"{INVOICES}/{inv['id']}", headers=us.headers()))
    assert detail["booked_rate"]["basis"] == "base"
    assert detail["realised_fx"]["lines"] == []


async def test_range_validation_and_who_may_read(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.get(
        REALISED_FX,
        params={"date_from": "2026-11-30", "date_to": "2026-11-01"},
        headers=ws.headers(),
    )
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "range_order"
    ops = await ws.add_member(Role.OPERATIONS)
    assert (await client.get(REALISED_FX, headers=ops)).status_code == 403
    _, inv = await _usd_invoice(client, ws)
    hidden = ok(await client.get(f"{INVOICES}/{inv['id']}", headers=ops))
    assert (hidden["realised_fx"], hidden["booked_rate"]) == (None, None)
