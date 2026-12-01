"""`GET /reference/tariff/{country}` (PRD-05, ADR 0084): national tariff lines from the reference
seed, searched by code prefix or words, paged by code; public and cacheable like the rest."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration.products.support import ensure_tariff_lines

P = "/api/v1/reference/tariff"


@pytest.fixture(autouse=True)
async def tariff_lines(owner_sessions: async_sessionmaker[AsyncSession]) -> None:
    await ensure_tariff_lines(owner_sessions)


async def _get(c: httpx.AsyncClient, path: str, **params: Any) -> Any:
    r = await c.get(f"{P}/{path}", params=params)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "public, max-age=86400"
    return r.json()


async def test_code_prefix_with_dots(ref_client: httpx.AsyncClient) -> None:
    body = await _get(ref_client, "in", q="2914.11")
    assert [i["code"] for i in body["items"]] == ["29141100"]
    item = body["items"][0]
    assert item == {
        "country": "IN",
        "code": "29141100",
        "formatted": "2914.11.00",
        "schedule": "ITC-HS",
        "hs6": "291411",
        "description": "Acetone",
        "unit": "KGM",
        "edition": "DGFT Appendix 4R w.e.f. 2024-10-10",
    }


async def test_words(ref_client: httpx.AsyncClient) -> None:
    body = await _get(ref_client, "IN", q="rice")
    assert {i["code"] for i in body["items"]} == {"10063010", "10063020", "10063090"}
    assert body["items"] == sorted(body["items"], key=lambda i: i["code"])


async def test_pages_by_code(ref_client: httpx.AsyncClient) -> None:
    first = await _get(ref_client, "IN", limit=10)
    assert len(first["items"]) == 10
    second = await _get(ref_client, "IN", limit=10, cursor=first["next_cursor"])
    assert first["items"][-1]["code"] < second["items"][0]["code"]


async def test_country_without_lines_is_empty_and_bad_country_is_422(
    ref_client: httpx.AsyncClient,
) -> None:
    assert (await _get(ref_client, "DE"))["items"] == []
    r = await ref_client.get(f"{P}/IND")
    assert r.status_code == 422
