"""Tariff codes per country, validated by the pack, with effective-dated policy and incentive
rates (PRD-03b, ADRs 0082/0084)."""

from __future__ import annotations

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.products.support import PRODUCTS, code, match, ok, ok_list, product

pytestmark = pytest.mark.asyncio


def url(product_id: str, country: str = "IN") -> str:
    return f"{PRODUCTS}/{product_id}/classifications/{country}"


async def test_create_india_code_with_policy_rates_and_reference_line(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    r = await client.put(
        url(p["id"]),
        json={"export_code": "2914.11.00", "notes": "As per broker"},
        headers=ws.headers(),
    )
    c = await ok(r, 201)
    assert r.headers["etag"] == 'W/"1"'
    assert (c["country"], c["pack"], c["version"]) == ("IN", "IN", 1)
    export = c["export_tariff"]
    assert (export["code"], export["formatted"], export["schedule"], export["hs6"]) == (
        "29141100",
        "2914.11.00",
        "ITC-HS",
        "291411",
    )
    assert export["tariff_line"]["description"] == "Acetone"
    assert c["import_tariff"] is None
    policy = c["export_policy"]
    assert (policy["policy"], policy["basis"], policy["rules_complete"]) == (
        "free",
        "default",
        False,
    )
    assert "Confirm" in policy["note"]
    assert c["warnings"] == []


async def test_rates_follow_the_date(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await product(client, ws)
    await ok(
        await client.put(url(p["id"]), json={"export_code": "29141100"}, headers=ws.headers()), 201
    )
    h = ws.headers()
    before = await ok(await client.get(url(p["id"]), params={"date": "2025-06-01"}, headers=h))
    (rate,) = before["incentive_rates"]
    assert (rate["programme"], rate["rate_pct"], rate["verified"]) == ("RODTEP", "0.7000", True)
    assert rate["used_in_costing"] is True
    assert rate["programme_name"].startswith("RoDTEP")
    after = await ok(await client.get(url(p["id"]), params={"date": "2026-03-01"}, headers=h))
    (rate,) = after["incentive_rates"]
    assert (rate["rate_pct"], rate["notified_rate_pct"], rate["verified"]) == (
        "0.3500",
        "0.7000",
        False,
    )
    # Awaiting the notification: shown, never priced in automatically (ADR 0126).
    assert rate["used_in_costing"] is False
    # Restored from 23.03.2026 (DGFT Notification 66/2025-26 as corrected); verified to 31.03.2026.
    march = await ok(await client.get(url(p["id"]), params={"date": "2026-03-31"}, headers=h))
    (rate,) = march["incentive_rates"]
    assert (rate["rate_pct"], rate["verified"]) == ("0.7000", True)
    # From 01.04.2026 the full rate awaits confirmation (Notification 74/2025-26 is ambiguous).
    restored = await ok(await client.get(url(p["id"]), params={"date": "2026-12-01"}, headers=h))
    (rate,) = restored["incentive_rates"]
    assert (rate["rate_pct"], rate["verified"]) == ("0.7000", False)
    early = await ok(await client.get(url(p["id"]), params={"date": "2024-01-01"}, headers=h))
    assert early["incentive_rates"] == []
    assert early["as_of"] == "2024-01-01"


async def test_china_vat_rebate_rates_follow_the_date(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """MOF/SAT announcements 2024 No. 15 and 2026 No. 2: lithium-ion batteries 9% -> 6% from
    1 Apr 2026 -> 0 from 1 Jan 2027 (ADR 0126)."""
    p = await product(client, ws)
    put = await client.put(
        url(p["id"], "CN"), json={"export_code": "8507600000"}, headers=ws.headers()
    )
    await ok(put, 201)
    h = ws.headers()
    june = await ok(await client.get(url(p["id"], "CN"), params={"date": "2026-06-01"}, headers=h))
    (rate,) = june["incentive_rates"]
    assert (rate["programme"], rate["rate_pct"], rate["verified"], rate["used_in_costing"]) == (
        "VAT_REBATE",
        "6.0000",
        True,
        True,
    )
    assert rate["programme_name"].startswith("Export VAT rebate")
    assert june["export_policy"]["basis"] == "none"
    assert "no_pack_data" not in [w["code"] for w in june["warnings"]]
    later = await ok(await client.get(url(p["id"], "CN"), params={"date": "2027-01-15"}, headers=h))
    assert later["incentive_rates"][0]["rate_pct"] == "0.0000"


async def test_replace_needs_if_match_and_records_history(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    h = ws.headers()
    await ok(await client.put(url(p["id"]), json={"export_code": "29141100"}, headers=h), 201)
    r = await client.put(url(p["id"]), json={"export_code": "29141200"}, headers=h)
    assert r.status_code == 428
    r = await client.put(url(p["id"]), json={"export_code": "29141200"}, headers={**h, **match(9)})
    assert r.status_code == 412
    c = await ok(
        await client.put(
            url(p["id"]),
            json={"export_code": "29141200", "import_code": "29141200"},
            headers={**h, **match(1)},
        )
    )
    assert (c["version"], c["import_tariff"]["code"]) == (2, "29141200")
    history = await ok(
        await client.get(
            "/api/v1/audit",
            params={"subject_type": "product", "subject_id": p["id"]},
            headers=h,
        )
    )
    fields = {d["field"] for e in history["items"] for d in e.get("diffs", [])}
    assert "classification.IN.export_code" in fields
    # Creating with an If-Match for a row that isn't there is a stale client: 412.
    r = await client.put(
        url(p["id"], "US"), json={"import_code": "2914110000"}, headers={**h, **match(1)}
    )
    assert r.status_code == 412


@pytest.mark.parametrize(
    ("country", "body"),
    [
        ("IN", {"export_code": "291411"}),  # ITC-HS is 8 digits
        ("IN", {"export_code": "2914110000"}),
        ("IN", {"export_code": "7700000000"[:8]}),  # chapter 77 is reserved
        ("US", {"import_code": "29141100"}),  # HTS is 10 digits
    ],
)
async def test_pack_refuses_bad_codes(
    client: httpx.AsyncClient, ws: Workspace, country: str, body: dict[str, str]
) -> None:
    p = await product(client, ws)
    r = await client.put(url(p["id"], country), json=body, headers=ws.headers())
    assert (r.status_code, code(r)) == (422, "tariff_code_invalid"), r.text
    assert r.json()["details"]["issues"]


@pytest.mark.parametrize("body", [{}, {"notes": "only notes"}, {"export_code": "29.14.ab"}])
async def test_schema_refuses_empty_or_non_numeric(
    client: httpx.AsyncClient, ws: Workspace, body: dict[str, str]
) -> None:
    p = await product(client, ws)
    r = await client.put(url(p["id"]), json=body, headers=ws.headers())
    assert r.status_code == 422


async def test_us_codes_have_no_pack_data_and_warn_on_hs6(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    c = await ok(
        await client.put(
            url(p["id"], "US"),
            json={"import_code": "2914.12.00.00", "export_code": "2914110000"},
            headers=ws.headers(),
        ),
        201,
    )
    assert (c["import_tariff"]["schedule"], c["export_tariff"]["schedule"]) == (
        "HTSUS",
        "Schedule B",
    )
    assert c["export_policy"] is None
    assert c["incentive_rates"] == []
    codes = [w["code"] for w in c["warnings"]]
    assert "hs6_differs" in codes  # 291412 is not the product's 291411
    assert "no_pack_data" in codes


async def test_eu_member_state_resolves_to_the_eu_pack(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    c = await ok(
        await client.put(
            url(p["id"], "de"), json={"import_code": "2914110000"}, headers=ws.headers()
        ),
        201,
    )
    assert (c["country"], c["pack"]) == ("DE", "EU")
    assert c["import_tariff"]["schedule"] == "TARIC"


async def test_list_get_and_not_found(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    p = await product(client, ws)
    h = ws.headers()
    assert (await client.get(url(p["id"]), headers=h)).status_code == 404
    await ok(await client.put(url(p["id"]), json={"export_code": "29141100"}, headers=h), 201)
    await ok(
        await client.put(url(p["id"], "US"), json={"import_code": "2914110000"}, headers=h), 201
    )
    listed = await ok_list(await client.get(f"{PRODUCTS}/{p['id']}/classifications", headers=h))
    assert [c["country"] for c in listed] == ["IN", "US"]
    other = other_ws.headers()
    assert (await client.get(url(p["id"]), headers=other)).status_code == 404
    r = await client.put(url(p["id"]), json={"export_code": "29141100"}, headers=other)
    assert r.status_code == 404
    assert (await client.get(url(p["id"], "ZZ"), headers=h)).status_code == 422


async def test_roles(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await product(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    sales = await ws.add_member(Role.SALES)
    r = await client.put(url(p["id"]), json={"export_code": "29141100"}, headers=viewer)
    assert r.status_code == 403
    await ok(await client.put(url(p["id"]), json={"export_code": "29141100"}, headers=sales), 201)
    assert (await client.get(url(p["id"]), headers=viewer)).status_code == 200
