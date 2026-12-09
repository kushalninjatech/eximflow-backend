"""`GET /country-packs/{code}` returns the pack framework v2 facts (ADR 0230), without a database:
the real `CountryPackService` runs over in-memory repositories and auth is overridden."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_country_pack_service, get_current_user
from app.core import clock
from app.core.constants import ActorType, Role
from app.core.exceptions import PROBLEM_MEDIA_TYPE
from app.core.permissions import permissions_for
from app.core.tenancy import TenantContext
from app.schemas.auth import CurrentUser
from app.services.country_pack_service import CountryPackService
from tests.openapi_spec import openapi_spec

PACKS = "/api/v1/country-packs"
NOW = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)


class Enabled:
    def __init__(self, codes: list[str]) -> None:
        self._codes = codes

    async def codes(self) -> list[str]:
        return list(self._codes)


class Tenants:
    def __init__(self, country: str) -> None:
        self._tenant = SimpleNamespace(country=country, timezone="Asia/Kolkata")

    async def get(self, _tenant_id: uuid.UUID) -> Any:
        return self._tenant


def user(role: Role) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        email="someone@example.test",
        permissions=permissions_for(role),
    )


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


@pytest.fixture(autouse=True)
def service(app: FastAPI) -> None:
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())
    built = CountryPackService(
        ctx,
        Enabled(["DE"]),  # type: ignore[arg-type]
        Tenants("IN"),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]  # reads write no audit
        None,  # type: ignore[arg-type]
    )
    app.dependency_overrides[get_country_pack_service] = lambda: built
    app.dependency_overrides[get_current_user] = lambda: user(Role.VIEWER)


async def read(client: httpx.AsyncClient, code: str) -> dict[str, Any]:
    r = await client.get(f"{PACKS}/{code}")
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


async def test_viewer_reads_india_with_verbatim_legend_and_provenance(
    client: httpx.AsyncClient,
) -> None:
    pack = await read(client, "IN")
    assert (pack["code"], pack["home"]) == ("IN", True)
    lut = next(t for t in pack["tax_treatments"] if t["code"] == "EXPORT_LUT")
    assert lut["legend"].startswith("SUPPLY MEANT FOR EXPORT/SUPPLY TO SEZ UNIT")
    assert (lut["legend_verbatim"], lut["status"], lut["verify"], lut["current"]) == (
        True,
        "verified",
        None,
        True,
    )
    assert lut["sources"][0].startswith("https://gstcouncil.gov.in/")
    assert lut["required_registrations"] == ["LUT"]
    assert lut["destinations"] == ["abroad", "special_zone"]
    evidence = lut["evidence"]
    assert (evidence["status"], evidence["deadline"]["months"]) == ("to_verify", 3)
    assert evidence["verify"]
    irn = pack["e_invoice"][0]
    assert (irn["code"], irn["covers_exports"]) == ("IRN", True)
    # #346 dated the earlier phases; the ₹5 cr phase (from 2023-08-01) is one of them.
    assert "50000000.0000" in {ph["threshold"] for ph in irn["phases"]}
    levies = pack["customs_value"][0]["levies"]
    assert [(lv["code"], lv["base"], lv["rate"]) for lv in levies] == [
        ("BCD", ["VALUE"], None),
        ("SWS", ["BCD"], "10"),
        ("IGST", ["VALUE", "BCD", "SWS"], None),
    ]
    assert pack["residency"]["suggested_cells"] == ["in-1"]
    assert pack["calendar"][0]["weekend"] == ["sat", "sun"]
    assert pack["numbering"][0]["max_length"] == 16
    assert pack["document_languages"] == []


async def test_us_detail_has_the_dcs_filings_and_fob_value(client: httpx.AsyncClient) -> None:
    pack = await read(client, "us")
    dcs = pack["tax_treatments"][0]
    assert (dcs["kind"], dcs["effect"], dcs["legend_required"]) == ("export_control", None, True)
    assert dcs["legend"].endswith("U.S. law and regulations.")
    assert pack["customs_value"][0]["basis"] == "FOB"
    isf = next(f for f in pack["advance_filings"] if f["code"] == "ISF")
    assert isf["deadlines"][0] == {
        "mode": "sea",
        "variant": "default",
        "condition": None,
        "event": "loading",
        "hours_before": 24,
        "end_of_day_offset": None,
        "origins": [],
        "rule": isf["deadlines"][0]["rule"],
    }
    assert {r["code"] for r in pack["retention"]} >= {"CUSTOMS_ENTRY_RECORDS", "EXPORT_RECORDS"}


async def test_member_state_gets_union_rows_and_its_own(client: httpx.AsyncClient) -> None:
    de = await read(client, "DE")
    assert (de["code"], de["enabled"]) == ("EU", True)
    assert {r["member_state"] for r in de["retention"]} == {None, "DE"}
    assert de["calendar"][0]["holiday_country"] == "DE"
    rules = {r["code"]: r for r in de["residency"]["rules"]}
    assert rules["BOOKS_LOCATION"]["records_in_country"] is True
    eu = await read(client, "EU")
    assert {r["member_state"] for r in eu["retention"]} >= {None, "DE", "FR", "NL"}
    assert eu["calendar"][0]["holiday_country"] is None


async def test_future_phases_and_windows_report_current(client: httpx.AsyncClient) -> None:
    vn = await read(client, "VN")
    assert vn["tax_treatments"][0]["effective_from"] == "2025-07-01"
    assert vn["tax_treatments"][0]["current"] is True
    deadline = vn["e_invoice"][0]["issue_deadline"]
    assert (deadline["days"], deadline["day_count"], deadline["start"]) == (
        1,
        "working",
        "customs_clearance",
    )
    ae = await read(client, "AE")
    assert [p["starts"] for p in ae["e_invoice"][0]["phases"]] == [
        "2027-01-01",
        "2027-07-01",
        "2027-10-01",
    ]


async def test_global_pack_states_no_facts(client: httpx.AsyncClient) -> None:
    pack = await read(client, "_global")
    for field in (
        "tax_treatments",
        "e_invoice",
        "retention",
        "customs_value",
        "advance_filings",
        "calendar",
        "document_languages",
        "numbering",
    ):
        assert pack[field] == [], field
    assert pack["residency"] is None


@pytest.mark.parametrize("code", ["ZZ", "AQ", "BV", "HM", "UM"])
async def test_unknown_code_is_a_404_problem(client: httpx.AsyncClient, code: str) -> None:
    r = await client.get(f"{PACKS}/{code}")
    assert r.status_code == 404
    assert r.headers["content-type"] == PROBLEM_MEDIA_TYPE
    body = r.json()
    assert body["type"].endswith("/not-found")
    assert code in body["detail"]


async def test_badly_shaped_code_is_a_422_problem(client: httpx.AsyncClient) -> None:
    r = await client.get(f"{PACKS}/USA")
    assert r.status_code == 422
    assert r.headers["content-type"] == PROBLEM_MEDIA_TYPE


@pytest.mark.parametrize("role", list(Role))
async def test_every_role_reads_packs(app: FastAPI, client: httpx.AsyncClient, role: Role) -> None:
    app.dependency_overrides[get_current_user] = lambda: user(role)
    assert (await client.get(f"{PACKS}/IN")).status_code == 200


async def test_openapi_types_the_facts(app: FastAPI) -> None:
    spec = openapi_spec()
    op = spec["paths"]["/api/v1/country-packs/{code}"]["get"]
    assert op["x-screens"] == ["SET-11"]
    detail = spec["components"]["schemas"]["CountryPackDetail"]["properties"]
    for field in ("tax_treatments", "e_invoice", "retention", "customs_value", "residency"):
        assert field in detail, field
    status = spec["components"]["schemas"]["FactStatus"]
    assert status["enum"] == ["verified", "to_verify"]
