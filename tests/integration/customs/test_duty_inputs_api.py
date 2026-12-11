"""#971 duty inputs through the declarations API (BM-114, CUS-07): freight, insurance, per-line
levy rates and origin on a bill of entry, the duty computation (#93) from them with no ORM seeding,
the type list telling the form what to ask for, and the read of ORM-seeded inputs."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import httpx
import pytest

from app.core.constants import Role
from app.packs.in_.facts import CUSTOMS_VALUE_RULES
from tests.integration.conftest import Workspace
from tests.integration.customs.conftest import API, code, make_shipment, match, ok, sb_body
from tests.integration.import_side.test_duties_api import boe, compute

pytestmark = pytest.mark.asyncio
URL = f"{API}/customs-declarations"
FREIGHT = {"amount": "40000", "currency": "INR"}
INSURANCE = {"amount": "10000", "currency": "INR"}


async def import_shipment(client: httpx.AsyncClient, ws: Workspace) -> str:
    return str((await make_shipment(client, ws, trade_direction="import"))["id"])


def boe_body(shipment_id: str, **overrides: Any) -> dict[str, Any]:
    """An Indian bill of entry (draft), declared FOB, with its duty inputs (synthetic)."""
    body: dict[str, Any] = {
        "shipment_id": shipment_id,
        "type_code": "BILL_OF_ENTRY",
        "country": "IN",
        "value_basis": "FOB",
        "currency": "INR",
        "value": "950000",
        "freight": FREIGHT,
        "insurance": INSURANCE,
        "lines": [
            {
                "description": "Synthetic resin",
                "tariff_code": "39079990",
                "value": "950000",
                "levy_rates": {"bcd": "7.5", "IGST": "18"},
                "origin_country": "cn",
            }
        ],
    }
    body.update(overrides)
    return body


async def create(
    client: httpx.AsyncClient, ws: Workspace, body: dict[str, Any] | None = None
) -> httpx.Response:
    if body is None:
        body = boe_body(await import_shipment(client, ws))
    return await client.post(URL, json=body, headers=ws.headers())


def issues(r: httpx.Response) -> set[tuple[str, str]]:
    assert r.status_code == 422, r.text
    assert code(r) == "declaration_invalid"
    return {(i["field"], i["code"]) for i in r.json()["details"]["issues"]}


def line_with(**changes: Any) -> dict[str, Any]:
    line: dict[str, Any] = {
        "description": "Synthetic resin",
        "tariff_code": "39079990",
        "value": "950000",
    }
    line.update(changes)
    return line


async def test_ac1_bill_of_entry_takes_duty_inputs(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    d = await ok(await create(client, ws), 201)
    assert d["freight"] == {"amount": "40000.0000", "currency": "INR"}
    assert d["insurance"] == {"amount": "10000.0000", "currency": "INR"}
    assert d["data"] == {}
    [line] = d["lines"]
    assert line["levy_rates"] == {"BCD": "7.5000", "IGST": "18.0000"}
    assert line["origin_country"] == "CN"
    assert line["data"] == {}
    # the stored read is the same
    got = await ok(await client.get(f"{URL}/{d['id']}", headers=ws.headers()))
    assert (got["freight"], got["insurance"], got["lines"][0]["levy_rates"]) == (
        d["freight"],
        d["insurance"],
        line["levy_rates"],
    )


async def test_ac2_compute_from_api_entered_inputs(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    d = await ok(await create(client, ws), 201)
    result = await ok(await compute(client, ws, d["id"], version=d["version"]))
    assert result["value_total"] == "1000000.0000"
    assert {t["levy_code"]: t["amount"] for t in result["totals"]} == {
        "BCD": "75000.0000",
        "SWS": "7500.0000",
        "IGST": "194850.0000",
    }
    assert result["duty_payable"] == "277350.0000"
    # recoverable as the pack states it: the IN rule leaves IGST's `recoverable` unset (None)
    # today, so nothing counts as recoverable until the pack says so (#93's own test derives it
    # the same way).
    recoverable = {lv.code: lv.recoverable for lv in CUSTOMS_VALUE_RULES[0].levies}
    expected = sum(
        (Decimal(t["amount"]) for t in result["totals"] if recoverable[t["levy_code"]] is True),
        Decimal(0),
    )
    assert Decimal(result["recoverable_tax"]) == expected


async def test_ac3_patch_sets_clears_and_keeps_inputs(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    d = await ok(await create(client, ws), 201)
    r = await client.patch(
        f"{URL}/{d['id']}",
        json={"insurance": None},
        headers={**ws.headers(), **match(d["version"])},
    )
    d = await ok(r)
    assert d["insurance"] is None
    assert d["freight"] == {"amount": "40000.0000", "currency": "INR"}
    # lines not sent: the stored rates are kept
    assert d["lines"][0]["levy_rates"] == {"BCD": "7.5000", "IGST": "18.0000"}
    missing = await compute(client, ws, d["id"], version=d["version"])
    assert (missing.status_code, code(missing)) == (422, "customs_value_addition_missing")
    assert "insurance" in missing.json()["detail"]
    # set it again, in USD (the currency is checked at compute, not here)
    r = await client.patch(
        f"{URL}/{d['id']}",
        json={"insurance": {"amount": "120.5", "currency": "usd"}, "notes": "Synthetic"},
        headers={**ws.headers(), **match(d["version"])},
    )
    d = await ok(r)
    assert d["insurance"] == {"amount": "120.5000", "currency": "USD"}
    assert d["lines"][0]["levy_rates"] == {"BCD": "7.5000", "IGST": "18.0000"}
    # lines sent without rates: the rates are gone
    r = await client.patch(
        f"{URL}/{d['id']}",
        json={"lines": [line_with()]},
        headers={**ws.headers(), **match(d["version"])},
    )
    d = await ok(r)
    assert d["lines"][0]["levy_rates"] == {}
    assert d["lines"][0]["origin_country"] is None
    assert d["freight"] == {"amount": "40000.0000", "currency": "INR"}
    # lines sent with rates: replaced
    r = await client.patch(
        f"{URL}/{d['id']}",
        json={"lines": [line_with(levy_rates={"BCD": "10"}, origin_country="DE")]},
        headers={**ws.headers(), **match(d["version"])},
    )
    d = await ok(r)
    assert (d["lines"][0]["levy_rates"], d["lines"][0]["origin_country"]) == (
        {"BCD": "10.0000"},
        "DE",
    )


async def test_ac4_refused_where_no_duty_applies(client: httpx.AsyncClient, ws: Workspace) -> None:
    export_sid = str((await make_shipment(client, ws))["id"])
    sb = sb_body(export_sid, freight=FREIGHT)
    sb["lines"][0]["levy_rates"] = {"BCD": "7.5"}
    found = issues(await client.post(URL, json=sb, headers=ws.headers()))
    assert {
        ("data.freight", "field_unknown"),
        ("lines.1.data.levy_rates", "field_unknown"),
    } <= found
    sg = boe_body(await import_shipment(client, ws), type_code="IMPORT_DECLARATION", country="SG")
    sg["currency"] = "SGD"
    found = issues(await create(client, ws, sg))
    assert {
        ("data.freight", "field_unknown"),
        ("data.insurance", "field_unknown"),
        ("lines.1.data.levy_rates", "field_unknown"),
        ("lines.1.data.origin_country", "field_unknown"),
    } <= found
    # an export declaration refuses them on PATCH too
    sb_ok = await ok(await client.post(URL, json=sb_body(export_sid), headers=ws.headers()), 201)
    r = await client.patch(
        f"{URL}/{sb_ok['id']}",
        json={"freight": FREIGHT},
        headers={**ws.headers(), **match(sb_ok["version"])},
    )
    assert ("data.freight", "field_unknown") in issues(r)


async def test_ac5_bad_rates_and_codes(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = await import_shipment(client, ws)
    body = boe_body(sid, lines=[line_with(levy_rates={"SWS": "10", "xyz": "1", "BCD": "7.5"})])
    assert issues(await create(client, ws, body)) == {
        ("lines.1.data.levy_rates.SWS", "levy_rate_unknown"),
        ("lines.1.data.levy_rates.XYZ", "levy_rate_unknown"),
    }
    # out of range, negative, a JSON float, more than 4 decimals, the same code twice
    for rates in (
        {"BCD": "1000.5"},
        {"BCD": -1},
        {"BCD": 7.5},
        {"BCD": "1.23456"},
        {"bcd": "1", "BCD": "2"},
    ):
        r = await create(client, ws, boe_body(sid, lines=[line_with(levy_rates=rates)]))
        assert r.status_code == 422, rates
    r = await create(client, ws, boe_body(sid, lines=[line_with(origin_country="XX")]))
    assert issues(r) == {("lines.1.data.origin_country", "field_invalid")}
    for bad in ({"amount": 1.5, "currency": "INR"}, {"amount": "-1", "currency": "INR"}):
        r = await create(client, ws, boe_body(sid, freight=bad))
        assert r.status_code == 422
    nothing = await ok(
        await create(client, ws, boe_body(sid, lines=[line_with(levy_rates={})])), 201
    )
    assert nothing["lines"][0]["levy_rates"] == {}


async def test_ac6_types_list_duty_inputs(client: httpx.AsyncClient, ws: Workspace) -> None:
    types = await ok(
        await client.get(
            f"{API}/customs-declaration-types",
            params={"country": "IN", "direction": "import"},
            headers=ws.headers(),
        )
    )
    [boe_type] = types
    names = {lv.code: (lv.name, lv.recoverable) for lv in CUSTOMS_VALUE_RULES[0].levies}
    assert boe_type["duty_inputs"] == {
        "basis": "CIF",
        "additions": {"CIF": [], "CFR": ["insurance"], "FOB": ["freight", "insurance"]},
        "levies": [
            {"code": c, "name": names[c][0], "rate": rate, "recoverable": names[c][1]}
            for c, rate in (("BCD", None), ("SWS", "10.0000"), ("IGST", None))
        ],
    }
    export = await ok(
        await client.get(
            f"{API}/customs-declaration-types",
            params={"country": "IN", "direction": "export"},
            headers=ws.headers(),
        )
    )
    assert [t["duty_inputs"] for t in export] == [None]
    sg = await ok(
        await client.get(
            f"{API}/customs-declaration-types",
            params={"country": "SG", "direction": "import"},
            headers=ws.headers(),
        )
    )
    assert sg
    assert all(t["duty_inputs"] is None for t in sg)


async def test_ac7_read_of_orm_seeded_inputs(client: httpx.AsyncClient, ws: Workspace) -> None:
    did, _ = await boe(
        client,
        ws,
        rates={"BCD": "7.5", "IGST": "18"},
        value_basis="FOB",
        data={"freight": FREIGHT, "insurance": {"amount": "10000.5", "currency": "INR"}},
    )
    got = await ok(await client.get(f"{URL}/{did}", headers=ws.headers()))
    assert got["freight"] == {"amount": "40000.0000", "currency": "INR"}
    assert got["insurance"] == {"amount": "10000.5000", "currency": "INR"}
    assert got["data"] == {}
    assert got["lines"][0]["levy_rates"] == {"BCD": "7.5000", "IGST": "18.0000"}
    page = await ok(await client.get(URL, headers=ws.headers()))
    [item] = [i for i in page["items"] if i["id"] == did]
    assert item["freight"] == got["freight"]


async def test_ac8_permission_and_tenant_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    d = await ok(await create(client, ws), 201)
    viewer = await ws.add_member(Role.VIEWER)
    r = await client.patch(
        f"{URL}/{d['id']}", json={"freight": FREIGHT}, headers={**viewer, **match(d["version"])}
    )
    assert r.status_code == 403
    other = other_ws.headers()
    assert (await client.get(f"{URL}/{d['id']}", headers=other)).status_code == 404
    r = await client.patch(
        f"{URL}/{d['id']}", json={"freight": FREIGHT}, headers={**other, **match(d["version"])}
    )
    assert r.status_code == 404
