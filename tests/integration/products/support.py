"""Builders for the products-and-pricing API tests (synthetic data only)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.repositories.reference import ReferenceSeedRepository
from app.seed.reference import DATASETS, read_rows
from tests.integration.conftest import Workspace

API = "/api/v1"
PRODUCTS = f"{API}/products"
LISTS = f"{API}/price-lists"


def match(version: int | str) -> dict[str, str]:
    return {"If-Match": f'W/"{version}"'}


async def ok(r: httpx.Response, status: int = 200) -> dict[str, Any]:
    assert r.status_code == status, r.text
    if status == 204:
        return {}
    data: dict[str, Any] = r.json()
    return data


async def ok_list(r: httpx.Response, status: int = 200) -> list[dict[str, Any]]:
    assert r.status_code == status, r.text
    data: list[dict[str, Any]] = r.json()
    return data


def code(r: httpx.Response) -> str | None:
    details = r.json().get("details") or {}
    return details.get("code") if isinstance(details, dict) else None


async def product(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "sku": f"ACE-{uuid.uuid4().hex[:6]}",
        "name": "Acetone 99.5% (synthetic)",
        "category": "chemicals",
        "unit": "KGM",
        "hs_code": "29141100",
        "hs_country": "IN",
        "origin_country": "IN",
        **kw,
    }
    return await ok(await client.post(PRODUCTS, json=body, headers=ws.headers()), 201)


async def party(
    client: httpx.AsyncClient, ws: Workspace, country: str = "DE", **kw: Any
) -> dict[str, Any]:
    body = {
        "legal_name": kw.pop("legal_name", f"Synthetic Buyer {uuid.uuid4().hex[:6]}"),
        "roles": kw.pop("roles", ["customer"]),
        "country": country,
        **kw,
    }
    return await ok(await client.post(f"{API}/parties", json=body, headers=ws.headers()), 201)


def drum(**kw: Any) -> dict[str, Any]:
    return {
        "name": "200 L drum",
        "package_type": "DR",
        "quantity_per_package": "160",
        "net_weight": "160",
        "tare_weight": "20",
        "length": "58",
        "width": "58",
        "height": "95",
        "packages_per_pallet": 4,
        "container_fill": [{"container_type": "22G1", "packages": 80}],
        **kw,
    }


async def packing(
    client: httpx.AsyncClient, ws: Workspace, product_id: str, **kw: Any
) -> dict[str, Any]:
    return await ok(
        await client.post(
            f"{PRODUCTS}/{product_id}/packings", json=drum(**kw), headers=ws.headers()
        ),
        201,
    )


async def price_list(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": kw.pop("name", "General FOB 2026"),
        "currency": kw.pop("currency", "USD"),
        "incoterm": kw.pop("incoterm", "FOB"),
        "incoterm_place": kw.pop("incoterm_place", "Nhava Sheva"),
        "valid_from": kw.pop("valid_from", "2026-01-01"),
        "valid_to": kw.pop("valid_to", "2026-12-31"),
        **kw,
    }
    return await ok(await client.post(LISTS, json=body, headers=ws.headers()), 201)


def line(product_id: str, price: str = "1.2500", **kw: Any) -> dict[str, Any]:
    return {"product_id": product_id, "unit_price": price, **kw}


async def save_lines(
    client: httpx.AsyncClient,
    ws: Workspace,
    pl: dict[str, Any],
    lines: list[dict[str, Any]],
    *,
    activate: bool = False,
) -> dict[str, Any]:
    out = await ok(
        await client.put(
            f"{LISTS}/{pl['id']}/lines",
            json={"lines": lines},
            headers={**ws.headers(), **match(pl["version"])},
        )
    )
    if activate:
        out = await ok(
            await client.patch(
                f"{LISTS}/{pl['id']}",
                json={"status": "active"},
                headers={**ws.headers(), **match(out["version"])},
            )
        )
    return out


async def lookup(client: httpx.AsyncClient, ws: Workspace, **params: Any) -> dict[str, Any]:
    return await ok(await client.get(f"{LISTS}/lookup", params=params, headers=ws.headers()))


async def ensure_tariff_lines(owner_sessions: async_sessionmaker[AsyncSession]) -> None:
    """Reload the tariff reference rows when they are missing. Migration round-trip tests in the
    same session downgrade the shared database below 0050 and upgrade it again, which recreates
    `tariff_lines` empty; reference rows are seed data, not migration data (ADR 0017)."""
    async with owner_sessions() as s, s.begin():
        if (await s.execute(text("SELECT count(*) FROM tariff_lines"))).scalar_one():
            return
        dataset = next(d for d in DATASETS if d.table == "tariff_lines")
        await ReferenceSeedRepository(s).upsert(
            dataset.model, [r.to_record() for r in read_rows(dataset)]
        )
