"""Cost sheets and the costing calculator over HTTP (QUO-03, ADR 0086): the ladder, FX from the
workspace's recorded rates, incentives checked against the country pack, the stored sheet with
If-Match, applying its prices to a draft quotation, refusals, cost visibility and isolation."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.orders_support import (
    QT,
    Master,
    create_quotation,
    if_match,
    line,
    master,
    sent_quotation,
)
from tests.integration.sales.support import COSTING, ok, problem, record_rate


@pytest.fixture
async def m(client: httpx.AsyncClient, ws: Workspace) -> Master:
    return await master(client, ws)


ELEMENTS: list[dict[str, Any]] = [
    {"code": "inland_origin", "basis": "per_lot", "amount": "200"},
    {"code": "export_clearance", "basis": "per_lot", "amount": "100"},
    {"code": "origin_terminal", "basis": "per_lot", "amount": "150"},
    {"code": "main_freight", "basis": "per_lot", "amount": "1200"},
    {"code": "insurance", "basis": "percent", "rate_pct": "0.2"},
    {"code": "commission", "basis": "percent", "rate_pct": "2"},
]


def _calc(**kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "currency": "USD",
        "incoterm": "CIF",
        "margin_pct": "10",
        "lines": [{"quantity": "1000", "unit": "KGM", "unit_cost": "1.00", "packing_cost": "0.05"}],
        "elements": ELEMENTS,
    }
    body.update(kw)
    return body


def _term(result: dict[str, Any], incoterm: str) -> dict[str, Any]:
    return next(t for t in result["ladder"] if t["incoterm"] == incoterm)


# ---------------------------------------------------------------- the calculator


async def test_calculator_prices_the_whole_ladder(client: httpx.AsyncClient, ws: Workspace) -> None:
    body = _calc(incentives=[{"code": "rodtep", "rate_pct": "1.2"}])
    result = await ok(await client.post(COSTING, json=body, headers=ws.headers()))
    assert [t["incoterm"] for t in result["ladder"]] == [
        "EXW", "FCA", "FAS", "FOB", "CFR", "CIF", "CPT", "CIP", "DAP", "DPU", "DDP",
    ]  # fmt: skip
    cif = _term(result, "CIF")
    assert cif["selected"] is True
    assert cif["price_total"] == "3075.9000"
    assert cif["lines"][0]["unit_price"] == "3.0759"
    assert cif["incentives"] == [
        {"code": "RODTEP", "name": cif["incentives"][0]["name"], "rate_pct": "1.2000",
         "amount": "20.4500", "lines": []}
    ]  # fmt: skip
    assert _term(result, "EXW")["incentives"] == []
    assert _term(result, "FOB")["price_total"] == "1704.5000"
    assert result["margins"] == [{"ref": None, "margin_pct": "10.0000", "from_target": False}]


async def test_calculator_reverses_from_a_target_price(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    body = _calc(
        margin_pct=None,
        target_incoterm="FOB",
        lines=[
            {
                "quantity": "1000",
                "unit": "KGM",
                "unit_cost": "1.00",
                "packing_cost": "0.05",
                "target_unit_price": "1.80",
                "ref": "acetone",
            }
        ],
    )
    result = await ok(await client.post(COSTING, json=body, headers=ws.headers()))
    assert result["margins"] == [{"ref": "acetone", "margin_pct": "14.6700", "from_target": True}]
    assert _term(result, "FOB")["lines"][0]["unit_price"] == "1.8000"


async def test_costs_in_rupees_use_the_recorded_rate(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    today = clock.now().date().isoformat()
    await record_rate(client, ws, "USD", "INR", "83.25", today)
    body = _calc(
        lines=[{"quantity": "1000", "unit": "KGM", "unit_cost": "83.25", "cost_currency": "INR"}],
        elements=[
            {"code": "inland_origin", "basis": "per_lot", "amount": "16650", "currency": "INR"}
        ],
    )
    result = await ok(await client.post(COSTING, json=body, headers=ws.headers()))
    assert _term(result, "EXW")["cost_total"] == "1000.0000"
    assert _term(result, "FCA")["cost_total"] == "1200.0000"
    assert result["fx"] == [
        {"base": "INR", "quote": "USD", "rate": result["fx"][0]["rate"], "source": "fx_table",
         "rate_date": today}
    ]  # fmt: skip
    # A rate given in the request wins over the table.
    given = _calc(
        lines=[{"quantity": "1000", "unit": "KGM", "unit_cost": "80", "cost_currency": "INR"}],
        elements=[],
        fx_rates=[{"base": "USD", "quote": "INR", "rate": "80"}],
    )
    result = await ok(await client.post(COSTING, json=given, headers=ws.headers()))
    assert result["fx"][0]["source"] == "given"
    assert _term(result, "EXW")["cost_total"] == "1000.0000"


@pytest.mark.parametrize(
    ("change", "status", "code"),
    [
        ({"incentives": [{"code": "NOPE", "rate_pct": "1"}]}, 422, "incentive_unknown"),
        ({"margin_pct": None}, 422, "margin_required"),
        (
            {"lines": [{"quantity": "1", "unit": "KGM", "unit_cost": "1", "cost_currency": "JPY"}]},
            422,
            "fx_rate_missing",
        ),
        ({"elements": [{"code": "main_freight", "basis": "percent", "rate_pct": "1"}]}, 422,
         "percent_not_allowed"),
        ({"margin_pct": 99.5}, 422, None),
        ({"lines": []}, 422, None),
    ],
)  # fmt: skip
async def test_calculator_refusals(
    client: httpx.AsyncClient, ws: Workspace, change: dict[str, Any], status: int, code: str | None
) -> None:
    r = await client.post(COSTING, json=_calc(**change), headers=ws.headers())
    problem(r, status, code)


async def test_calculator_needs_cost_visibility(client: httpx.AsyncClient, ws: Workspace) -> None:
    viewer = await ws.add_member(Role.VIEWER)
    problem(await client.post(COSTING, json=_calc(), headers=viewer), 403)
    finance = await ws.add_member(Role.FINANCE)
    await ok(await client.post(COSTING, json=_calc(), headers=finance))


# ---------------------------------------------------------------- the stored sheet


async def test_sheet_before_and_after_the_first_save(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    q = await create_quotation(
        client,
        ws,
        m.customer,
        [line(m.acetone, "1000", "3.0000", unit_cost="0.9500", supplier_id=m.supplier)],
        incoterm="CIF",
        incoterm_place="Hamburg",
        freight_amount="1000",
        insurance_amount="10",
    )
    url = f"{QT}/{q['id']}/cost-sheet"
    r = await client.get(url, headers=ws.headers())
    empty = await ok(r)
    assert r.headers["ETag"] == 'W/"0"'
    assert empty["exists"] is False
    assert empty["lines"][0]["unit_cost"] == "0.9500"
    assert empty["incoterm"] == "CIF"
    assert "RODTEP" in {p["code"] for p in empty["available_incentives"]}

    body = {
        "margin_pct": "10",
        "lines": [
            {"quotation_line_id": q["lines"][0]["id"], "unit_cost": "1.00", "packing_cost": "0.05"}
        ],
        "elements": ELEMENTS,
        "incentives": [{"code": "RODTEP", "rate_pct": "1.2"}],
    }
    problem(await client.put(url, json=body, headers=ws.headers()), 428)
    r = await client.put(url, json=body, headers=if_match(ws, 0))
    saved = await ok(r)
    assert r.headers["ETag"] == 'W/"1"'
    assert saved["exists"] is True
    assert saved["incentives"][0]["code"] == "RODTEP"
    assert _term(saved["result"], "CIF")["price_total"] == "3075.9000"
    assert saved["applied_at"] is None
    problem(await client.put(url, json=body, headers=if_match(ws, 0)), 412)
    again = await ok(await client.get(url, headers=ws.headers()))
    assert again == saved
    # Saving without applying leaves the quotation's prices alone.
    unchanged = await ok(await client.get(f"{QT}/{q['id']}", headers=ws.headers()))
    assert unchanged["lines"][0]["unit_price"] == "3.0000"


async def test_apply_writes_the_prices_onto_a_draft(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    q = await create_quotation(
        client,
        ws,
        m.customer,
        [line(m.acetone, "1000", "3.0000")],
        incoterm="CIF",
        incoterm_place="Hamburg",
        freight_amount="1000",
        insurance_amount="10",
    )
    body = {
        "margin_pct": "10",
        "apply_to_quotation": True,
        "lines": [
            {"quotation_line_id": q["lines"][0]["id"], "unit_cost": "1.00", "packing_cost": "0.05"}
        ],
        "elements": ELEMENTS,
    }
    sheet = await ok(
        await client.put(f"{QT}/{q['id']}/cost-sheet", json=body, headers=if_match(ws, 0))
    )
    assert sheet["applied_at"] is not None
    applied = await ok(await client.get(f"{QT}/{q['id']}", headers=ws.headers()))
    cif = _term(sheet["result"], "CIF")
    # Freight is the quotation's own charge; insurance too (6.77 on the CIF price).
    assert applied["freight_amount"] == "1200.0000"
    assert applied["insurance_amount"] == "6.7700"
    assert applied["insurance_rate_pct"] is None
    assert applied["pricing_status"] == "complete"
    assert abs(Decimal(applied["total_amount"]) - Decimal(cif["price_total"])) <= Decimal("0.10")
    assert applied["lines"][0]["cost_source"] == "manual"
    assert applied["lines"][0]["cost_source_ref"] == "Cost sheet"
    assert Decimal(applied["lines"][0]["unit_cost"]) > Decimal("1.05")
    assert applied["version"] == q["version"] + 1
    history = await ok(
        await client.get(
            "/api/v1/audit",
            params={"subject_type": "quotation", "subject_id": q["id"]},
            headers=ws.headers(),
        )
    )
    assert any("applied its prices" in (e["summary"] or "") for e in history["items"])


async def test_sheet_refusals(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, m: Master
) -> None:
    q = await sent_quotation(client, ws, m.customer, [line(m.acetone)])
    url = f"{QT}/{q['id']}/cost-sheet"
    line_id = q["lines"][0]["id"]
    base = {"margin_pct": "10", "lines": [{"quotation_line_id": line_id, "unit_cost": "1"}]}
    applied = {**base, "apply_to_quotation": True}
    problem(await client.put(url, json=applied, headers=if_match(ws, 0)), 409, "apply_needs_draft")
    twice = {**base, "lines": base["lines"] * 2}
    problem(await client.put(url, json=twice, headers=if_match(ws, 0)), 422, "sheet_lines")
    stranger = {**base, "lines": [{"quotation_line_id": q["id"], "unit_cost": "1"}]}
    problem(
        await client.put(url, json=stranger, headers=if_match(ws, 0)), 422, "sheet_line_unknown"
    )
    problem(await client.get(url, headers=other_ws.headers()), 404)
    problem(
        await client.put(url, json=base, headers={**other_ws.headers(), "If-Match": 'W/"0"'}), 404
    )
    viewer = await ws.add_member(Role.VIEWER)
    problem(await client.get(url, headers=viewer), 403)
    finance = await ws.add_member(Role.FINANCE)
    await ok(await client.get(url, headers=finance))
    problem(await client.put(url, json=base, headers={**finance, "If-Match": 'W/"0"'}), 403)


async def test_archived_quotation_takes_no_sheet(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    q = await create_quotation(client, ws, m.customer, [line(m.acetone)])
    r = await client.delete(f"{QT}/{q['id']}", headers=if_match(ws, q["version"]))
    assert r.status_code == 204
    body = {"margin_pct": "10", "lines": [{"quotation_line_id": q["lines"][0]["id"]}]}
    r = await client.put(f"{QT}/{q['id']}/cost-sheet", json=body, headers=if_match(ws, 0))
    problem(r, 409, "subject_archived")
