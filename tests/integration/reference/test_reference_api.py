"""`/api/v1/reference/*` end to end: app role, real Postgres, loaded reference data."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.pagination import encode_cursor

P = "/api/v1/reference"


async def _get(c: httpx.AsyncClient, path: str, **params: Any) -> Any:
    r = await c.get(f"{P}/{path}", params=params)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "public, max-age=86400"
    return r.json()


async def _all_pages(c: httpx.AsyncClient, path: str, **params: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    cursor = None
    for _ in range(100):
        body = await _get(c, path, **params, **({"cursor": cursor} if cursor else {}))
        items += body["items"]
        cursor = body["next_cursor"]
        if cursor is None:
            return items
    raise AssertionError("pagination did not end")


async def test_countries(ref_client: httpx.AsyncClient) -> None:
    body = await _get(ref_client, "countries")
    by_code = {c["iso2"]: c for c in body}
    assert len(body) >= 245
    assert by_code["IN"] == {
        "iso2": "IN",
        "iso3": "IND",
        "numeric": "356",
        "name": "India",
        "region": "Asia",
        "subregion": "Southern Asia",
        "default_currency": "INR",
        "eu_member": False,
        "phone_prefix": "+91",
    }
    assert by_code["DE"]["eu_member"] is True
    assert body[0]["name"] <= body[-1]["name"]


async def test_currencies(ref_client: httpx.AsyncClient) -> None:
    body = {c["code"]: c for c in await _get(ref_client, "currencies")}
    assert body["USD"]["name"] == "US Dollar"
    assert body["EUR"]["minor_units"] == 2
    assert body["INR"]["numeric"] == "356"


@pytest.mark.parametrize(
    ("q", "expected"),
    [
        ("hamburg", "DEHAM"),
        ("HAMBURG", "DEHAM"),
        ("nhava", "INNSA"),
        ("innsa", "INNSA"),
        ("USSA", "USSAV"),
        ("göteborg", "SEGOT"),
        ("goteborg", "SEGOT"),
    ],
)
async def test_port_search_by_name_or_code(
    ref_client: httpx.AsyncClient, q: str, expected: str
) -> None:
    items = await _all_pages(ref_client, "ports", q=q, limit=200)
    assert expected in {p["unlocode"] for p in items}


async def test_port_search_treats_wildcards_literally(ref_client: httpx.AsyncClient) -> None:
    assert (await _get(ref_client, "ports", q="%"))["items"] == []
    assert (await _get(ref_client, "ports", q="_"))["items"] == []


async def test_port_filters(ref_client: httpx.AsyncClient) -> None:
    seaports = await _all_pages(ref_client, "ports", country="in", function="seaport", limit=200)
    assert seaports
    assert all(p["country_code"] == "IN" and "seaport" in p["functions"] for p in seaports)
    icds = await _all_pages(ref_client, "ports", country="IN", function="icd", limit=200)
    assert "INTKD" in {p["unlocode"] for p in icds}
    airports = await _all_pages(ref_client, "ports", function="airport", q="frankfurt")
    assert all("airport" in p["functions"] for p in airports)


async def test_port_pagination_walks_every_row_once(
    ref_client: httpx.AsyncClient, owner_sessions: async_sessionmaker[AsyncSession]
) -> None:
    items = await _all_pages(ref_client, "ports", country="DE", limit=37)
    async with owner_sessions() as s:
        total = (
            await s.execute(text("SELECT count(*) FROM ports WHERE country_code = 'DE'"))
        ).scalar_one()
    codes = [p["unlocode"] for p in items]
    assert len(codes) == len(set(codes)) == total


async def test_port_page_size(ref_client: httpx.AsyncClient) -> None:
    body = await _get(ref_client, "ports", limit=5)
    assert len(body["items"]) == 5
    assert body["next_cursor"]


async def test_port_detail(ref_client: httpx.AsyncClient) -> None:
    body = await _get(ref_client, "ports/deham")
    assert body["unlocode"] == "DEHAM"
    assert body["name"] == "Hamburg"
    assert "seaport" in body["functions"]
    assert body["latitude"] == pytest.approx(53.51667)
    assert body["coordinates_source"] == "unlocode"


async def test_unknown_port_is_404(ref_client: httpx.AsyncClient) -> None:
    r = await ref_client.get(f"{P}/ports/ZZZZZ")
    assert r.status_code == 404
    assert r.json()["type"].endswith("/not-found")


async def test_tampered_cursor_is_400(ref_client: httpx.AsyncClient) -> None:
    r = await ref_client.get(f"{P}/ports", params={"cursor": "not-a-cursor"})
    assert r.status_code == 400
    r = await ref_client.get(f"{P}/hs", params={"cursor": "bm90LWpzb24"})
    assert r.status_code == 400


async def test_hs_cursor_with_wrong_value_types_is_400(ref_client: httpx.AsyncClient) -> None:
    r = await ref_client.get(f"{P}/hs", params={"cursor": encode_cursor(("1", 2))})
    assert r.status_code == 400
    assert r.json()["detail"] == "This page link is no longer valid. Reload the list."


async def test_incoterms_in_rule_order(ref_client: httpx.AsyncClient) -> None:
    body = await _get(ref_client, "incoterms")
    assert [i["code"] for i in body] == [
        "EXW",
        "FCA",
        "CPT",
        "CIP",
        "DAP",
        "DPU",
        "DDP",
        "FAS",
        "FOB",
        "CFR",
        "CIF",
    ]
    fob = body[8]
    assert fob["transport_scope"] == "sea_only"
    assert fob["place_type"] == "port_of_shipment"


async def test_units_by_kind(ref_client: httpx.AsyncClient) -> None:
    weight = await _get(ref_client, "units", kind="weight")
    assert {u["kind"] for u in weight} == {"weight"}
    by_code = {u["code"]: u for u in weight}
    assert by_code["KGM"]["is_base"] is True
    assert by_code["LBR"]["factor_to_base"] == "0.453592370000"
    every = await _get(ref_client, "units")
    assert len(every) > len(weight)


async def test_package_container_and_imdg_lists(ref_client: httpx.AsyncClient) -> None:
    packages = {p["code"]: p for p in await _get(ref_client, "package-types")}
    assert packages["CT"]["name"] == "Carton"
    containers = {c["code"]: c for c in await _get(ref_client, "container-types")}
    assert containers["45G1"]["height_ft"] == "9.50"
    assert containers["22R1"]["is_reefer"] is True
    assert containers["22T6"]["is_tank"] is True
    imdg = {c["code"]: c for c in await _get(ref_client, "imdg-classes")}
    assert imdg["2.1"]["parent_code"] == "2"
    assert imdg["3"]["name"] == "Flammable liquids"


async def test_hs_search_by_text(ref_client: httpx.AsyncClient) -> None:
    items = (await _get(ref_client, "hs", q="coffee"))["items"]
    codes = {(i["level"], i["code"]) for i in items}
    assert ("chapter", "09") in codes
    assert ("heading", "0901") in codes


async def test_hs_search_by_code_and_level(ref_client: httpx.AsyncClient) -> None:
    items = (await _get(ref_client, "hs", q="0910", level="heading"))["items"]
    assert [(i["code"], i["parent_code"]) for i in items] == [("0910", "09")]
    chapters = (await _get(ref_client, "hs", q="09", level="chapter"))["items"]
    assert [c["code"] for c in chapters] == ["09"]
    assert chapters[0]["parent_code"] == "II"
    sections = (await _get(ref_client, "hs", level="section"))["items"]
    assert [s["code"] for s in sections[:5]] == ["I", "II", "III", "IV", "V"]
    assert sections[-1]["code"] == "XXI"
    assert sections[0]["parent_code"] is None


async def test_hs_pagination_crosses_levels_in_order(ref_client: httpx.AsyncClient) -> None:
    items = await _all_pages(ref_client, "hs", limit=200)
    levels = [i["level"] for i in items]
    assert len(items) == 21 + 96 + 1228
    assert levels == sorted(levels, key=["section", "chapter", "heading"].index)
    assert len({(i["level"], i["code"]) for i in items}) == len(items)
