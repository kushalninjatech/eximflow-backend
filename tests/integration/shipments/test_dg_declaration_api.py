"""Dangerous goods declaration (SHP-20, ADR 0352): GET/PUT /shipments/{id}/dg-declaration on the
real test database. Generating the DGD from it is in
`tests/integration/compose/test_dgd_declaration_print.py`."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.shipments.conftest import URL, add_line, make_shipment

NIL = "01936f1e-0000-7000-8000-000000000000"
NOS = {
    "un_number": "1993",
    "proper_shipping_name": "FLAMMABLE LIQUID, N.O.S.",
    "imdg_class": "3",
    "packing_group": "III",
    "flash_point_c": "35",
    "ems": "F-E, S-E",
}
ACETONE = {
    "un_number": "1090",
    "proper_shipping_name": "ACETONE",
    "imdg_class": "3",
    "subsidiary_risks": ["6.1"],
    "packing_group": "II",
    "marine_pollutant": True,
    "flash_point_c": "-20",
    "ems": "F-E, S-D",
}
HEADER = {
    "emergency_contact_name": "Synthetic Safety Desk",
    "emergency_contact_phone": "+10000000000",
    "signatory_name": "A. Person",
    "place_of_signing": "Synthetic City",
}
REQUIRED = [
    "emergency_contact_name",
    "emergency_contact_phone",
    "signatory_name",
    "place_of_signing",
]


def dg_url(shipment_id: str) -> str:
    return f"{URL}/{shipment_id}/dg-declaration"


async def product(client: httpx.AsyncClient, ws: Workspace, dg: dict[str, Any] | None) -> str:
    tag = uuid.uuid4().hex[:6]
    r = await client.post(
        "/api/v1/products",
        json={"sku": f"SYN-{tag}", "name": f"Synthetic product {tag}", "unit": "KGM"},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    pid = str(r.json()["id"])
    if dg is not None:
        r = await client.put(
            f"/api/v1/products/{pid}/dangerous-goods", json=dg, headers=ws.headers()
        )
        assert r.status_code == 200, r.text
    return pid


async def container(
    client: httpx.AsyncClient, ws: Workspace, sid: str, number: str, holds: list[str]
) -> str:
    r = await client.post(
        f"{URL}/{sid}/containers",
        json={"container_number": number, "size_type": "22G1", "weight_unit": "KGM"},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    cid = str(r.json()["id"])
    for line_id in holds:
        r = await client.post(
            f"{URL}/{sid}/containers/{cid}/contents",
            json={"shipment_line_id": line_id, "packages_count": 10, "weight_unit": "KGM"},
            headers=ws.headers(),
        )
        assert r.status_code == 201, r.text
    return cid


@dataclass(frozen=True)
class DgShipment:
    id: str
    nos_line: str
    acetone_line: str
    plain_line: str
    nos_product: str
    acetone_product: str
    box_a: str
    box_b: str


async def dg_shipment(client: httpx.AsyncClient, ws: Workspace) -> DgShipment:
    """Two DG lines (an n.o.s. one and acetone) and one non-DG line; container A holds both DG
    lines, container B only acetone."""
    sid = str((await make_shipment(client, ws))["id"])
    nos_product = await product(client, ws, NOS)
    acetone_product = await product(client, ws, ACETONE)
    nos_line = await add_line(
        client, ws, sid, product_id=nos_product, packages_count=80, package_type="DR"
    )
    acetone_line = await add_line(
        client,
        ws,
        sid,
        product_id=acetone_product,
        net_weight="2.4",
        gross_weight="2.5",
        weight_unit="TNE",
        description="Acetone",
    )
    plain = await add_line(client, ws, sid, product_id=await product(client, ws, None))
    box_a = await container(client, ws, sid, "MSKU1234565", [nos_line["id"], acetone_line["id"]])
    box_b = await container(client, ws, sid, "CSQU3054383", [acetone_line["id"]])
    return DgShipment(
        sid,
        str(nos_line["id"]),
        str(acetone_line["id"]),
        str(plain["id"]),
        nos_product,
        acetone_product,
        box_a,
        box_b,
    )


async def sql(ws: Workspace, statement: str, **params: Any) -> list[Any]:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as session:
        return list((await session.execute(text(statement), params)).all())


async def get_dg(
    client: httpx.AsyncClient, ws: Workspace, sid: str, headers: dict[str, str] | None = None
) -> httpx.Response:
    return await client.get(dg_url(sid), headers=headers or ws.headers())


async def put_dg(
    client: httpx.AsyncClient,
    ws: Workspace,
    sid: str,
    body: dict[str, Any],
    version: int | str | None,
    *,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    sent = dict(headers or ws.headers())
    if version is not None:
        sent["If-Match"] = version if isinstance(version, str) else f'W/"{version}"'
    return await client.put(dg_url(sid), json=body, headers=sent)


async def test_ac1_lazy_create_from_master_data(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await dg_shipment(client, ws)
    r = await get_dg(client, ws, s.id)
    assert r.status_code == 200, r.text
    assert r.headers["ETag"] == 'W/"1"'
    dg = r.json()
    assert (dg["shipment_id"], dg["version"], dg["status"]) == (s.id, 1, "draft")
    # The two DG lines only, with the products' DG data and the containers holding each.
    assert [line["line_id"] for line in dg["lines"]] == [s.nos_line, s.acetone_line]
    nos, acetone = dg["lines"]
    assert nos["line_no"] == 1
    assert nos["product_id"] == s.nos_product
    assert (nos["un_number"], nos["proper_shipping_name"], nos["imdg_class"]) == (
        "1993",
        "FLAMMABLE LIQUID, N.O.S.",
        "3",
    )
    assert (nos["packing_group"], nos["flash_point_c"], nos["ems"]) == (
        "III",
        "35.0000",
        "F-E, S-E",
    )
    assert (nos["packages_count"], nos["package_type"]) == (80, "DR")
    assert nos["gross_weight_kg"] == "20400.0000"
    assert nos["container_ids"] == [s.box_a]
    assert (nos["technical_name"], nos["limited_quantity"]) == (None, False)
    assert (nos["net_quantity"], nos["net_quantity_unit"]) == (None, None)
    assert acetone["subsidiary_risks"] == ["6.1"]
    assert acetone["marine_pollutant"] is True
    assert acetone["gross_weight_kg"] == "2500.0000"  # 2.5 TNE
    assert acetone["container_ids"] == [s.box_a, s.box_b]
    # Missing: the header fields, and the n.o.s. line's technical name (not acetone's).
    assert dg["missing"] == [*REQUIRED, "lines.1.technical_name"]
    for key in (
        "emergency_contact_name",
        "signatory_position",
        "packing_certificate_name",
        "additional_information",
        "signed_at",
        "document_id",
        "generated_document_id",
        "doc_number",
        "approval_id",
        "finalized_at",
    ):
        assert dg[key] is None, key
    # Created once: reading again changes nothing.
    again = (await get_dg(client, ws, s.id)).json()
    assert (again["version"], again["updated_at"]) == (1, dg["updated_at"])
    rows = await sql(
        ws, "SELECT count(*) FROM dg_declarations WHERE shipment_id = :s", s=uuid.UUID(s.id)
    )
    assert rows[0][0] == 1
    # Product DG data is read fresh, never copied: a correction shows up at once.
    r = await client.put(
        f"/api/v1/products/{s.acetone_product}/dangerous-goods",
        json={**ACETONE, "packing_group": "III"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    fresh = (await get_dg(client, ws, s.id)).json()
    assert fresh["lines"][1]["packing_group"] == "III"
    assert fresh["version"] == 1


async def test_ac2_put_header_and_lines(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await dg_shipment(client, ws)
    await get_dg(client, ws, s.id)
    body = {
        **HEADER,
        "signatory_position": "DG officer",
        "packing_certificate_name": "B. Packer",
        "additional_information": "Keep away from heat",
        "lines": [
            {"line_id": s.nos_line, "technical_name": " ethyl acetate "},
            {
                "line_id": s.acetone_line,
                "limited_quantity": True,
                "net_quantity": "1500.50",
                "net_quantity_unit": "litres",
            },
        ],
    }
    r = await put_dg(client, ws, s.id, body, 1)
    assert r.status_code == 200, r.text
    assert r.headers["ETag"] == 'W/"2"'
    dg = r.json()
    assert (dg["version"], dg["status"], dg["missing"]) == (2, "draft", [])
    for key, value in HEADER.items():
        assert dg[key] == value
    assert dg["signatory_position"] == "DG officer"
    nos, acetone = dg["lines"]
    assert nos["technical_name"] == "ethyl acetate"
    assert (acetone["limited_quantity"], acetone["net_quantity"], acetone["net_quantity_unit"]) == (
        True,
        "1500.5000",
        "LTR",
    )
    assert (await get_dg(client, ws, s.id)).json() == dg

    audit = await client.get(
        "/api/v1/audit",
        params={"subject_type": "shipment", "subject_id": s.id},
        headers=ws.headers(),
    )
    assert audit.status_code == 200, audit.text
    entry = next(e for e in audit.json()["items"] if "signatory_name" in e["changes"])
    assert entry["action"] == "update"
    assert entry["changes"]["signatory_name"] == {"from": None, "to": "A. Person"}
    assert entry["changes"]["lines.1.technical_name"] == {"from": None, "to": "ethyl acetate"}
    assert entry["changes"]["lines.2.net_quantity_unit"] == {"from": None, "to": "LTR"}
    assert "DG declaration changed" in entry["summary"]
    events = await sql(
        ws,
        "SELECT payload FROM domain_events WHERE subject_id = :i AND type = :t",
        i=uuid.UUID(s.id),
        t="shipment.dg_declaration_updated",
    )
    assert len(events) == 1
    assert events[0][0]["version"] == 2
    assert {"signatory_name", "lines.1.technical_name"} <= set(events[0][0]["fields"])

    # Nothing changes, nothing is bumped.
    same = await put_dg(client, ws, s.id, {"signatory_name": "A. Person"}, 2)
    assert (same.status_code, same.json()["version"]) == (200, 2)
    # A blank text or null clears a field; the declaration is incomplete again.
    r = await put_dg(
        client,
        ws,
        s.id,
        {"place_of_signing": "  ", "lines": [{"line_id": s.nos_line, "technical_name": None}]},
        2,
    )
    dg = r.json()
    assert dg["version"] == 3
    assert dg["place_of_signing"] is None
    assert dg["missing"] == ["place_of_signing", "lines.1.technical_name"]
    # Fields left out keep their values.
    assert dg["lines"][1]["net_quantity"] == "1500.5000"
    assert dg["signatory_name"] == "A. Person"


async def test_ac3_no_dg_and_unknown_line(client: httpx.AsyncClient, ws: Workspace) -> None:
    plain = str((await make_shipment(client, ws))["id"])
    await add_line(client, ws, plain, product_id=await product(client, ws, None))
    r = await get_dg(client, ws, plain)
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == "no_dg_lines"
    r = await put_dg(client, ws, plain, HEADER, 1)
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "no_dg_lines"
    rows = await sql(
        ws, "SELECT count(*) FROM dg_declarations WHERE shipment_id = :s", s=uuid.UUID(plain)
    )
    assert rows[0][0] == 0

    s = await dg_shipment(client, ws)
    await get_dg(client, ws, s.id)
    for line_id in (NIL, s.plain_line):
        r = await put_dg(
            client, ws, s.id, {**HEADER, "lines": [{"line_id": line_id, "technical_name": "x"}]}, 1
        )
        assert r.status_code == 422, r.text
        assert r.json()["details"] == {"code": "dg_line_unknown", "line_id": line_id}
    # Nothing was stored.
    dg = (await get_dg(client, ws, s.id)).json()
    assert (dg["version"], dg["signatory_name"]) == (1, None)


@pytest.mark.parametrize(
    ("line", "field"),
    [
        ({"net_quantity": "10"}, "net_quantity_unit"),
        ({"net_quantity_unit": "KGM"}, "net_quantity"),
        ({"net_quantity": "10", "net_quantity_unit": "MTR"}, "net_quantity_unit"),
        ({"net_quantity": "10", "net_quantity_unit": "ton"}, "net_quantity_unit"),
    ],
)
async def test_line_values_are_validated(
    client: httpx.AsyncClient, ws: Workspace, line: dict[str, Any], field: str
) -> None:
    s = await dg_shipment(client, ws)
    await get_dg(client, ws, s.id)
    r = await put_dg(client, ws, s.id, {"lines": [{"line_id": s.acetone_line, **line}]}, 1)
    assert r.status_code == 422, r.text
    assert r.json()["details"] == {
        "code": "dg_line_invalid",
        "line_id": s.acetone_line,
        "field": field,
    }
    assert (await get_dg(client, ws, s.id)).json()["version"] == 1


async def test_schema_refuses_floats_and_unknown_fields(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await dg_shipment(client, ws)
    await get_dg(client, ws, s.id)
    for body in (
        {"lines": [{"line_id": s.acetone_line, "net_quantity": 1.5, "net_quantity_unit": "KGM"}]},
        {"status": "final"},
        {"document_id": NIL},
        {"emergency_contact_phone": "ring the desk"},
        {"signatory_name": "x" * 121},
    ):
        r = await put_dg(client, ws, s.id, body, 1)
        assert r.status_code == 422, (body, r.text)
    assert (await get_dg(client, ws, s.id)).json()["version"] == 1


async def test_ac6_concurrency_tenant_permissions(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    s = await dg_shipment(client, ws)
    await get_dg(client, ws, s.id)
    body = {"signatory_name": "A. Person"}
    assert (await put_dg(client, ws, s.id, body, None)).status_code == 428
    assert (await put_dg(client, ws, s.id, body, "garbage")).status_code == 412
    assert (await put_dg(client, ws, s.id, body, 1)).status_code == 200
    stale = await put_dg(client, ws, s.id, {"signatory_name": "B. Person"}, 1)
    assert stale.status_code == 412
    assert stale.json()["details"]["current_version"] == 2
    assert (await get_dg(client, ws, s.id)).json()["signatory_name"] == "A. Person"
    # A viewer reads but can't write; another workspace sees nothing.
    viewer = await ws.add_member(Role.VIEWER)
    assert (await get_dg(client, ws, s.id, headers=viewer)).status_code == 200
    r = await put_dg(client, ws, s.id, {"signatory_name": "C"}, 2, headers=viewer)
    assert r.status_code == 403
    assert (await get_dg(client, other_ws, s.id)).status_code == 404
    assert (await put_dg(client, other_ws, s.id, body, 2)).status_code == 404
    assert (await get_dg(client, ws, NIL)).status_code == 404
    assert (await put_dg(client, ws, NIL, body, 1)).status_code == 404
    # The other workspace's own rows don't show the declaration either (RLS).
    rows = await sql(
        other_ws, "SELECT count(*) FROM dg_declarations WHERE shipment_id = :s", s=uuid.UUID(s.id)
    )
    assert rows[0][0] == 0
    assert (await get_dg(client, ws, s.id)).json()["signatory_name"] == "A. Person"


async def test_two_first_reads_at_once_end_with_one_declaration(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await dg_shipment(client, ws)
    first, second = await asyncio.gather(get_dg(client, ws, s.id), get_dg(client, ws, s.id))
    assert first.status_code == second.status_code == 200
    assert first.json()["version"] == second.json()["version"] == 1
    rows = await sql(
        ws, "SELECT count(*) FROM dg_declarations WHERE shipment_id = :s", s=uuid.UUID(s.id)
    )
    assert rows[0][0] == 1
