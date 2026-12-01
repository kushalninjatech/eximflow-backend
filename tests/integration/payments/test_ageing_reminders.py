"""Receivables ageing in each currency and the base currency at listed rates (ADR 0103), in the
workspace's time zone, and the reminders list (REM-01)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import AGEING, REMINDERS, get
from tests.integration.payments.support import (
    API,
    FX,
    INVOICES,
    NOW,
    customer,
    invoice,
    ok,
    post,
    sales_order,
    shipment,
)
from tests.rules.samples import MT700_MINIMAL


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


def bucket(block: dict[str, Any], code: str) -> dict[str, Any]:
    return next(b for b in block["buckets"] if b["bucket"] == code)


async def _book(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    """Two buyers: USD 12,450.00 16 days late (on an LC-backed shipment), USD 1,000.00 not due,
    EUR 2,000.00 122 days late, INR 50,000.00 not due."""
    a = await customer(client, ws)
    b = await customer(client, ws)
    lc = await post(client, f"{API}/letters-of-credit", {"mt700": MT700_MINIMAL}, ws.headers())
    so_usd = await sales_order(client, ws, a)
    ship = await shipment(client, ws, a, so_usd["id"], lc_id=lc["id"])
    late = await invoice(
        client,
        ws,
        so_usd["id"],
        shipment_id=ship["id"],
        amount="12450.00",
        issue_date="2026-10-01",
        due_date="2026-11-15",
    )
    so_usd2 = await sales_order(client, ws, a, qty="100", price="10.0000")
    current = await invoice(client, ws, so_usd2["id"], due_date="2026-12-20")
    so_eur = await sales_order(client, ws, b, currency="EUR", qty="100", price="20.0000")
    old = await invoice(client, ws, so_eur["id"], issue_date="2026-07-01", due_date="2026-08-01")
    so_inr = await sales_order(client, ws, b, currency="INR", qty="100", price="500.0000")
    inr = await invoice(client, ws, so_inr["id"], due_date="2026-12-01")
    return {"a": a, "b": b, "late": late, "current": current, "old": old, "inr": inr}


async def test_ageing_per_currency_and_in_base(client: httpx.AsyncClient, ws: Workspace) -> None:
    await _book(client, ws)
    await post(
        client,
        FX,
        {
            "base": "USD",
            "quote": "INR",
            "rate_date": "2026-11-30",
            "rate": "84.00",
            "source": "bank",
        },
        ws.headers(),
    )
    report = await get(client, AGEING, ws.headers())
    assert (report["as_of"], report["time_zone"], report["base_currency"]) == (
        "2026-12-01",
        "UTC",
        "INR",
    )
    assert [b["code"] for b in report["buckets"]] == [
        "current",
        "1_30",
        "31_60",
        "61_90",
        "90_plus",
    ]
    usd = next(t for t in report["totals"] if t["currency"] == "USD")
    assert (usd["total"], usd["count"]) == ("13450.0000", 2)
    assert bucket(usd, "1_30")["amount"] == "12450.0000"
    assert bucket(usd, "current")["amount"] == "1000.0000"
    assert (usd["secured"], usd["unsecured"]) == ("12450.0000", "1000.0000")
    eur = next(t for t in report["totals"] if t["currency"] == "EUR")
    assert bucket(eur, "90_plus")["amount"] == "2000.0000"
    # No EUR rate yet: base figures stay empty rather than partial.
    assert report["missing_rates"] == ["EUR"]
    assert report["base"] is None
    assert [r["currency"] for r in report["rates"]] == ["USD"]

    await post(
        client,
        FX,
        {"base": "INR", "quote": "EUR", "rate_date": "2026-12-01", "rate": "0.01100000"},
        ws.headers(),
    )
    report = await get(client, AGEING, ws.headers())
    assert report["missing_rates"] == []
    rates = {r["currency"]: r for r in report["rates"]}
    assert (rates["USD"]["rate"], rates["USD"]["source"], rates["USD"]["inverse"]) == (
        "84.00000000",
        "bank",
        False,
    )
    assert (rates["EUR"]["rate"], rates["EUR"]["inverse"]) == ("90.90909091", True)
    base = report["base"]
    assert base["currency"] == "INR"
    # 1,000.00 x 84 + 50,000.00 (already INR) / 12,450.00 x 84 / 2,000.00 x 90.90909091
    assert bucket(base, "current")["amount"] == "134000.0000"
    assert bucket(base, "1_30")["amount"] == "1045800.0000"
    assert bucket(base, "90_plus")["amount"] == "181818.1800"
    assert base["total"] == "1361618.1800"
    assert (base["secured"], base["unsecured"]) == ("1045800.0000", "315818.1800")


async def test_currency_filter_and_buyer_groups(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await _book(client, ws)
    await post(
        client,
        FX,
        {"base": "USD", "quote": "INR", "rate_date": "2026-12-01", "rate": "84.00"},
        ws.headers(),
    )
    usd_only = await get(client, f"{AGEING}?currency=USD", ws.headers())
    assert [t["currency"] for t in usd_only["totals"]] == ["USD"]
    assert usd_only["base"]["total"] == "1129800.0000"
    first = await get(client, f"{AGEING}?group_by=buyer&limit=1", ws.headers())
    assert first["group_by"] == "buyer"
    assert len(first["groups"]) == 1
    assert first["next_cursor"]
    second = await get(
        client, f"{AGEING}?group_by=buyer&limit=1&cursor={first['next_cursor']}", ws.headers()
    )
    assert second["next_cursor"] is None
    groups = {g["key"]: g for g in (*first["groups"], *second["groups"])}
    assert set(groups) == {made["a"], made["b"]}
    a = groups[made["a"]]
    assert [c["currency"] for c in a["currencies"]] == ["USD"]
    assert a["base"]["total"] == "1129800.0000"
    assert groups[made["b"]]["base"] is None  # EUR has no rate
    bad = await client.get(f"{AGEING}?cursor={first['next_cursor']}", headers=ws.headers())
    assert bad.status_code == 400


async def test_buckets_follow_the_workspace_time_zone(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    await invoice(client, ws, so["id"], due_date="2026-12-01")
    evening = datetime(2026, 12, 1, 20, 0, tzinfo=UTC)  # 2 December 01:30 in Kolkata
    with clock.frozen_at(evening):
        utc = await get(client, AGEING, ws.headers())
        assert bucket(utc["totals"][0], "current")["count"] == 1
        r = await client.patch(
            f"{API}/workspace", json={"timezone": "Asia/Kolkata"}, headers=ws.headers()
        )
        assert r.status_code == 200, r.text
        local = await get(client, AGEING, ws.headers())
    assert (local["as_of"], local["time_zone"]) == ("2026-12-02", "Asia/Kolkata")
    assert bucket(local["totals"][0], "1_30")["count"] == 1


async def test_people_without_finance_see_counts_not_amounts(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await _book(client, ws)
    ops = await ws.add_member(Role.OPS)
    report = await get(client, AGEING, ops)
    assert report["amounts_visible"] is False
    usd = next(t for t in report["totals"] if t["currency"] == "USD")
    assert (usd["total"], usd["count"]) == (None, 2)
    assert bucket(usd, "1_30") == {
        "bucket": "1_30",
        "label": "1-30 days late",
        "amount": None,
        "count": 1,
    }
    assert report["base"] is None
    assert report["rates"] == []


async def test_bad_parameters(client: httpx.AsyncClient, ws: Workspace) -> None:
    for query in ("group_by=customer", "currency=US", "rate_source=guess", "limit=0"):
        assert (await client.get(f"{AGEING}?{query}", headers=ws.headers())).status_code == 422


async def test_ageing_is_per_workspace(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await _book(client, ws)
    theirs = await get(client, AGEING, other_ws.headers())
    assert (theirs["totals"], theirs["base_currency"]) == ([], "EUR")


# ---------------------------------------------------------------- reminders list


async def _due(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    overdue = await invoice(
        client, ws, so["id"], amount="1000.00", issue_date="2026-10-01", due_date="2026-11-15"
    )
    soon = await invoice(client, ws, so["id"], amount="1000.00", due_date="2026-12-05")
    far = await invoice(client, ws, so["id"], amount="1000.00", due_date="2027-01-30")
    return {"overdue": overdue, "soon": soon, "far": far}


async def test_reminders_list(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await _due(client, ws)
    page = await get(client, REMINDERS, ws.headers())
    assert [i["invoice"]["id"] for i in page["items"]] == [
        made["overdue"]["id"],
        made["soon"]["id"],
    ]
    overdue, soon = page["items"]
    assert (overdue["state"], overdue["days_overdue"], overdue["next_tone"]) == (
        "overdue",
        16,
        "firm",
    )
    assert (overdue["can_draft"], overdue["reminders_count"], overdue["last_reminder"]) == (
        True,
        0,
        None,
    )
    assert (soon["state"], soon["days_overdue"], soon["next_tone"]) == ("due", 0, None)
    assert soon["can_draft"] is False  # more than 3 days before the due date
    only = await get(client, f"{REMINDERS}?state=overdue", ws.headers())
    assert [i["invoice"]["id"] for i in only["items"]] == [made["overdue"]["id"]]
    due = await get(client, f"{REMINDERS}?state=due", ws.headers())
    assert [i["invoice"]["id"] for i in due["items"]] == [made["soon"]["id"]]
    wide = await get(client, f"{REMINDERS}?due_within_days=60", ws.headers())
    assert len(wide["items"]) == 3
    paged = await get(client, f"{REMINDERS}?limit=1", ws.headers())
    rest = await get(client, f"{REMINDERS}?limit=1&cursor={paged['next_cursor']}", ws.headers())
    assert [i["invoice"]["id"] for i in (*paged["items"], *rest["items"])] == [
        made["overdue"]["id"],
        made["soon"]["id"],
    ]


async def test_a_drafted_reminder_shows_and_waits_for_the_gap(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _due(client, ws)
    drafted = ok(
        await client.post(
            f"{INVOICES}/{made['overdue']['id']}/reminders", json={}, headers=ws.headers()
        ),
        201,
    )
    page = await get(client, f"{REMINDERS}?state=overdue", ws.headers())
    (item,) = page["items"]
    assert item["reminders_count"] == 1
    assert item["last_reminder"]["id"] == drafted["reminder"]["id"]
    assert item["last_reminder"]["approval_status"] == "pending"
    assert (item["can_draft"], item["next_tone"]) == (False, None)


async def test_reminders_list_access(client: httpx.AsyncClient, ws: Workspace) -> None:
    await _due(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    page = await get(client, REMINDERS, viewer)
    assert page["items"][0]["invoice"]["outstanding_amount"] is None
    assert page["items"][0]["invoice"]["amounts_visible"] is False
    assert (
        await client.get(f"{REMINDERS}?due_within_days=61", headers=ws.headers())
    ).status_code == 422
