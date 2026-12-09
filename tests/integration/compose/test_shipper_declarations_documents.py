"""Non-hazardous cargo declaration (NON_HAZ) and wood packaging declaration (NWPD) as generated
documents (#678, ADR 0710, screens DOC-03 / DOC-04 / TPL-01). Synthetic data."""

from __future__ import annotations

import asyncio
import re
import uuid
from typing import Any

import httpx
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.constants import Role
from tests.integration.compose.support import (
    GEN,
    GENERATED,
    TEMPLATES,
    generate,
    get,
    post,
    world,
)
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.shipments.conftest import add_line, make_party, make_shipment
from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

API = "/api/v1"
DOCS = f"{API}/documents"
URL = f"{API}/document-sets"
HOME_COUNTRIES = [("IN", "INR"), ("AE", "AED"), ("DE", "EUR")]
PARENT = (
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision("0716")
    .down_revision
)
NOS = {
    "un_number": "1993",
    "proper_shipping_name": "FLAMMABLE LIQUID, N.O.S.",
    "imdg_class": "3",
    "packing_group": "III",
    "flash_point_c": "35",
    "ems": "F-E, S-E",
}


async def html_of(client: httpx.AsyncClient, ws: Workspace, gen: dict[str, Any]) -> str:
    r = await client.get(f"{GENERATED}/{gen['id']}/html", headers=ws.headers())
    assert r.status_code == 200, r.text
    return r.text


async def shipment_with(
    client: httpx.AsyncClient, ws: Workspace, **overrides: Any
) -> dict[str, Any]:
    """A shipment with one line; `overrides` go to the shipment (packing_material, mode...)."""
    shipment = await make_shipment(client, ws, **overrides)
    await add_line(client, ws, shipment["id"])
    return shipment


async def refused(
    client: httpx.AsyncClient, ws: Workspace, doc_type: str, shipment_id: str, code: str
) -> None:
    r = await client.post(
        GEN, json={"type": doc_type, "shipment_id": shipment_id}, headers=ws.headers()
    )
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == code
    listed = await get(client, ws, f"{GENERATED}?shipment_id={shipment_id}&type={doc_type}")
    assert listed["items"] == []  # nothing stored


# ------------------------------------------------------------------------------- AC1: migration


def _run(dsn: str, sql: str) -> list[Any]:
    async def go() -> list[Any]:
        engine = create_async_engine(dsn)
        try:
            async with engine.begin() as conn:
                await conn.execute(text(f"SET LOCAL app.tenant_id = '{uuid.uuid4()}'"))
                result = await conn.execute(text(sql))
                return list(result.all()) if result.returns_rows else []
        finally:
            await engine.dispose()

    return asyncio.run(go())


def _registry(dsn: str, code: str) -> bool:
    [(n,)] = _run(dsn, f"SELECT count(*) FROM document_types WHERE code = '{code}'")
    return bool(n)


def _check_values(dsn: str, table: str) -> set[str]:
    [(definition,)] = _run(
        dsn,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
        f" WHERE conname = 'ck_{table}_document_type_code_valid'"
        f" AND conrelid = CAST('{table}' AS regclass)",
    )
    return set(re.findall(r"'([^']+)'", str(definition)))


def test_migration_keeps_the_nwpd_registry_row(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    tables = ("document_templates", "generated_documents", "template_buyer_variants")
    command.upgrade(empty_db, "0716")
    assert _registry(url, "NON_HAZ")
    assert _registry(url, "NWPD")
    for table in tables:
        assert {"NON_HAZ", "NWPD"} <= _check_values(url, table), table
    command.downgrade(empty_db, PARENT)
    assert _registry(url, "NWPD")  # received NWPD documents depend on it
    assert not _registry(url, "NON_HAZ")
    for table in tables:
        assert not {"NON_HAZ", "NWPD"} & _check_values(url, table), table
    command.upgrade(empty_db, "0716")
    assert _registry(url, "NON_HAZ")
    assert _registry(url, "NWPD")


async def test_builtins_are_listed(client: httpx.AsyncClient, ws: Workspace) -> None:
    builtins = await get(client, ws, f"{TEMPLATES}/builtin")
    found = {b["document_type_code"]: b for b in builtins}
    for code in ("NON_HAZ", "NWPD"):
        assert code in found
        assert found[code]["locale"] == "en"


# ------------------------------------------------------------------------- AC2: wood statement


@pytest.mark.parametrize(
    ("material", "heading", "sentence", "ispm15"),
    [
        ("non_wood", "NON-WOOD PACKING DECLARATION", "no wood packaging material is used", False),
        ("wood_ispm15", "WOOD PACKAGING DECLARATION (ISPM 15)", "ISPM 15", True),
        ("mixed", "WOOD PACKAGING DECLARATION (ISPM 15)", "ISPM 15", True),
    ],
)
async def test_nwpd_statement_follows_packing_material(
    client: httpx.AsyncClient,
    ws: Workspace,
    material: str,
    heading: str,
    sentence: str,
    ispm15: bool,
) -> None:
    shipment = await shipment_with(client, ws, packing_material=material)
    gen = await generate(client, ws, "NWPD", shipment_id=shipment["id"])
    assert gen["document_type_code"] == "NWPD"
    assert gen["document_type_name"] == "Wood packaging declaration"
    assert gen["status"] == "proposed"
    assert re.fullmatch(r"WPD/[^/]+/0001", gen["doc_number"]), gen["doc_number"]
    assert gen["template_ref"].startswith("builtin:NWPD:")
    html = await html_of(client, ws, gen)
    assert heading in html
    assert sentence in html
    assert ("treated and marked in accordance with ISPM 15" in html) is ispm15
    assert ("Treatment (HT or MB)" in html) is ispm15  # the empty mark cells only with wood
    data = (await client.get(f"{DOCS}/{gen['document_id']}/data", headers=ws.headers())).json()
    wood = data["data"]["master"]["wood_packaging"]
    assert wood["statement"] == ("ispm15_treated" if ispm15 else "no_wood")
    assert (wood["treatment"], wood["mark_country"], wood["mark_producer"]) == (None, None, None)


@pytest.mark.parametrize("material", ["bulk", "unknown", None])
async def test_nwpd_without_a_packing_material_is_409(
    client: httpx.AsyncClient, ws: Workspace, material: str | None
) -> None:
    overrides = {} if material is None else {"packing_material": material}
    shipment = await shipment_with(client, ws, **overrides)
    await refused(client, ws, "NWPD", shipment["id"], "packing_material_required")
    r = await client.post(
        GEN, json={"type": "NWPD", "shipment_id": shipment["id"]}, headers=ws.headers()
    )
    assert "Set the shipment's packing material" in r.text


# ------------------------------------------------------------------------- AC3: mark details


async def test_ispm15_mark_details_are_editable(client: httpx.AsyncClient, ws: Workspace) -> None:
    shipment = await shipment_with(client, ws, packing_material="wood_ispm15")
    gen = await generate(client, ws, "NWPD", shipment_id=shipment["id"])
    first = await client.get(f"{DOCS}/{gen['document_id']}/data", headers=ws.headers())
    assert first.status_code == 200, first.text
    before = await html_of(client, ws, gen)
    assert "<td>HT</td>" not in before
    r = await client.put(
        f"{DOCS}/{gen['document_id']}/data",
        json={
            "overrides": {
                "master.wood_packaging.treatment": "HT",
                "master.wood_packaging.mark_producer": "000-123",
            },
            "reason": "ISPM 15 mark from the pallet supplier",
        },
        headers={**ws.headers(), "If-Match": first.headers["etag"]},
    )
    assert r.status_code == 200, r.text
    html = await html_of(client, ws, gen)
    assert "<td>HT</td>" in html
    assert "<td>000-123</td>" in html


# ------------------------------------------------------------------------------ AC4: non-hazardous


@pytest.mark.parametrize(("country", "currency"), HOME_COUNTRIES)
async def test_non_haz_wording_follows_the_mode_sea(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory, country: str, currency: str
) -> None:
    ws = await make_workspace(country=country, currency=currency)
    w = await world(client, ws)  # sea, one line, one container
    gen = await generate(client, ws, "NON_HAZ", shipment_id=w.shipment["id"])
    assert gen["document_type_code"] == "NON_HAZ"
    assert gen["document_type_name"] == "Non-hazardous cargo declaration"
    assert re.fullmatch(r"NHD/[^/]+/0001", gen["doc_number"]), gen["doc_number"]
    html = await html_of(client, ws, gen)
    assert "IMDG Code" in html
    assert "IATA" not in html
    line = w.lines[0]
    assert line["description"] in html
    assert "2914.11" in html or "291411" in html  # the HS code as the line prints it
    assert re.search(r'<td class="num">100 DR</td>', html)  # packages
    assert "17250.5" in html or "17,250.5" in html  # gross weight
    assert "MSKU1234565" in html  # the container


@pytest.mark.parametrize(("country", "currency"), HOME_COUNTRIES)
async def test_non_haz_wording_follows_the_mode_air(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory, country: str, currency: str
) -> None:
    ws = await make_workspace(country=country, currency=currency)
    customer = await make_party(client, ws)
    shipment = await make_shipment(
        client, ws, customer, mode="air", incoterm="CIP", pol="INBOM", pod="DEFRA"
    )
    line = await add_line(client, ws, shipment["id"])
    gen = await generate(client, ws, "NON_HAZ", shipment_id=shipment["id"])
    html = await html_of(client, ws, gen)
    assert "IATA Dangerous Goods Regulations" in html
    assert "IMDG" not in html
    assert line["description"] in html
    assert "3907.30" in html or "390730" in html


@pytest.mark.parametrize(("country", "currency"), HOME_COUNTRIES)
async def test_non_haz_with_dangerous_goods_is_409(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory, country: str, currency: str
) -> None:
    ws = await make_workspace(country=country, currency=currency)
    w = await world(client, ws)
    r = await client.put(
        f"{API}/products/{w.product}/dangerous-goods", json=NOS, headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    await refused(client, ws, "NON_HAZ", w.shipment["id"], "dangerous_goods_present")


# ------------------------------------------------------------------------- AC5: unchanged, sets


async def test_other_documents_keep_wood_packaging_empty(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    gen = await generate(client, ws, "PL", shipment_id=w.shipment["id"])
    data = (await client.get(f"{DOCS}/{gen['document_id']}/data", headers=ws.headers())).json()
    assert data["data"]["master"]["wood_packaging"] is None


async def test_document_set_accepts_both(client: httpx.AsyncClient, ws: Workspace) -> None:
    shipment = await shipment_with(client, ws, packing_material="non_wood")
    sid = shipment["id"]
    nonhaz = await generate(client, ws, "NON_HAZ", shipment_id=sid)
    nwpd = await generate(client, ws, "NWPD", shipment_id=sid)
    made = await post(
        client,
        ws,
        URL,
        {
            "name": "Shipper declarations",
            "shipment_id": sid,
            "purpose": "other",
            "items": [
                {"document_id": nonhaz["document_id"], "originals": 1, "copies": 1},
                {"document_id": nwpd["document_id"], "originals": 1, "copies": 0},
            ],
        },
    )
    assert len(made["items"]) == 2


# ------------------------------------------------------------------- AC6: tenant and permission


async def test_other_tenant_gets_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    shipment = await shipment_with(client, ws, packing_material="non_wood")
    gen = await generate(client, ws, "NWPD", shipment_id=shipment["id"])
    for path in (f"{GENERATED}/{gen['id']}", f"{GENERATED}/{gen['id']}/html"):
        r = await client.get(path, headers=other_ws.headers())
        assert r.status_code == 404, r.text
    assert (await get(client, other_ws, GENERATED))["items"] == []


async def test_generate_needs_documents_write(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    body = {"type": "NON_HAZ", "shipment_id": w.shipment["id"]}
    assert (await client.post(GEN, json=body, headers=viewer)).status_code == 403
    gen = await generate(client, ws, "NON_HAZ", shipment_id=w.shipment["id"])
    assert (await client.get(f"{GENERATED}/{gen['id']}", headers=viewer)).status_code == 200
