"""The IGST pre-check per GSTIN (#919): an entity with several GSTINs checks each claim against
the upload of its own exporter GSTIN. Synthetic data only."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core import clock
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.masters.support import location
from tests.integration.payments.money_support import ctx
from tests.integration.payments.support import API, NOW, ok
from tests.integration.tax_returns.test_tax_returns_api import (
    CHECKS,
    UPLOADS,
    check,
    igst_claim,
    line_for,
    register,
    second_entity,
    upload,
)
from tests.packs.gstr1_samples import GSTIN, OTHER_GSTIN, dump, gstr1

THIRD_GSTIN = "29AAACE1234F1Z4"


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def sql(ws: Workspace, statement: str, **params: Any) -> None:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(text(statement), params)


async def declare_gstin(ws: Workspace, made: dict[str, Any], gstin: str) -> None:
    await sql(
        ws,
        "UPDATE customs_declarations SET data = data || jsonb_build_object('gstin', CAST(:g AS text))"
        " WHERE id = :id",
        g=gstin,
        id=made["sb"]["id"],
    )


def by_claim(result: dict[str, Any]) -> dict[str | None, dict[str, Any]]:
    return {r["claim_id"]: r for r in result["rows"]}


async def test_each_claim_matches_its_own_gstin(client: httpx.AsyncClient, ws: Workspace) -> None:
    await register(ws, GSTIN)
    await register(ws, OTHER_GSTIN)
    a = await igst_claim(client, ws)
    b = await igst_claim(client, ws, issue_date="2026-11-10", sb_date="2026-11-12")
    await declare_gstin(ws, a, GSTIN)
    await declare_gstin(ws, b, OTHER_GSTIN)
    ok(await upload(client, ws.headers(), dump(gstr1(line_for(a)))), 201)
    ok(await upload(client, ws.headers(), dump(gstr1(line_for(b), gstin=OTHER_GSTIN))), 201)
    result = await check(client, ws.headers())
    rows = by_claim(result)
    assert rows[a["claim"]["id"]]["status"] == "matched"
    assert rows[b["claim"]["id"]]["status"] == "matched"
    assert (rows[a["claim"]["id"]]["gstin"], rows[a["claim"]["id"]]["gstin_source"]) == (
        GSTIN,
        "shipping_bill",
    )
    assert rows[b["claim"]["id"]]["gstin"] == OTHER_GSTIN
    assert result["counts"]["not_in_records"] == 0
    assert len(result["uploads"]) == 2
    assert result["tax_id"] is None
    # ?tax_id= limits the check and the list of uploads.
    only = await check(client, ws.headers(), tax_id=OTHER_GSTIN.lower())
    assert [r["claim_id"] for r in only["rows"]] == [b["claim"]["id"]]
    assert only["tax_id"] == OTHER_GSTIN
    listed = ok(await client.get(UPLOADS, params={"tax_id": GSTIN}, headers=ws.headers()))
    assert [u["tax_id"] for u in listed["items"]] == [GSTIN]
    both = ok(await client.get(UPLOADS, headers=ws.headers()))
    assert len(both["items"]) == 2


async def test_claim_of_a_gstin_without_an_upload(client: httpx.AsyncClient, ws: Workspace) -> None:
    await register(ws, GSTIN)
    await register(ws, OTHER_GSTIN)
    a = await igst_claim(client, ws)
    b = await igst_claim(client, ws, issue_date="2026-11-10", sb_date="2026-11-12")
    await declare_gstin(ws, a, GSTIN)
    await declare_gstin(ws, b, OTHER_GSTIN)
    ok(await upload(client, ws.headers(), dump(gstr1(line_for(a), line_for(b)))), 201)
    result = await check(client, ws.headers())
    rows = by_claim(result)
    assert rows[a["claim"]["id"]]["status"] == "matched"
    # b's line sits in the other GSTIN's return: it is not b's return.
    assert rows[b["claim"]["id"]]["status"] == "no_return_uploaded"
    assert rows[b["claim"]["id"]]["line"] is None
    assert result["counts"]["missing_from_return"] == 0
    assert [r["status"] for r in result["rows"]].count("not_in_records") == 1


async def test_invoice_location_then_only_registration(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await register(ws, GSTIN)
    await register(ws, OTHER_GSTIN)
    plant = await location(client, ws, code="PL-" + uuid.uuid4().hex[:4].upper(), kind="plant")
    await sql(
        ws,
        "UPDATE company_registrations SET location_id = :loc WHERE number = :n",
        loc=plant["id"],
        n=OTHER_GSTIN,
    )
    a = await igst_claim(client, ws)
    await sql(
        ws,
        "UPDATE sales_orders SET bill_from_location_id = :loc WHERE id = :id",
        loc=plant["id"],
        id=a["invoice"]["sales_order_id"],
    )
    ok(await upload(client, ws.headers(), dump(gstr1(line_for(a), gstin=OTHER_GSTIN))), 201)
    result = await check(client, ws.headers())
    [row] = result["rows"]
    assert (row["status"], row["gstin"], row["gstin_source"]) == (
        "matched",
        OTHER_GSTIN,
        "invoice_location",
    )
    assert result["gstin_source"] == "invoice_location"


async def test_single_gstin_entity_is_unchanged(client: httpx.AsyncClient, ws: Workspace) -> None:
    await register(ws, GSTIN)
    a = await igst_claim(client, ws)
    ok(await upload(client, ws.headers(), dump(gstr1(line_for(a)))), 201)
    result = await check(client, ws.headers())
    [row] = result["rows"]
    assert (row["status"], row["gstin"], row["gstin_source"]) == (
        "matched",
        GSTIN,
        "only_registration",
    )
    assert result["tax_id"] == GSTIN
    assert len(result["uploads"]) == 1


async def test_unknown_gstin_pools_the_uploads(client: httpx.AsyncClient, ws: Workspace) -> None:
    await register(ws, GSTIN)
    await register(ws, OTHER_GSTIN)
    a = await igst_claim(client, ws)  # no GSTIN on the bill, no branch, two registrations
    ok(await upload(client, ws.headers(), dump(gstr1(line_for(a), gstin=OTHER_GSTIN))), 201)
    ok(await upload(client, ws.headers(), dump(gstr1(fp="112026"))), 201)
    result = await check(client, ws.headers())
    [row] = result["rows"]
    assert (row["status"], row["gstin"], row["gstin_source"]) == ("matched", None, "pooled")
    assert result["gstin_source"] == "pooled"
    # With ?tax_id= a pooled claim is not part of the check.
    assert (await check(client, ws.headers(), tax_id=GSTIN))["rows"] == []


async def test_check_url_is_unchanged(client: httpx.AsyncClient, ws: Workspace) -> None:
    await register(ws, GSTIN)
    r = await client.get(
        CHECKS, params={"kind_code": "IN_GSTR1", "period": "2026-11"}, headers=ws.headers()
    )
    assert r.status_code == 200
    assert API in CHECKS


async def test_declared_gstin_must_be_a_registration_of_the_entity(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await register(ws, GSTIN)
    await register(ws, OTHER_GSTIN)
    a = await igst_claim(client, ws)
    b = await igst_claim(client, ws, issue_date="2026-11-10", sb_date="2026-11-12")
    await declare_gstin(ws, a, THIRD_GSTIN)  # not ours
    await declare_gstin(ws, b, GSTIN)
    ok(await upload(client, ws.headers(), dump(gstr1(line_for(a), line_for(b)))), 201)
    rows = by_claim(await check(client, ws.headers()))
    # a's declared GSTIN is ignored: no branch, two registrations -> pooled, matched anywhere.
    assert (rows[a["claim"]["id"]]["status"], rows[a["claim"]["id"]]["gstin_source"]) == (
        "matched",
        "pooled",
    )
    assert rows[b["claim"]["id"]]["gstin_source"] == "shipping_bill"
    # Another entity's GSTIN is no better.
    other = await second_entity(client, ws)
    await register(ws, THIRD_GSTIN, entity_id=other)
    rows = by_claim(await check(client, ws.headers()))
    assert rows[a["claim"]["id"]]["gstin_source"] == "pooled"


async def test_declared_gstin_is_normalised(client: httpx.AsyncClient, ws: Workspace) -> None:
    await register(ws, GSTIN)
    await register(ws, OTHER_GSTIN)
    a = await igst_claim(client, ws)
    await declare_gstin(ws, a, f"  {OTHER_GSTIN.lower()} ")
    ok(await upload(client, ws.headers(), dump(gstr1(line_for(a), gstin=OTHER_GSTIN))), 201)
    [row] = (await check(client, ws.headers()))["rows"]
    assert (row["status"], row["gstin"], row["gstin_source"]) == (
        "matched",
        OTHER_GSTIN,
        "shipping_bill",
    )


async def test_pooled_claim_matching_nothing_is_missing(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await register(ws, GSTIN)
    await register(ws, OTHER_GSTIN)
    a = await igst_claim(client, ws)
    ok(await upload(client, ws.headers(), dump(gstr1(gstin=OTHER_GSTIN))), 201)
    [row] = (await check(client, ws.headers()))["rows"]
    assert (row["status"], row["gstin_source"]) == ("missing_from_return", "pooled")
    assert row["claim_id"] == a["claim"]["id"]


async def test_tax_id_without_upload_echoes_it(client: httpx.AsyncClient, ws: Workspace) -> None:
    await register(ws, GSTIN)
    result = await check(client, ws.headers(), tax_id=GSTIN.lower())
    assert (result["tax_id"], result["gstin"], result["rows"]) == (GSTIN, GSTIN, [])
