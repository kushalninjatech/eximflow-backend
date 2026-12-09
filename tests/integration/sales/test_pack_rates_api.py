"""Refund and incentive rates as dated pack data in costing (QUO-03, ADR 0138), over HTTP: the
per-line preview, cost sheets that take rates from the pack with source, dates and the verified
flag, unverified rates shown but applied only when a person confirms them (recorded in the
history), caps in another currency, refusals, cost visibility and isolation."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.orders_support import QT, Master, create_quotation, if_match, line, master
from tests.integration.sales.support import COSTING, ok, problem, record_rate

PRODUCTS = "/api/v1/products"
CUMIN = "09093129"  # RoDTEP 1%, chapter 09: verified, no 50% limit
ACETONE = "29141100"  # RoDTEP 0.7%, halved 23.02-22.03.2026: the limit is unverified
HALVED = "2026-03-01"  # inside the RoDTEP 50% window (DGFT Notifications 60 and 66/2025-26)
SHRIMP = "03061720"  # RoDTEP 3% capped at INR 42 per kg


@pytest.fixture
async def m(client: httpx.AsyncClient, ws: Workspace) -> Master:
    data = await master(client, ws)
    for product, code in ((data.cumin, CUMIN), (data.acetone, ACETONE)):
        await classify(client, ws, product, code)
    return data


async def classify(client: httpx.AsyncClient, ws: Workspace, product: str, code: str) -> None:
    r = await client.put(
        f"{PRODUCTS}/{product}/classifications/IN", json={"export_code": code}, headers=ws.headers()
    )
    assert r.status_code == 201, r.text


async def quotation(client: httpx.AsyncClient, ws: Workspace, m: Master) -> dict[str, Any]:
    return await create_quotation(
        client,
        ws,
        m.customer,
        [
            line(m.cumin, "1000", "3.0000", description="Cumin seeds", unit_cost="2.0000"),
            line(m.acetone, "1000", "1.5000", description="Acetone", unit_cost="1.0000"),
            line(m.toluene, "100", "2.0000", description="Toluene", unit_cost="1.0000"),
        ],
    )


def sheet(q: dict[str, Any], **kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "margin_pct": "20",
        "lines": [
            {"quotation_line_id": ln["id"], "unit_cost": ln["unit_cost"]} for ln in q["lines"]
        ],
        "incentives": [{"code": "RODTEP", "source": "pack"}],
    }
    body.update(kw)
    return body


def fob(result: dict[str, Any]) -> dict[str, Any]:
    return next(t for t in result["ladder"] if t["incoterm"] == "FOB")


async def test_preview_lists_pack_rates_per_line_with_source_and_flags(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    q = await quotation(client, ws, m)
    today = await ok(await client.get(f"{QT}/{q['id']}/incentive-rates", headers=ws.headers()))
    assert today["rates_on"] == clock.now().date().isoformat()
    restored = {r["line_no"]: r for r in today["rates"]}[2]
    # Full rate from 01.04.2026, awaiting confirmation (Notification 74/2025-26 is ambiguous).
    assert (restored["status"], restored["rate_pct"]) == ("unverified", "0.7000")
    preview = await ok(
        await client.get(
            f"{QT}/{q['id']}/incentive-rates", params={"on": HALVED}, headers=ws.headers()
        )
    )
    assert preview["country"] == "IN"
    assert preview["destination_country"] == "DE"  # the buyer's country
    assert preview["rates_on"] == HALVED
    assert {p["code"] for p in preview["programmes"]} == {"RODTEP"}
    by_line = {r["line_no"]: r for r in preview["rates"]}
    cumin, acetone, toluene = by_line[1], by_line[2], by_line[3]
    assert (cumin["status"], cumin["rate_pct"], cumin["verified"]) == ("applied", "1.0000", True)
    assert cumin["tariff_code"] == CUMIN
    assert cumin["code_source"] == "classification"
    assert cumin["valid_from"] == "2024-10-10"
    assert cumin["sources"]
    assert (acetone["status"], acetone["verified"]) == ("unverified", False)
    assert (acetone["rate_pct"], acetone["notified_rate_pct"]) == ("0.3500", "0.7000")
    assert acetone["notes"]
    assert acetone["status_label"].startswith("Not applied")
    assert (toluene["status"], toluene["tariff_code"]) == ("no_code", None)
    # Before the schedule started nothing was in force.
    old = await ok(
        await client.get(
            f"{QT}/{q['id']}/incentive-rates", params={"on": "2024-01-01"}, headers=ws.headers()
        )
    )
    assert {r["status"] for r in old["rates"]} == {"no_rate", "no_code"}


async def test_sheet_applies_verified_pack_rates_and_shows_the_rest(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    q = await quotation(client, ws, m)
    url = f"{QT}/{q['id']}/cost-sheet"
    saved = await ok(await client.put(url, json=sheet(q, rates_on=HALVED), headers=if_match(ws, 0)))
    result = saved["result"]
    statuses = {r["line_no"]: r["status"] for r in result["incentive_rates"]}
    assert statuses == {1: "applied", 2: "unverified", 3: "no_code"}
    (rodtep,) = fob(result)["incentives"]
    assert rodtep["rate_pct"] is None
    # Only cumin earns: 1% of its FOB line total (2500.00 at a 20% margin).
    assert [x["amount"] for x in rodtep["lines"]] == ["25.0000"]
    assert rodtep["amount"] == "25.0000"
    assert saved["incentives"][0]["source"] == "pack"
    assert saved["incentives"][0]["confirm_unverified"] is False
    assert result["destination_country"] == "DE"

    # A person confirms the unverified rate: it is applied and the history says so.
    confirmed = sheet(
        q,
        rates_on=HALVED,
        incentives=[{"code": "RODTEP", "source": "pack", "confirm_unverified": True}],
    )
    again = await ok(await client.put(url, json=confirmed, headers=if_match(ws, 1)))
    rates = {r["line_no"]: r for r in again["result"]["incentive_rates"]}
    assert rates[2]["status"] == "applied"
    assert rates[2]["confirmed"] is True
    (rodtep,) = fob(again["result"])["incentives"]
    # Acetone 1250.00 FOB (cost 1000.00 at a 20% margin) x 0.35% = 4.375, rounded once.
    assert [x["amount"] for x in rodtep["lines"]] == ["25.0000", "4.3800"]
    history = await ok(
        await client.get(
            "/api/v1/audit",
            params={"subject_type": "quotation", "subject_id": q["id"]},
            headers=ws.headers(),
        )
    )
    fields = {d["field"] for e in history["items"] for d in e.get("diffs") or []}
    assert "incentives.RODTEP.unverified_confirmed" in fields


async def test_a_cap_in_rupees_needs_an_exchange_rate(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    await classify(client, ws, m.toluene, SHRIMP)
    q = await create_quotation(
        client,
        ws,
        m.customer,
        [line(m.toluene, "1000", "20.0000", description="Frozen shrimp", unit_cost="15.0000")],
    )
    url = f"{QT}/{q['id']}/cost-sheet"
    no_fx = await ok(await client.put(url, json=sheet(q), headers=if_match(ws, 0)))
    (rate,) = no_fx["result"]["incentive_rates"]
    assert (rate["status"], rate["cap_amount"], rate["cap_currency"]) == (
        "fx_missing",
        "42.0000",
        "INR",
    )
    assert fob(no_fx["result"])["incentives"][0]["amount"] == "0.0000"
    await record_rate(client, ws, "USD", "INR", "84", clock.now().date().isoformat())
    with_fx = await ok(await client.put(url, json=sheet(q), headers=if_match(ws, 1)))
    (rodtep,) = fob(with_fx["result"])["incentives"]
    # 3% of 18750.00 = 562.50, capped at INR 42/kg x 1000 kg = INR 42000 = USD 500.00.
    assert rodtep["lines"] == [
        {"ref": q["lines"][0]["id"], "rate_pct": "3.0000", "amount": "500.0000", "capped": True}
    ]


async def test_calculator_takes_tariff_codes_on_its_lines(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    body = {
        "currency": "USD",
        "incoterm": "FOB",
        "margin_pct": "20",
        "destination_country": "de",
        "lines": [
            {"quantity": "1000", "unit": "KGM", "unit_cost": "2", "tariff_code": "0909.31.29"},
            {"quantity": "10", "unit": "KGM", "unit_cost": "2"},
        ],
        "incentives": [{"code": "RODTEP", "source": "pack"}],
    }
    result = await ok(await client.post(COSTING, json=body, headers=ws.headers()))
    assert [(r["status"], r["code_source"]) for r in result["incentive_rates"]] == [
        ("applied", "given"),
        ("no_code", "none"),
    ]
    assert result["destination_country"] == "DE"
    assert fob(result)["incentives"][0]["amount"] == "25.0000"


@pytest.mark.parametrize(
    ("incentive", "status", "code"),
    [
        ({"code": "RODTEP", "source": "pack", "rate_pct": "1"}, 422, None),
        ({"code": "RODTEP", "source": "manual"}, 422, None),
        ({"code": "DRAWBACK", "source": "pack"}, 422, "incentive_pack_no_data"),
        ({"code": "NOT_A_SCHEME", "source": "pack"}, 422, "incentive_unknown"),
    ],
)
async def test_pack_incentives_are_validated(
    client: httpx.AsyncClient,
    ws: Workspace,
    m: Master,
    incentive: dict[str, Any],
    status: int,
    code: str | None,
) -> None:
    q = await quotation(client, ws, m)
    r = await client.put(
        f"{QT}/{q['id']}/cost-sheet", json=sheet(q, incentives=[incentive]), headers=if_match(ws, 0)
    )
    problem(r, status, code)


async def test_typed_rates_still_work_beside_pack_rates(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    q = await quotation(client, ws, m)
    body = sheet(
        q,
        incentives=[
            {"code": "RODTEP", "source": "pack"},
            {"code": "DRAWBACK", "rate_pct": "1.5"},
        ],
    )
    saved = await ok(
        await client.put(f"{QT}/{q['id']}/cost-sheet", json=body, headers=if_match(ws, 0))
    )
    codes = {i["code"]: i for i in fob(saved["result"])["incentives"]}
    assert codes["DRAWBACK"]["rate_pct"] == "1.5000"
    assert codes["DRAWBACK"]["lines"] == []
    assert codes["RODTEP"]["rate_pct"] is None


async def test_viewers_cannot_read_rates_and_other_workspaces_cannot_see_the_quotation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, m: Master
) -> None:
    q = await quotation(client, ws, m)
    viewer = await ws.add_member(Role.VIEWER)
    url = f"{QT}/{q['id']}/incentive-rates"
    problem(await client.get(url, headers=viewer), 403)
    problem(await client.get(url, headers=other_ws.headers()), 404)
    problem(await client.get(url, params={"destination": "XYZ"}, headers=ws.headers()), 422)
