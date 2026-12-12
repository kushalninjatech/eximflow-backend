"""Pack tiers through the API on a real database (ADR 0300): `GET /country-packs` gives every
pack its tier, label and verification counts; `GET /country-packs/{code}` adds the eleven tier
rows. The values are the ones `pack_tier` computes from the pack's data; the fields the settings
screen already reads are still there."""

from __future__ import annotations

from collections.abc import Iterator

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from app.packs.coverage import TIER_LABELS, TierRow
from app.packs.registry import get_pack
from app.services.country_pack_service import tier_of
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import PACKS, get
from tests.integration.payments.support import NOW

TIER_FIELDS = {"tier", "tier_label", "facts_verified", "facts_to_verify"}
# What SET-11 read before tiers existed (ADR 0105, 0127): still returned, unchanged.
SUMMARY_FIELDS = {
    "code",
    "name",
    "default_currency",
    "home",
    "enabled",
    "realises_proceeds",
    "incentive_programmes",
    "parameters",
    "capabilities",
}
DETAIL_FIELDS = SUMMARY_FIELDS | {
    "tax_treatments",
    "e_invoice",
    "retention",
    "customs_value",
    "advance_filings",
    "calendar",
    "residency",
    "document_languages",
    "numbering",
    "export_control_regimes",  # --- #109 export-control contracts (ADR 0284)
    "fiscal_year_start_month",
    "tariff",
    "tax_ids",
    "declarations",
    "registrations",
    "customs_systems",
    "programmes",
    "realisation",
    "remittance",
    "parameters_list",
    "notes",
    "sources",
}


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


def expected_summary(code: str) -> dict[str, object]:
    found = tier_of(get_pack(code))
    return {
        "tier": found.tier.value,
        "tier_label": TIER_LABELS[found.tier],
        "facts_verified": found.facts_verified,
        "facts_to_verify": found.facts_to_verify,
    }


async def test_list_gives_every_pack_its_tier(client: httpx.AsyncClient, ws: Workspace) -> None:
    viewer = await ws.add_member(Role.VIEWER)
    packs = await get(client, PACKS, viewer)
    assert len(packs["items"]) >= 18
    for item in packs["items"]:
        assert set(item) == SUMMARY_FIELDS | TIER_FIELDS, item["code"]
        assert {k: item[k] for k in TIER_FIELDS} == expected_summary(item["code"]), item["code"]
        assert item["tier"] in {"deep", "standard", "basic"}
        assert item["tier_label"] in {"Deep", "Standard", "Basic"}
        assert "tier_rows" not in item
    india = next(i for i in packs["items"] if i["code"] == "IN")
    assert (india["tier"], india["tier_label"]) == ("deep", "Deep")
    assert india["facts_verified"] > 0
    assert india["facts_to_verify"] > 0


async def test_detail_adds_the_tier_rows_for_every_pack(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    listed = await get(client, PACKS, ws.headers())
    codes = [i["code"] for i in listed["items"]] + ["_global", "DE"]
    for code in codes:
        pack = await get(client, f"{PACKS}/{code}", ws.headers())
        assert set(pack) == DETAIL_FIELDS | TIER_FIELDS | {"tier_rows"}, code
        assert {k: pack[k] for k in TIER_FIELDS} == expected_summary(code), code
        assert [r["row"] for r in pack["tier_rows"]] == [r.value for r in TierRow]
        expected = [
            {"row": r.row.value, "depth": r.depth.value, "basis": r.basis, "missing": r.missing}
            for r in tier_of(get_pack(code)).rows
        ]
        assert pack["tier_rows"] == expected, code
        for r in pack["tier_rows"]:
            assert (r["missing"] is None) == (r["depth"] == "deep"), (code, r)


async def test_detail_explains_a_pack_below_deep(client: httpx.AsyncClient, ws: Workspace) -> None:
    jp = await get(client, f"{PACKS}/JP", ws.headers())
    assert jp["tier"] != "deep"
    gaps = [r for r in jp["tier_rows"] if r["missing"]]
    assert gaps
    assert all(r["depth"] in {"standard", "basic"} for r in gaps)
    tax_ids = next(r for r in jp["tier_rows"] if r["row"] == "tax_ids")
    assert tax_ids == {
        "row": "tax_ids",
        "depth": "deep",
        "basis": "Published check digit: CORPORATE_NUMBER.",
        "missing": None,
    }


async def test_member_state_detail_matches_the_list(
    client: httpx.AsyncClient, other_ws: Workspace
) -> None:
    listed = await get(client, PACKS, other_ws.headers())
    eu = next(i for i in listed["items"] if i["code"] == "EU")
    de = await get(client, f"{PACKS}/DE", other_ws.headers())
    assert de["code"] == "EU"
    assert de["home"] is True
    assert {k: de[k] for k in TIER_FIELDS} == expected_summary("DE")
    assert eu["tier"] in {"deep", "standard", "basic"}


async def test_tiers_need_a_signed_in_member(client: httpx.AsyncClient) -> None:
    assert (await client.get(PACKS)).status_code == 401
    assert (await client.get(f"{PACKS}/IN")).status_code == 401
