"""Origin worksheets over HTTP (ORG-01, ADR 0287) against the synthetic test agreement: the
result computed and stored on create and on every edit, confirm locking a pass, an edit of a
confirmed worksheet creating the next revision and archiving the old one, the 422 refusals,
If-Match and idempotency, audit and events, permissions and tenant isolation. Synthetic data."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select

from app.api.deps import get_origin_agreements
from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.origin import OriginWorksheet
from app.rules.origin.loader import AgreementCatalog
from app.rules.origin.model import Agreement
from tests.integration.conftest import Workspace
from tests.integration.documents.conftest import uploaded
from tests.integration.origin.conftest import (
    API,
    SYNTHETIC,
    error_code,
    if_match,
    make_party,
    make_product,
    ok,
)
from tests.integration.payments.money_support import ctx

NOW = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
AGREEMENTS = f"{API}/origin/agreements"
WORKSHEETS = f"{API}/origin-worksheets"


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


def methanol(**kw: Any) -> dict[str, Any]:
    """The ticket's example: HS 2905.11 FOB USD 100,000; non-originating HS 2711.21 USD 40,000."""
    body: dict[str, Any] = {
        "agreement_code": "SYNTH-FTA",
        "price_basis": "FOB",
        "price_amount": "100000",
        "price_currency": "USD",
        "inputs": [
            {
                "description": "Natural gas feedstock",
                "hs_code": "2711.21",
                "origin": "QA",
                "value": "40000",
                "currency": "USD",
            }
        ],
    }
    body.update(kw)
    return body


def failing_inputs() -> list[dict[str, Any]]:
    # Same heading as the product and 70 % of the price: neither CTH nor 40 % RVC.
    return [
        {"description": "Crude methanol", "hs_code": "290519", "origin": "CN", "value": "70000"}
    ]


async def create(
    client: httpx.AsyncClient,
    ws: Workspace,
    product_id: str,
    body: dict[str, Any] | None = None,
    *,
    headers: dict[str, str] | None = None,
    code: int = 201,
) -> httpx.Response:
    r = await client.post(
        f"{API}/products/{product_id}/origin-worksheets",
        json=body if body is not None else methanol(),
        headers=headers or ws.headers(),
    )
    assert r.status_code == code, r.text
    return r


async def made(
    client: httpx.AsyncClient, ws: Workspace, body: dict[str, Any] | None = None
) -> dict[str, Any]:
    product_id = await make_product(client, ws)
    return ok(await create(client, ws, product_id, body), 201)


async def patch(
    client: httpx.AsyncClient,
    ws: Workspace,
    sheet: dict[str, Any],
    body: dict[str, Any],
    *,
    version: int | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    base = headers or ws.headers()
    return await client.patch(
        f"{WORKSHEETS}/{sheet['id']}",
        json=body,
        headers=if_match(base, sheet["version"] if version is None else version),
    )


async def confirm(
    client: httpx.AsyncClient,
    ws: Workspace,
    sheet: dict[str, Any],
    *,
    version: int | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    base = headers or ws.headers()
    return await client.post(
        f"{WORKSHEETS}/{sheet['id']}/confirm",
        headers=if_match(base, sheet["version"] if version is None else version),
    )


async def row(ws: Workspace, sheet_id: str) -> OriginWorksheet:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        found = await s.get(OriginWorksheet, uuid.UUID(sheet_id))
        assert found is not None
        return found


async def audit(ws: Workspace, sheet_id: str) -> list[AuditLog]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        stmt = select(AuditLog).where(AuditLog.subject_id == uuid.UUID(sheet_id))
        return list((await s.execute(stmt.order_by(AuditLog.created_at))).scalars().all())


async def events(ws: Workspace, sheet_id: str) -> list[DomainEvent]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        stmt = select(DomainEvent).where(DomainEvent.subject_id == uuid.UUID(sheet_id))
        return list((await s.execute(stmt.order_by(DomainEvent.created_at))).scalars().all())


# ================================================================ agreements


async def test_agreements_list_the_synthetic_agreement(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    viewer = await ws.add_member(Role.VIEWER)
    items = ok(await client.get(AGREEMENTS, headers=viewer))
    synthetic = next(a for a in items if a["code"] == "SYNTH-FTA")
    assert synthetic["name"] == "Synthetic test agreement"
    assert synthetic["parties"] == ["IN", "EU"]
    assert synthetic["status"] == "to_verify"
    assert synthetic["de_minimis_pct"] == "10"


async def test_production_offers_no_test_agreement(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace
) -> None:
    app.dependency_overrides.pop(get_origin_agreements)
    items = ok(await client.get(AGREEMENTS, headers=ws.headers()))
    assert "SYNTH-FTA" not in {a["code"] for a in items}
    product_id = await make_product(client, ws)
    r = await create(client, ws, product_id, code=422)
    assert error_code(r) == "origin_agreement_unknown"


# ================================================================ AC4: compute and store


async def test_create_computes_and_stores_the_result(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    product_id = await make_product(client, ws)
    r = await create(client, ws, product_id)
    sheet = r.json()
    assert r.headers["ETag"] == 'W/"1"'
    assert sheet["product_id"] == product_id
    assert sheet["agreement_name"] == "Synthetic test agreement"
    # The HS code comes from the product.
    assert sheet["hs_code"] == "29051100"
    assert sheet["price_amount"] == "100000.0000"
    assert sheet["valid_from"] == "2026-12-04"
    assert sheet["inputs"][0]["hs_code"] == "271121"
    assert sheet["inputs"][0]["value"] == "40000.0000"
    assert sheet["result_status"] == "pass"
    result = sheet["result"]
    assert result["status"] == "pass"
    assert result["rule"] == "CTH_OR_RVC"
    assert result["rvc_pct"] == "60.00"
    assert result["threshold_pct"] == "40"
    assert result["tariff_shift_ok"] is True
    assert result["de_minimis_used"] is False
    assert result["inputs"][0]["index"] == 0
    assert result["inputs"][0]["originating"] is False
    assert result["inputs"][0]["shift_ok"] is True
    assert "heading 2711 → 2905" in result["inputs"][0]["note"]
    assert result["explanation"]
    assert (sheet["locked"], sheet["revision_no"], sheet["version"]) == (False, 1, 1)
    stored = await row(ws, sheet["id"])
    assert stored.result_status == "pass"
    assert stored.result["rvc_pct"] == "60.00"
    assert stored.inputs[0]["currency"] == "USD"


async def test_national_hs_digits_of_a_non_party_schedule_are_dropped(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    body = {
        "sku": f"MEOH-{uuid.uuid4().hex[:6]}",
        "name": "Methanol (synthetic)",
        "category": "chemicals",
        "unit": "KGM",
        "hs_code": "29051100",
        "hs_country": "US",
    }
    product = ok(await client.post(f"{API}/products", json=body, headers=ws.headers()), 201)
    product_id = str(product["id"])
    sheet = ok(await create(client, ws, product_id), 201)
    # US national digits mean nothing under SYNTH-FTA (IN, EU): only the HS6 is used.
    assert sheet["hs_code"] == "290511"


async def test_create_takes_the_hs_code_given(client: httpx.AsyncClient, ws: Workspace) -> None:
    sheet = await made(client, ws, methanol(hs_code="2905.12"))
    assert sheet["hs_code"] == "290512"
    # 290512 has its own rule (RVC 50 %): the longest prefix wins.
    assert (sheet["result"]["rule"], sheet["result"]["hs_prefix"]) == ("RVC", "290512")


async def test_cumulation_input_counts_as_originating(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    inputs = [
        {"description": "Methanol from LK", "hs_code": "290519", "origin": "LK", "value": "70000"}
    ]
    sheet = await made(client, ws, methanol(inputs=inputs))
    assert sheet["result_status"] == "pass"
    assert sheet["result"]["inputs"][0]["originating"] is True


async def test_update_recomputes_and_stores_the_result(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sheet = await made(client, ws, methanol(inputs=failing_inputs()))
    assert sheet["result_status"] == "fail"
    r = await patch(client, ws, sheet, {"inputs": methanol()["inputs"]})
    updated = ok(r)
    assert r.headers["ETag"] == 'W/"2"'
    assert updated["id"] == sheet["id"]
    assert updated["result_status"] == "pass"
    assert updated["result"]["rvc_pct"] == "60.00"
    assert (await row(ws, sheet["id"])).result_status == "pass"
    entries = await audit(ws, sheet["id"])
    assert [e.action for e in entries] == ["create", "update"]
    assert entries[1].changes["result_status"] == {"from": "fail", "to": "pass"}
    assert "inputs" in entries[1].changes
    kinds = [e.type for e in await events(ws, sheet["id"])]
    assert kinds == ["origin_worksheet.created", "origin_worksheet.updated"]


async def test_update_of_the_price_recomputes(client: httpx.AsyncClient, ws: Workspace) -> None:
    # A same-heading input worth USD 30,000 fails CTH. At a price of 100,000 the value content is
    # 70 %; at 50,000 it is exactly 40 % (passes); at 45,000 it is 33.33 % (fails).
    inputs = [
        {"description": "Crude methanol", "hs_code": "290519", "origin": "CN", "value": "30000"}
    ]
    sheet = await made(client, ws, methanol(inputs=inputs))
    assert sheet["result"]["rvc_pct"] == "70.00"
    at_threshold = ok(await patch(client, ws, sheet, {"price_amount": "50000"}))
    assert (at_threshold["result_status"], at_threshold["result"]["rvc_pct"]) == ("pass", "40.00")
    below = ok(await patch(client, ws, at_threshold, {"price_amount": "45000"}))
    assert (below["result_status"], below["result"]["rvc_pct"]) == ("fail", "33.33")


async def test_update_without_changes_keeps_the_version(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sheet = await made(client, ws)
    same = ok(await patch(client, ws, sheet, {"price_basis": "FOB"}))
    assert same["version"] == 1
    assert [e.action for e in await audit(ws, sheet["id"])] == ["create"]


@pytest.mark.parametrize("body", [{}, {"price_basis": "FOB"}])
async def test_update_without_changes_keeps_a_confirmed_worksheet_locked(
    client: httpx.AsyncClient, ws: Workspace, body: dict[str, Any]
) -> None:
    sheet = await made(client, ws)
    done = ok(await confirm(client, ws, sheet))
    same = ok(await patch(client, ws, done, body))
    assert (same["id"], same["version"], same["revision_no"]) == (sheet["id"], 2, 1)
    assert same["locked"] is True
    assert same["confirmed_at"] == done["confirmed_at"]
    stored = await row(ws, sheet["id"])
    assert stored.archived_at is None
    assert [e.action for e in await audit(ws, sheet["id"])] == ["create", "approve"]
    everything = ok(
        await client.get(
            f"{API}/products/{sheet['product_id']}/origin-worksheets",
            params={"include_archived": "true"},
            headers=ws.headers(),
        )
    )
    assert [item["id"] for item in everything["items"]] == [sheet["id"]]


async def test_valid_to_can_be_set_and_cleared(client: httpx.AsyncClient, ws: Workspace) -> None:
    sheet = await made(client, ws, methanol(valid_from="2026-01-01", valid_to="2026-12-31"))
    assert (sheet["valid_from"], sheet["valid_to"]) == ("2026-01-01", "2026-12-31")
    cleared = ok(await patch(client, ws, sheet, {"valid_to": None}))
    assert cleared["valid_to"] is None


async def test_confirm_locks_a_passing_worksheet(client: httpx.AsyncClient, ws: Workspace) -> None:
    sheet = await made(client, ws)
    r = await confirm(client, ws, sheet)
    done = ok(r)
    assert r.headers["ETag"] == 'W/"2"'
    assert done["locked"] is True
    assert done["confirmed_at"] is not None
    assert done["decided_by"] == str(ws.owner_id)
    entries = await audit(ws, sheet["id"])
    assert entries[-1].action == "approve"
    assert "confirmed_at" in entries[-1].changes
    confirmed = [e for e in await events(ws, sheet["id"]) if e.type == "origin_worksheet.confirmed"]
    assert len(confirmed) == 1
    assert confirmed[0].payload["agreement_code"] == "SYNTH-FTA"


async def test_confirm_refuses_a_failing_worksheet(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sheet = await made(client, ws, methanol(inputs=failing_inputs()))
    r = await confirm(client, ws, sheet)
    assert r.status_code == 409
    assert error_code(r) == "origin_worksheet_not_passing"
    assert (await row(ws, sheet["id"])).confirmed_at is None


async def test_confirming_again_answers_409_even_with_the_old_etag(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sheet = await made(client, ws)
    ok(await confirm(client, ws, sheet))
    r = await confirm(client, ws, sheet, version=1)
    assert r.status_code == 409
    assert error_code(r) == "origin_worksheet_confirmed"


async def test_confirm_rechecks_against_the_agreement_as_it_is_now(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace
) -> None:
    sheet = await made(client, ws)
    synthetic = SYNTHETIC.get("SYNTH-FTA")
    assert synthetic is not None
    # The agreement's data changed: 2905 now needs 70 % value content and no heading change.
    stricter = Agreement.model_validate(
        {
            **synthetic.model_dump(),
            "psr": [{"hs_prefix": "2905", "rule": "RVC", "rvc_pct": "70"}],
        }
    )
    app.dependency_overrides[get_origin_agreements] = lambda: AgreementCatalog([stricter])
    r = await confirm(client, ws, sheet)
    assert r.status_code == 409
    assert error_code(r) == "origin_worksheet_not_passing"
    assert (await row(ws, sheet["id"])).confirmed_at is None


async def test_confirm_audits_a_result_that_changed_while_passing(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace
) -> None:
    sheet = await made(client, ws)
    synthetic = SYNTHETIC.get("SYNTH-FTA")
    assert synthetic is not None
    # Still passing, but on a different rule: the evidence confirmed is not what was stored.
    looser = Agreement.model_validate(
        {
            **synthetic.model_dump(),
            "psr": [{"hs_prefix": "2905", "rule": "RVC", "rvc_pct": "30"}],
        }
    )
    app.dependency_overrides[get_origin_agreements] = lambda: AgreementCatalog([looser])
    done = ok(await confirm(client, ws, sheet))
    assert done["result"] != sheet["result"]
    approve = (await audit(ws, sheet["id"]))[-1]
    assert approve.action == "approve"
    assert approve.changes["result"] == {"from": sheet["result"], "to": done["result"]}


async def test_confirm_without_a_result_change_audits_only_the_confirmation(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sheet = await made(client, ws)
    ok(await confirm(client, ws, sheet))
    approve = (await audit(ws, sheet["id"]))[-1]
    assert set(approve.changes) == {"confirmed_at"}


async def test_editing_a_confirmed_worksheet_creates_a_new_revision(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sheet = await made(client, ws)
    locked = ok(await confirm(client, ws, sheet))
    r = await patch(client, ws, locked, {"valid_to": "2027-12-31"})
    new = ok(r)
    assert new["id"] != sheet["id"]
    assert new["supersedes_id"] == sheet["id"]
    assert (new["revision_no"], new["version"], new["locked"]) == (2, 1, False)
    assert new["valid_to"] == "2027-12-31"
    assert new["result_status"] == "pass"
    assert r.headers["ETag"] == 'W/"1"'

    old = ok(await client.get(f"{WORKSHEETS}/{sheet['id']}", headers=ws.headers()))
    assert old["archived_at"] is not None
    assert old["locked"] is True
    assert old["valid_to"] is None  # the confirmed evidence is unchanged

    listed = ok(
        await client.get(
            f"{API}/products/{sheet['product_id']}/origin-worksheets", headers=ws.headers()
        )
    )
    assert [i["id"] for i in listed["items"]] == [new["id"]]
    everything = ok(
        await client.get(
            f"{API}/products/{sheet['product_id']}/origin-worksheets",
            params={"include_archived": "true"},
            headers=ws.headers(),
        )
    )
    assert {i["id"] for i in everything["items"]} == {new["id"], sheet["id"]}

    old_audit = await audit(ws, sheet["id"])
    assert old_audit[-1].action == "archive"
    assert old_audit[-1].changes["superseded_by"]["to"] == new["id"]
    old_events = [e.type for e in await events(ws, sheet["id"])]
    assert old_events[-1] == "origin_worksheet.superseded"
    new_events = await events(ws, new["id"])
    assert new_events[0].type == "origin_worksheet.created"
    assert new_events[0].payload["supersedes_id"] == sheet["id"]

    # The archived revision can't be edited or confirmed.
    stale = await patch(client, ws, old, {"valid_to": "2028-01-01"})
    assert stale.status_code == 409
    assert error_code(stale) == "subject_archived"
    again = await confirm(client, ws, old)
    assert again.status_code == 409


async def test_the_new_revision_can_be_confirmed(client: httpx.AsyncClient, ws: Workspace) -> None:
    sheet = ok(await confirm(client, ws, await made(client, ws)))
    new = ok(await patch(client, ws, sheet, {"price_amount": "110000"}))
    assert ok(await confirm(client, ws, new))["locked"] is True


# ================================================================ AC5: refusals


async def test_unknown_agreement_is_422(client: httpx.AsyncClient, ws: Workspace) -> None:
    product_id = await make_product(client, ws)
    r = await create(client, ws, product_id, methanol(agreement_code="NO-SUCH-FTA"), code=422)
    assert error_code(r) == "origin_agreement_unknown"
    async with tenant_session(ctx(ws), ws.sessions) as s:
        assert await s.scalar(select(func.count()).select_from(OriginWorksheet)) == 0


async def test_unknown_agreement_on_update_is_422(client: httpx.AsyncClient, ws: Workspace) -> None:
    sheet = await made(client, ws)
    r = await patch(client, ws, sheet, {"agreement_code": "NO-SUCH-FTA"})
    assert r.status_code == 422
    assert error_code(r) == "origin_agreement_unknown"


async def test_an_input_in_another_currency_is_422(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    product_id = await make_product(client, ws)
    body = methanol()
    body["inputs"].append(
        {
            "description": "Catalyst",
            "hs_code": "381512",
            "origin": "DE",
            "value": "100",
            "currency": "EUR",
        }
    )
    r = await create(client, ws, product_id, body, code=422)
    assert error_code(r) == "origin_input_currency_mismatch"
    assert r.json()["details"]["index"] == 1


async def test_refusals_count_inputs_from_one_for_people(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    product_id = await make_product(client, ws)
    body = methanol()
    body["inputs"][0]["currency"] = "EUR"
    r = await create(client, ws, product_id, body, code=422)
    assert r.json()["details"]["index"] == 0
    assert "Convert input 1 first." in r.json()["detail"]


async def test_changing_the_price_currency_alone_is_422(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sheet = await made(client, ws)
    r = await patch(client, ws, sheet, {"price_currency": "EUR"})
    assert r.status_code == 422
    assert error_code(r) == "origin_input_currency_mismatch"


async def test_an_input_without_currency_takes_the_price_currency(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    body = methanol()
    del body["inputs"][0]["currency"]
    sheet = await made(client, ws, body)
    assert sheet["inputs"][0]["currency"] == "USD"


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"hs_code": "840710"}, "origin_rule_not_found"),
        ({"valid_from": "2019-06-30"}, "origin_agreement_not_in_force"),
        ({"valid_from": "2026-06-30", "valid_to": "2026-06-29"}, "origin_validity_order"),
        ({"price_amount": "100000.005"}, "origin_amount_precision"),
        ({"price_currency": "XAU"}, "origin_currency_invalid"),
    ],
)
async def test_business_rule_refusals(
    client: httpx.AsyncClient, ws: Workspace, change: dict[str, Any], error: str
) -> None:
    product_id = await make_product(client, ws)
    body = methanol(**change)
    if "price_currency" in change:
        for item in body["inputs"]:
            item["currency"] = change["price_currency"]
    r = await create(client, ws, product_id, body, code=422)
    assert error_code(r) == error


async def test_product_without_hs_code_needs_one_on_the_worksheet(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    product_id = await make_product(client, ws, hs_code=None)
    r = await create(client, ws, product_id, code=422)
    assert error_code(r) == "origin_hs_code_required"
    ok(await create(client, ws, product_id, methanol(hs_code="290511")), 201)


async def test_float_amounts_are_refused(client: httpx.AsyncClient, ws: Workspace) -> None:
    product_id = await make_product(client, ws)
    r = await create(client, ws, product_id, methanol(price_amount=100000.5), code=422)
    errors = r.json()["errors"]
    assert [e["loc"][-1] for e in errors] == ["price_amount"]


async def test_supplier_and_evidence_must_be_records_of_this_workspace(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    product_id = await make_product(client, ws)
    foreign_party = await make_party(client, other_ws)
    body = methanol()
    body["inputs"][0]["supplier_party_id"] = foreign_party
    r = await create(client, ws, product_id, body, code=422)
    assert error_code(r) == "origin_supplier_not_found"

    body = methanol()
    body["inputs"][0]["evidence_document_id"] = str(uuid.uuid4())
    r = await create(client, ws, product_id, body, code=422)
    assert error_code(r) == "origin_evidence_not_found"

    supplier = await make_party(client, ws)
    document = await uploaded(client, ws, filename="supplier-declaration.pdf")
    body = methanol()
    body["inputs"][0].update(supplier_party_id=supplier, evidence_document_id=document["id"])
    sheet = ok(await create(client, ws, product_id, body), 201)
    assert sheet["inputs"][0]["supplier_party_id"] == supplier
    assert sheet["inputs"][0]["evidence_document_id"] == document["id"]


async def test_archived_product_takes_no_new_worksheet(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    product_id = await make_product(client, ws)
    product = ok(await client.get(f"{API}/products/{product_id}", headers=ws.headers()))
    deleted = await client.delete(
        f"{API}/products/{product_id}", headers=if_match(ws.headers(), product["version"])
    )
    assert deleted.status_code == 204, deleted.text
    r = await create(client, ws, product_id, code=409)
    assert error_code(r) == "subject_archived"


async def test_unknown_product_is_404(client: httpx.AsyncClient, ws: Workspace) -> None:
    await create(client, ws, str(uuid.uuid4()), code=404)


# ================================================================ AC6: concurrency, idempotency


async def test_writes_need_if_match_and_refuse_a_stale_one(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sheet = await made(client, ws)
    url = f"{WORKSHEETS}/{sheet['id']}"
    missing = await client.patch(url, json={"valid_to": "2027-01-01"}, headers=ws.headers())
    assert missing.status_code == 428
    no_confirm = await client.post(f"{url}/confirm", headers=ws.headers())
    assert no_confirm.status_code == 428
    ok(await patch(client, ws, sheet, {"valid_to": "2027-01-01"}))
    stale = await patch(client, ws, sheet, {"valid_to": "2027-02-01"}, version=1)
    assert stale.status_code == 412
    stale_confirm = await confirm(client, ws, sheet, version=1)
    assert stale_confirm.status_code == 412


async def test_create_is_idempotent(client: httpx.AsyncClient, ws: Workspace) -> None:
    product_id = await make_product(client, ws)
    headers = {**ws.headers(), "Idempotency-Key": f"org-{uuid.uuid4().hex}"}
    first = ok(await create(client, ws, product_id, headers=headers), 201)
    second = ok(await create(client, ws, product_id, headers=headers), 201)
    assert first["id"] == second["id"]
    async with tenant_session(ctx(ws), ws.sessions) as s:
        count = await s.scalar(
            select(func.count())
            .select_from(OriginWorksheet)
            .where(OriginWorksheet.product_id == uuid.UUID(product_id))
        )
    assert count == 1


async def test_list_pages_newest_first_and_filters_by_agreement(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    product_id = await make_product(client, ws)
    ids = [ok(await create(client, ws, product_id), 201)["id"] for _ in range(3)]
    url = f"{API}/products/{product_id}/origin-worksheets"
    page = ok(await client.get(url, params={"limit": 2}, headers=ws.headers()))
    assert [i["id"] for i in page["items"]] == ids[::-1][:2]
    rest = ok(
        await client.get(
            url, params={"limit": 2, "cursor": page["next_cursor"]}, headers=ws.headers()
        )
    )
    assert [i["id"] for i in rest["items"]] == [ids[0]]
    assert rest["next_cursor"] is None
    none = ok(await client.get(url, params={"agreement_code": "OTHER"}, headers=ws.headers()))
    assert none["items"] == []
    mine = ok(await client.get(url, params={"agreement_code": "synth-fta"}, headers=ws.headers()))
    assert len(mine["items"]) == 3


# ================================================================ AC6: permissions


async def test_viewer_reads_but_cannot_write(client: httpx.AsyncClient, ws: Workspace) -> None:
    sheet = await made(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    ok(await client.get(f"{WORKSHEETS}/{sheet['id']}", headers=viewer))
    ok(await client.get(f"{API}/products/{sheet['product_id']}/origin-worksheets", headers=viewer))
    await create(client, ws, sheet["product_id"], headers=viewer, code=403)
    assert (
        await patch(client, ws, sheet, {"valid_to": "2027-01-01"}, headers=viewer)
    ).status_code == 403
    assert (await confirm(client, ws, sheet, headers=viewer)).status_code == 403


async def test_finance_cannot_write_and_operations_can(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    product_id = await make_product(client, ws)
    finance = await ws.add_member(Role.FINANCE)
    await create(client, ws, product_id, headers=finance, code=403)
    ops = await ws.add_member(Role.OPERATIONS)
    sheet = ok(await create(client, ws, product_id, headers=ops), 201)
    assert ok(await confirm(client, ws, sheet, headers=ops))["locked"] is True


async def test_archived_revisions_are_listed_for_admins_only(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sheet = await made(client, ws)
    ops = await ws.add_member(Role.OPERATIONS)
    r = await client.get(
        f"{API}/products/{sheet['product_id']}/origin-worksheets",
        params={"include_archived": "true"},
        headers=ops,
    )
    assert r.status_code == 403


async def test_reads_need_a_member(client: httpx.AsyncClient) -> None:
    assert (await client.get(AGREEMENTS)).status_code == 401


# ================================================================ AC6: tenant isolation


async def test_another_workspace_cannot_see_or_change_a_worksheet(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    sheet = await made(client, ws)
    theirs = other_ws.headers()
    assert (await client.get(f"{WORKSHEETS}/{sheet['id']}", headers=theirs)).status_code == 404
    listed = await client.get(
        f"{API}/products/{sheet['product_id']}/origin-worksheets", headers=theirs
    )
    assert listed.status_code == 404
    assert (
        await patch(client, ws, sheet, {"valid_to": "2027-01-01"}, headers=theirs)
    ).status_code == 404
    assert (await confirm(client, ws, sheet, headers=theirs)).status_code == 404
    await create(client, other_ws, sheet["product_id"], code=404)
    # Nothing changed for the owner.
    mine = await row(ws, sheet["id"])
    assert (mine.version, mine.confirmed_at) == (1, None)
    async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
        assert await s.scalar(select(func.count()).select_from(OriginWorksheet)) == 0
