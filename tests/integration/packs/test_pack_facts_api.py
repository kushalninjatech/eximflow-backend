"""Pack framework v2 facts through the API on a real database (ADR 0230; G1 acceptance): the Deep
packs IN, EU and US return tax treatments, retention rows, value basis, calendar and residency
notes with their provenance; any member reads them; unknown codes are a 404 problem; every
document type a pack names exists in the registry."""

from __future__ import annotations

from collections.abc import Iterator

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from app.core.exceptions import PROBLEM_MEDIA_TYPE
from app.packs.registry import get_pack, list_packs
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import PACKS, get, rows
from tests.integration.payments.support import NOW
from tests.packs.pack_contents import document_types


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


@pytest.mark.parametrize("code", ["IN", "EU", "US"])
async def test_deep_packs_return_the_g1_facts(
    client: httpx.AsyncClient, ws: Workspace, code: str
) -> None:
    viewer = await ws.add_member(Role.VIEWER)
    pack = await get(client, f"{PACKS}/{code}", viewer)
    assert pack["code"] == code
    for field in ("tax_treatments", "retention", "customs_value", "calendar", "advance_filings"):
        assert pack[field], (code, field)
    assert pack["residency"]["suggested_cells"]
    assert pack["residency"]["rules"]
    facts = [
        *pack["tax_treatments"],
        *pack["retention"],
        *pack["customs_value"],
        *pack["calendar"],
        *pack["advance_filings"],
        *pack["residency"]["rules"],
    ]
    for fact in facts:
        assert fact["sources"], fact
        assert fact["status"] in {"verified", "to_verify"}
        assert (fact["status"] == "to_verify") == (fact["verify"] is not None)


async def test_india_invoice_legend_and_value_basis(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    pack = await get(client, f"{PACKS}/IN", ws.headers())
    lut = next(t for t in pack["tax_treatments"] if t["code"] == "EXPORT_LUT")
    assert lut["legend"] == get_pack("IN").tax_treatments[0].legend
    assert (lut["status"], lut["legend_verbatim"], lut["current"]) == ("verified", True, True)
    assert pack["customs_value"][0]["basis"] == "CIF"
    assert pack["home"] is True


async def test_a_german_workspace_sees_german_rows(
    client: httpx.AsyncClient, other_ws: Workspace
) -> None:
    pack = await get(client, f"{PACKS}/DE", other_ws.headers())
    assert (pack["code"], pack["home"]) == ("EU", True)
    ten_years = [r for r in pack["retention"] if r["years"] == 10]
    assert [(r["code"], r["member_state"]) for r in ten_years] == [
        ("BOOKS_AND_CUSTOMS_DOCUMENTS", "DE")
    ]
    assert pack["calendar"][0]["holiday_country"] == "DE"
    assert pack["residency"]["suggested_cells"] == ["eu-1"]


@pytest.mark.parametrize("code", ["ZZ", "AQ", "UM"])
async def test_unknown_pack_is_a_404_problem(
    client: httpx.AsyncClient, ws: Workspace, code: str
) -> None:
    viewer = await ws.add_member(Role.VIEWER)
    r = await client.get(f"{PACKS}/{code}", headers=viewer)
    assert r.status_code == 404
    assert r.headers["content-type"] == PROBLEM_MEDIA_TYPE
    assert r.json()["type"].endswith("/not-found")


async def test_pack_document_types_exist(ws: Workspace) -> None:
    registry = {code for (code,) in await rows(ws, "SELECT code FROM document_types")}
    named = {code for pack in list_packs() for code in document_types(pack)}
    assert named
    assert named <= registry, sorted(named - registry)
