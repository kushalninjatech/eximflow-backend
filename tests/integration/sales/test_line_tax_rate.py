"""The per-line tax rate on sales order lines (#640, ADR 0745): set on create, changed by an edit
and an amendment (in the version diff, not hidden as a cost), validated. Synthetic data only."""

from __future__ import annotations

from typing import Any

import httpx

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.orders_support import SO, if_match, line, master
from tests.integration.sales.support import ok, problem


def _amend_line(ln: dict[str, Any], **kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": ln["id"],
        "product_id": ln["product_id"],
        "description": ln["description"],
        "quantity": ln["quantity"],
        "unit": ln["unit"],
        "unit_price": ln["unit_price"],
        "unit_cost": ln["unit_cost"],
        "supplier_id": ln["supplier_id"],
        "tax_rate_pct": ln["tax_rate_pct"],
    }
    body.update(kw)
    return body


async def test_ac2_order_line_rate(client: httpx.AsyncClient, ws: Workspace) -> None:
    m = await master(client, ws)
    body = {
        "customer_id": m.customer,
        "currency": "USD",
        "incoterm": "FOB",
        "incoterm_place": "Nhava Sheva",
        "lines": [
            line(m.acetone, "1000", "12.45", tax_rate_pct="5"),
            line(m.acetone, "10", "3.00", description="Synthetic sample drum"),
        ],
    }
    so = await ok(await client.post(SO, json=body, headers=ws.headers()), 201)
    assert [ln["tax_rate_pct"] for ln in so["lines"]] == ["5.0000", None]
    got = await ok(await client.get(f"{SO}/{so['id']}", headers=ws.headers()))
    assert [ln["tax_rate_pct"] for ln in got["lines"]] == ["5.0000", None]

    # Out of range or more than 4 decimals: 422.
    for bad in ("-1", "100.5", "5.12345"):
        bad_body = {**body, "lines": [line(m.acetone, "1", "1.00", tax_rate_pct=bad)]}
        problem(await client.post(SO, json=bad_body, headers=ws.headers()), 422)

    # An amendment changes the rate of line 1; line 2 keeps no rate.
    first, second = so["lines"]
    r = await client.post(
        f"{SO}/{so['id']}/amend",
        json={
            "reason": "Synthetic: rate corrected",
            "changes": {"lines": [_amend_line(first, tax_rate_pct="12"), _amend_line(second)]},
        },
        headers=if_match(ws, so["version"]),
    )
    amended = await ok(r)
    assert [ln["tax_rate_pct"] for ln in amended["lines"]] == ["12.0000", None]
    versions = await ok(await client.get(f"{SO}/{so['id']}/versions", headers=ws.headers()))
    changes = versions["versions"][-1]["changes"]
    assert changes["lines.1.tax_rate_pct"] == {"from": "5.0000", "to": "12.0000"}
    assert "lines.2.tax_rate_pct" not in changes
    # Not a cost key: a role that can't see costs still sees the change.
    viewer = await ws.add_member(Role.VIEWER)
    hidden = await ok(await client.get(f"{SO}/{so['id']}/versions", headers=viewer))
    assert hidden["versions"][-1]["changes"]["lines.1.tax_rate_pct"]["to"] == "12.0000"
    seen = await ok(await client.get(f"{SO}/{so['id']}", headers=viewer))
    assert [ln["tax_rate_pct"] for ln in seen["lines"]] == ["12.0000", None]

    # An amendment line without the field keeps the stored rate (clients that don't send it).
    kept_line = {k: v for k, v in _amend_line(amended["lines"][0]).items() if k != "tax_rate_pct"}
    r = await client.post(
        f"{SO}/{so['id']}/amend",
        json={
            "reason": "Synthetic: quantity only",
            "changes": {
                "lines": [{**kept_line, "quantity": "1001"}, _amend_line(amended["lines"][1])]
            },
        },
        headers=if_match(ws, amended["version"]),
    )
    amended = await ok(r)
    assert [ln["tax_rate_pct"] for ln in amended["lines"]] == ["12.0000", None]
    # An explicit null clears it.
    r = await client.post(
        f"{SO}/{so['id']}/amend",
        json={
            "reason": "Synthetic: rate not stated",
            "changes": {
                "lines": [
                    _amend_line(amended["lines"][0], tax_rate_pct=None),
                    _amend_line(amended["lines"][1]),
                ]
            },
        },
        headers=if_match(ws, amended["version"]),
    )
    amended = await ok(r)
    assert [ln["tax_rate_pct"] for ln in amended["lines"]] == [None, None]
    versions = await ok(await client.get(f"{SO}/{so['id']}/versions", headers=ws.headers()))
    assert versions["versions"][-1]["changes"]["lines.1.tax_rate_pct"] == {
        "from": "12.0000",
        "to": None,
    }

    bad_amend = await client.post(
        f"{SO}/{so['id']}/amend",
        json={
            "reason": "Synthetic",
            "changes": {"lines": [_amend_line(amended["lines"][0], tax_rate_pct="101")]},
        },
        headers=if_match(ws, amended["version"]),
    )
    problem(bad_amend, 422)
