"""Government data files end to end (ADR 0396): kinds per entity pack, drafting a file from
invoices (and a shipment), completeness, reading a response file back through the e-invoice
reference contract, no network, statuses, permissions and tenant isolation. The kinds are
synthetic (`fake_kinds.py`); all data is synthetic."""

from __future__ import annotations

import ast
import json
import socket
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import make_url

from app.core import clock
from app.core.config import Settings
from app.core.constants import Role
from app.packs.registry import get_pack
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.gov_files import fake_kinds
from tests.integration.gov_files.fake_kinds import BUILD_CALLS, CHECK_MESSAGE, FLAGGED
from tests.integration.masters.support import dubai_entity
from tests.integration.payments.money_support import rows
from tests.integration.payments.support import (
    API,
    INVOICES,
    NOW,
    SO,
    if_match,
    invoice,
    ok,
    post,
    shipment,
)

KINDS = f"{API}/gov-files/kinds"
GENERATE = f"{API}/gov-files/generate"
IMPORT = f"{API}/gov-files/import"
RUNS = f"{API}/gov-files/runs"
HS = "29141100"
ROOT = Path(__file__).resolve().parents[3]


def irn(seed: str) -> str:
    """A synthetic 64-hex IRN (the IN scheme's pattern)."""
    return (uuid.uuid5(uuid.NAMESPACE_URL, seed).hex * 2)[:64]


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


@pytest.fixture(autouse=True)
def synthetic_kinds(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real packs plus the synthetic kinds. `record_e_invoice` resolves the seller pack
    through invoice-tax's own `get_pack`: the real IN pack already states the IRN scheme."""
    monkeypatch.setattr(
        "app.services.gov_files.service.get_pack", fake_kinds.patched_get_pack(get_pack)
    )
    BUILD_CALLS.clear()


# ---------------------------------------------------------------- builders


async def buyer(
    client: httpx.AsyncClient,
    ws: Workspace,
    *,
    name: str = "Rhein Chemie Synthetic GmbH",
    address: bool = True,
) -> str:
    body = {
        "legal_name": f"{name} {uuid.uuid4().hex[:6]}",
        "roles": ["customer"],
        "country": "DE",
        "payment_terms_days": 30,
    }
    party_id = str((await post(client, f"{API}/parties", body, ws.headers()))["id"])
    if address:
        await post(
            client,
            f"{API}/parties/{party_id}/addresses",
            {
                "kind": "billing",
                "line1": "Industriestrasse 1",
                "city": "Koeln",
                "postal_code": "50667",
                "country": "DE",
                "is_default": True,
            },
            ws.headers(),
        )
    return party_id


async def product(client: httpx.AsyncClient, ws: Workspace, hs_code: str | None) -> str:
    body: dict[str, Any] = {
        "sku": f"ACE-{uuid.uuid4().hex[:6]}",
        "name": "Acetone (synthetic)",
        "category": "chemicals",
        "unit": "KGM",
    }
    if hs_code is not None:
        body["hs_code"] = hs_code
    return str((await post(client, f"{API}/products", body, ws.headers()))["id"])


async def order(
    client: httpx.AsyncClient, ws: Workspace, customer_id: str, product_id: str, **kw: Any
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "customer_id": customer_id,
        "currency": "USD",
        "incoterm": "FOB",
        "incoterm_place": "Nhava Sheva",
        "customer_po_number": f"PO-{uuid.uuid4().hex[:5].upper()}",
        "lines": [
            {
                "product_id": product_id,
                "description": "Acetone 99.5% min, 160 kg drums",
                "quantity": "1000",
                "unit": "KGM",
                "unit_price": "12.4500",
            }
        ],
        **kw,
    }
    so = await post(client, SO, body, ws.headers())
    so = await post(client, f"{SO}/{so['id']}/issue-proforma", {}, ws.headers(), code=200)
    return await post(
        client, f"{SO}/{so['id']}/transitions", {"to": "confirmed"}, ws.headers(), code=200
    )


async def an_invoice(
    client: httpx.AsyncClient,
    ws: Workspace,
    *,
    hs_code: str | None = HS,
    address: bool = True,
    name: str = "Rhein Chemie Synthetic GmbH",
    draft: bool = False,
    entity_id: str | None = None,
) -> dict[str, Any]:
    customer = await buyer(client, ws, name=name, address=address)
    extra = {"entity_id": entity_id} if entity_id else {}
    so = await order(client, ws, customer, await product(client, ws, hs_code), **extra)
    if draft:
        return await invoice(client, ws, so["id"], draft=True)
    return await invoice(client, ws, so["id"])


async def count(ws: Workspace, sql: str, **params: Any) -> int:
    [(n,)] = await rows(ws, sql, **params)
    return int(n)


async def footprint(ws: Workspace) -> tuple[int, int, int]:
    """GOV_FILE documents, file links and runs in the workspace."""
    return (
        await count(ws, "SELECT count(*) FROM documents WHERE document_type_code = 'GOV_FILE'"),
        await count(ws, "SELECT count(*) FROM file_links"),
        await count(ws, "SELECT count(*) FROM gov_file_runs"),
    )


def upload(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    kind_code: str,
    data: bytes,
    filename: str = "response.json",
) -> Any:
    return client.post(
        IMPORT,
        data={"kind_code": kind_code},
        files={"file": (filename, data, "application/octet-stream")},
        headers=headers,
    )


def response_file(*results: dict[str, Any]) -> bytes:
    return json.dumps({"results": list(results)}).encode()


def listed(r: httpx.Response) -> list[dict[str, Any]]:
    assert r.status_code == 200, r.text
    body: list[dict[str, Any]] = r.json()
    return body


def problem(r: httpx.Response, status: int, code: str) -> dict[str, Any]:
    assert r.status_code == status, r.text
    details: dict[str, Any] = r.json()["details"]
    assert details["code"] == code, details
    return details


# ---------------------------------------------------------------- AC1: kinds per entity pack


async def _codes(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, dict[str, Any]]:
    r = await client.get(KINDS, params={"record_type": "invoice"}, headers=headers)
    return {k["code"]: k for k in listed(r)}


async def test_ac1_kinds_per_pack(
    client: httpx.AsyncClient, ws: Workspace, make_workspace: WorkspaceFactory
) -> None:
    mine = await _codes(client, ws.headers())
    assert {"TEST_EINV_JSON", "TEST_EINV_RESPONSE"} <= set(mine)
    assert mine["TEST_EINV_JSON"]["pack"] == "IN"
    assert mine["TEST_EINV_RESPONSE"]["pack"] == "IN"
    assert mine["TEST_EINV_JSON"]["required_fields"] == [
        "ref",
        "buyer.address.line1",
        "lines[].hs_code",
    ]
    assert (mine["TEST_EINV_JSON"]["direction"], mine["TEST_EINV_JSON"]["format"]) == (
        "export_file",
        "json",
    )
    assert "TEST_IT_XML" not in mine
    # The record_type filter: shipment kinds only under shipment.
    assert "TEST_EWB_JSON" not in mine
    shipments = listed(
        await client.get(KINDS, params={"record_type": "shipment"}, headers=ws.headers())
    )
    assert "TEST_EWB_JSON" in {k["code"] for k in shipments}
    assert all(k["record_type"] == "shipment" for k in shipments)

    uae = await make_workspace(country="AE", currency="AED", fiscal_year_start_month=1)
    assert not set(await _codes(client, uae.headers())) & {k.code for k in fake_kinds.IN_KINDS}

    italy = await make_workspace(country="IT", currency="EUR", fiscal_year_start_month=1)
    it_kinds = await _codes(client, italy.headers())
    assert it_kinds["TEST_IT_XML"]["pack"] == "IT"
    assert it_kinds["TEST_IT_XML"]["member_state"] == "IT"
    poland = await make_workspace(country="PL", currency="PLN", fiscal_year_start_month=1)
    assert "TEST_IT_XML" not in await _codes(client, poland.headers())

    # The union over the workspace's entities: an IN workspace with an IT entity sees both.
    await dubai_entity(
        client, ws, code="ITA", country="IT", base_currency="EUR", timezone="Europe/Rome"
    )
    both = await _codes(client, ws.headers())
    assert {"TEST_EINV_JSON", "TEST_IT_XML"} <= set(both)
    assert both["TEST_IT_XML"]["pack"] == "IT"

    sales = await ws.add_member(Role.SALES)  # trade:read, no finance:read
    assert await _codes(client, sales) == {}
    everything = listed(await client.get(KINDS, headers=sales))
    assert all(k["record_type"] == "shipment" for k in everything)


# ---------------------------------------------------------------- AC2: generate


async def test_ac2_generate(client: httpx.AsyncClient, ws: Workspace) -> None:
    invoices = [await an_invoice(client, ws) for _ in range(3)]
    ids = [invoices[2]["id"], invoices[0]["id"], invoices[1]["id"]]
    r = await client.post(
        GENERATE, json={"kind_code": "test_einv_json", "record_ids": ids}, headers=ws.headers()
    )
    run = ok(r, 201)
    assert (run["kind_code"], run["pack"], run["direction"]) == (
        "TEST_EINV_JSON",
        "IN",
        "export_file",
    )
    assert (run["row_count"], run["applied_count"], run["problem_count"]) == (3, 0, 0)
    assert run["record_ids"] == ids
    assert (run["problems"], run["rows"]) == ([], None)
    assert run["download_url"]
    assert run["expires_at"]

    # The pack's build: once, with the inputs in record_ids order and the request's date.
    assert len(BUILD_CALLS) == 1
    inputs, on = BUILD_CALLS[0]
    assert on == NOW.date()
    assert [str(i.record_id) for i in inputs] == ids
    by_id = {i["id"]: i for i in invoices}
    assert [i.ref for i in inputs] == [by_id[x]["ref"] for x in ids]
    first = inputs[0]
    assert first.entity_country == "IN"
    assert first.seller is not None
    assert first.seller.country == "IN"
    assert first.buyer is not None
    assert first.buyer.address is not None
    assert first.buyer.address.line1 == "Industriestrasse 1"
    assert [(line.hs_code, line.unit) for line in first.lines] == [(HS, "KGM")]

    # One GOV_FILE document, generated, with no trade-subject column, linked to each invoice.
    [doc] = await rows(
        ws,
        "SELECT document_type_code, source, shipment_id, sales_order_id, quotation_id,"
        " purchase_order_id, mime_type FROM documents WHERE id = :id",
        id=run["document_id"],
    )
    assert tuple(doc) == ("GOV_FILE", "generated", None, None, None, None, "application/json")
    for invoice_id in ids:
        files = ok(
            await client.get(
                f"{API}/files",
                params={"subject_type": "invoice", "subject_id": invoice_id},
                headers=ws.headers(),
            )
        )
        linked = [f for f in files["items"] if f["document_id"] == run["document_id"]]
        assert len(linked) == 1
        assert linked[0]["label"] == "Test e-invoice upload"

    assert await count(ws, "SELECT count(*) FROM gov_file_runs WHERE id = :id", id=run["id"]) == 1
    [(summary,)] = await rows(
        ws, "SELECT summary FROM audit_log WHERE subject_id = :id", id=run["id"]
    )
    assert summary == "Test e-invoice upload drafted for 3 records"
    [(kind, payload)] = await rows(
        ws, "SELECT type, payload FROM domain_events WHERE subject_id = :id", id=run["id"]
    )
    assert kind == "gov_file.generated"
    assert payload["count"] == 3
    assert payload["kind_code"] == "TEST_EINV_JSON"

    listed = ok(
        await client.get(RUNS, params={"kind_code": "TEST_EINV_JSON"}, headers=ws.headers())
    )
    assert listed["items"][0]["id"] == run["id"]
    assert listed["items"][0]["download_url"] is None
    assert listed["items"][0]["document_id"] == run["document_id"]


async def test_ac2_generate_for_a_shipment(client: httpx.AsyncClient, ws: Workspace) -> None:
    customer = await buyer(client, ws)
    so = await order(client, ws, customer, await product(client, ws, HS))
    shp = await shipment(client, ws, customer, so["id"])
    run = ok(
        await client.post(
            GENERATE,
            json={"kind_code": "TEST_EWB_JSON", "record_ids": [shp["id"]]},
            headers=ws.headers(),
        ),
        201,
    )
    assert (run["record_type"], run["row_count"]) == ("shipment", 1)
    [(inputs, _)] = BUILD_CALLS
    assert inputs[0].ref == shp["ref"]
    assert inputs[0].transport is not None
    assert inputs[0].transport.mode == "sea"
    files = ok(
        await client.get(
            f"{API}/files",
            params={"subject_type": "shipment", "subject_id": shp["id"]},
            headers=ws.headers(),
        )
    )
    assert run["document_id"] in {f["document_id"] for f in files["items"]}


# ---------------------------------------------------------------- AC3: incomplete inputs


async def test_ac3_incomplete_inputs(client: httpx.AsyncClient, ws: Workspace) -> None:
    complete = await an_invoice(client, ws)
    no_hs = await an_invoice(client, ws, hs_code=None)
    no_address = await an_invoice(client, ws, address=False)
    draft = await an_invoice(client, ws, draft=True)
    flagged = await an_invoice(client, ws, name=f"{FLAGGED} Synthetic Buyer")
    cancelled = await an_invoice(client, ws, draft=True)
    ok(
        await client.post(
            f"{INVOICES}/{cancelled['id']}/transitions",
            json={"to": "cancelled", "reason": "Synthetic duplicate"},
            headers=if_match(ws.headers(), cancelled["version"]),
        )
    )
    before = await footprint(ws)
    ids = [complete, no_hs, no_address, draft, flagged, cancelled]
    r = await client.post(
        GENERATE,
        json={"kind_code": "TEST_EINV_JSON", "record_ids": [i["id"] for i in ids]},
        headers=ws.headers(),
    )
    details = problem(r, 422, "gov_file_inputs_incomplete")
    found = {p["record_id"]: p for p in details["records"]}
    assert set(found) == {i["id"] for i in ids[1:]}
    assert found[no_hs["id"]]["missing"] == ["lines[].hs_code"]
    assert found[no_hs["id"]]["record_ref"] == no_hs["ref"]
    assert found[no_address["id"]]["missing"] == ["buyer.address.line1"]
    assert found[draft["id"]]["missing"] == ["ref"]
    assert found[draft["id"]]["record_ref"] is None
    assert (found[flagged["id"]]["missing"], found[flagged["id"]]["message"]) == (
        [],
        CHECK_MESSAGE,
    )
    assert found[cancelled["id"]]["message"] == "Cancelled invoices can't be filed."
    assert BUILD_CALLS == []
    assert await footprint(ws) == before


async def test_ac3_kind_not_in_pack(client: httpx.AsyncClient, ws: Workspace) -> None:
    uae = await dubai_entity(client, ws)
    india = await an_invoice(client, ws)
    dubai = await an_invoice(client, ws, entity_id=uae["id"], draft=True)
    before = await footprint(ws)
    r = await client.post(
        GENERATE,
        json={"kind_code": "TEST_EINV_JSON", "record_ids": [india["id"], dubai["id"]]},
        headers=ws.headers(),
    )
    details = problem(r, 422, "gov_file_kind_not_in_pack")
    assert details["records"] == [{"record_id": dubai["id"], "record_ref": dubai["ref"]}]
    assert BUILD_CALLS == []
    assert await footprint(ws) == before


async def test_generate_refusals(client: httpx.AsyncClient, ws: Workspace) -> None:
    inv = await an_invoice(client, ws)
    body = {"kind_code": "NO_SUCH_KIND", "record_ids": [inv["id"]]}
    problem(
        await client.post(GENERATE, json=body, headers=ws.headers()), 422, "gov_file_kind_unknown"
    )
    body["kind_code"] = "TEST_EINV_RESPONSE"
    problem(
        await client.post(GENERATE, json=body, headers=ws.headers()),
        422,
        "gov_file_wrong_direction",
    )
    dup = {"kind_code": "TEST_EINV_JSON", "record_ids": [inv["id"], inv["id"]]}
    assert (await client.post(GENERATE, json=dup, headers=ws.headers())).status_code == 422
    empty = {"kind_code": "TEST_EINV_JSON", "record_ids": []}
    assert (await client.post(GENERATE, json=empty, headers=ws.headers())).status_code == 422
    many = {"kind_code": "TEST_EINV_JSON", "record_ids": [str(uuid.uuid4()) for _ in range(101)]}
    assert (await client.post(GENERATE, json=many, headers=ws.headers())).status_code == 422
    missing = {"kind_code": "TEST_EINV_JSON", "record_ids": [str(uuid.uuid4())]}
    assert (await client.post(GENERATE, json=missing, headers=ws.headers())).status_code == 404
    assert BUILD_CALLS == []


# ---------------------------------------------------------------- AC4: import outcomes


async def _record(
    client: httpx.AsyncClient, ws: Workspace, inv: dict[str, Any], reference: str
) -> None:
    ok(
        await client.put(
            f"{INVOICES}/{inv['id']}/e-invoice",
            json={"scheme": "IRN", "reference": reference},
            headers=if_match(ws.headers(), inv["version"]),
        )
    )


async def test_ac4_import_outcomes(client: httpx.AsyncClient, ws: Workspace) -> None:
    fresh, same, different, bad_ref, later = [await an_invoice(client, ws) for _ in range(5)]
    await _record(client, ws, same, irn("same"))
    await _record(client, ws, different, irn("old"))
    data = response_file(
        {"invoice_no": fresh["ref"], "irn": irn("fresh"), "qr": "eyJhbGciOi.synthetic.qr"},
        {"invoice_no": "EXP-INV-9999", "irn": irn("nobody")},
        {"invoice_no": same["ref"], "irn": irn("same")},
        {"invoice_no": different["ref"], "irn": irn("new")},
        {"invoice_no": fresh["ref"], "error": "2150: Duplicate IRN"},
        {"invoice_no": bad_ref["ref"], "irn": "NOT-AN-IRN"},
        {"invoice_no": later["ref"], "irn": irn("later")},
    )
    run = ok(await upload(client, ws.headers(), "TEST_EINV_RESPONSE", data))
    outcomes = [(r["line"], r["outcome"]) for r in run["rows"]]
    assert outcomes == [
        (1, "applied"),
        (2, "not_found"),
        (3, "already_recorded"),
        (4, "conflict"),
        (5, "invalid"),
        (6, "invalid"),
        (7, "applied"),
    ]
    rows_by_line = {r["line"]: r for r in run["rows"]}
    assert rows_by_line[1]["record_id"] == fresh["id"]
    assert rows_by_line[2]["record_id"] is None
    assert rows_by_line[2]["message"] == "No invoice with this number."
    assert rows_by_line[4]["message"] == (
        "This invoice already has a different reference. Change it on the invoice."
    )
    assert rows_by_line[5]["message"] == "2150: Duplicate IRN"
    assert (run["row_count"], run["applied_count"], run["problem_count"]) == (7, 2, 4)
    assert [p["line"] for p in run["problems"]] == [2, 4, 5, 6]
    assert run["direction"] == "import_response"
    assert set(run["record_ids"]) == {i["id"] for i in (fresh, same, different, bad_ref, later)}

    def invoice_of(inv: dict[str, Any]) -> Any:
        return client.get(f"{INVOICES}/{inv['id']}", headers=ws.headers())

    applied = ok(await invoice_of(fresh))
    assert (applied["e_invoice_scheme"], applied["e_invoice_reference"]) == ("IRN", irn("fresh"))
    assert applied["e_invoice_qr"] == "eyJhbGciOi.synthetic.qr"
    assert ok(await invoice_of(later))["e_invoice_reference"] == irn("later")
    assert ok(await invoice_of(different))["e_invoice_reference"] == irn("old")
    assert ok(await invoice_of(bad_ref))["e_invoice_reference"] is None
    # The reference's own audit and event come from record_e_invoice.
    events = await rows(ws, "SELECT type FROM domain_events WHERE subject_id = :id", id=fresh["id"])
    assert ("invoice.e_invoice_recorded",) in [tuple(e) for e in events]
    [(kind, payload)] = await rows(
        ws, "SELECT type, payload FROM domain_events WHERE subject_id = :id", id=run["id"]
    )
    assert (kind, payload["applied"], payload["problems"]) == ("gov_file.imported", 2, 4)
    assert (
        await count(ws, "SELECT count(*) FROM audit_log WHERE subject_id = :id", id=run["id"]) == 1
    )


async def test_ac4_csv_response_is_read_by_the_core(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    inv = await an_invoice(client, ws)
    data = f"invoice_no,irn\n{inv['ref']},{irn('csv')}\n".encode()
    run = ok(await upload(client, ws.headers(), "TEST_EINV_RESPONSE_CSV", data, "irp.csv"))
    assert [(r["line"], r["outcome"]) for r in run["rows"]] == [(2, "applied")]
    got = ok(await client.get(f"{INVOICES}/{inv['id']}", headers=ws.headers()))
    assert got["e_invoice_reference"] == irn("csv")


async def test_ac4_unreadable_files(client: httpx.AsyncClient, ws: Workspace) -> None:
    before = await footprint(ws)
    details = problem(
        await upload(client, ws.headers(), "TEST_EINV_RESPONSE", b"this is not json"),
        422,
        "gov_file_unreadable",
    )
    assert details["reason"] == "unreadable"
    details = problem(
        await upload(client, ws.headers(), "TEST_EINV_RESPONSE", b'{"other": 1}'),
        422,
        "gov_file_unreadable",
    )
    assert details["reason"] == "wrong_shape"
    for empty in (b"", response_file()):
        details = problem(
            await upload(client, ws.headers(), "TEST_EINV_RESPONSE", empty),
            422,
            "gov_file_unreadable",
        )
        assert details["reason"] == "empty"
    too_big = b" " * (5 * 1024 * 1024 + 1)
    problem(
        await upload(client, ws.headers(), "TEST_EINV_RESPONSE", too_big),
        422,
        "gov_file_too_large",
    )
    problem(
        await upload(client, ws.headers(), "TEST_ACK_RESPONSE", response_file()),
        422,
        "gov_file_kind_not_supported",
    )
    problem(
        await upload(client, ws.headers(), "TEST_EINV_JSON", response_file()),
        422,
        "gov_file_wrong_direction",
    )
    problem(
        await upload(client, ws.headers(), "NO_SUCH_KIND", response_file()),
        422,
        "gov_file_kind_unknown",
    )
    assert await footprint(ws) == before


async def test_ac4_hostile_files_are_unreadable_not_500(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    inv = await an_invoice(client, ws)
    good = f'<results><result invoice_no="{inv["ref"]}" irn="{irn("xml")}"/></results>'
    run = ok(await upload(client, ws.headers(), "TEST_EINV_RESPONSE_XML", good.encode(), "r.xml"))
    assert [r["outcome"] for r in run["rows"]] == ["applied"]
    hostile = {
        "malformed XML": b"<results><result invoice_no='x'></results",
        "XXE": (
            b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY e SYSTEM "file:///etc/passwd">]>'
            b'<results><result invoice_no="&e;" irn="x"/></results>'
        ),
        "billion laughs": (
            b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaaaaaaaa">'
            b'<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]><results>&b;</results>'
        ),
    }
    for what, data in hostile.items():
        r = await upload(client, ws.headers(), "TEST_EINV_RESPONSE_XML", data, "r.xml")
        details = problem(r, 422, "gov_file_unreadable")
        assert details["reason"] == "unreadable", what
        assert "root:" not in r.text
    nested = b"[" * 100_000 + b"]" * 100_000
    details = problem(
        await upload(client, ws.headers(), "TEST_EINV_RESPONSE", nested), 422, "gov_file_unreadable"
    )
    assert details["reason"] == "unreadable"


async def test_ac4_locked_invoice_is_a_conflict_and_a_repeat_is_already_recorded(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    cancelled = await an_invoice(client, ws)
    ok(
        await client.post(
            f"{INVOICES}/{cancelled['id']}/transitions",
            json={"to": "cancelled", "reason": "Synthetic duplicate"},
            headers=if_match(ws.headers(), cancelled["version"]),
        )
    )
    fresh = await an_invoice(client, ws)
    data = response_file(
        {"invoice_no": cancelled["ref"], "irn": irn("locked")},
        {"invoice_no": fresh["ref"], "irn": irn("twice")},
    )
    first = ok(await upload(client, ws.headers(), "TEST_EINV_RESPONSE", data))
    assert [(r["outcome"], r["record_id"]) for r in first["rows"]] == [
        ("conflict", cancelled["id"]),
        ("applied", fresh["id"]),
    ]
    assert first["rows"][0]["message"] == (
        "This invoice can't take a reference any more. Change it on the invoice."
    )
    got = ok(await client.get(f"{INVOICES}/{cancelled['id']}", headers=ws.headers()))
    assert got["e_invoice_reference"] is None
    again = ok(await upload(client, ws.headers(), "TEST_EINV_RESPONSE", data))
    assert [r["outcome"] for r in again["rows"]] == ["conflict", "already_recorded"]
    assert (again["applied_count"], again["problem_count"]) == (0, 1)


async def test_ac3_lines_must_be_the_invoices_own(client: httpx.AsyncClient, ws: Workspace) -> None:
    """Decision 11a: lines from an order with other live invoices, or that don't add up to the
    invoice total, are refused with `lines_not_reconciled` instead of a wrong file."""
    customer = await buyer(client, ws)
    so = await order(client, ws, customer, await product(client, ws, HS))
    first = await invoice(client, ws, so["id"], amount="6000.00")
    second = await invoice(client, ws, so["id"], amount="6450.00")
    lone_so = await order(client, ws, customer, await product(client, ws, HS))
    partial = await invoice(client, ws, lone_so["id"], amount="1000.00")
    before = await footprint(ws)
    ids = [first["id"], second["id"], partial["id"]]
    r = await client.post(
        GENERATE, json={"kind_code": "TEST_EINV_JSON", "record_ids": ids}, headers=ws.headers()
    )
    details = problem(r, 422, "gov_file_inputs_incomplete")
    found = {p["record_id"]: p for p in details["records"]}
    assert set(found) == set(ids)
    assert all(p["code"] == "lines_not_reconciled" for p in found.values())
    assert found[first["id"]]["message"] == (
        "The shipment or order has other invoices, so its lines aren't this invoice's lines."
    )
    assert found[partial["id"]]["message"].startswith("The lines add up to 12450")
    assert BUILD_CALLS == []
    assert await footprint(ws) == before


# ---------------------------------------------------------------- AC5: no network


def _hosts(settings: Settings) -> set[str]:
    urls = [
        settings.postgres_dsn.get_secret_value(),
        settings.redis_url.get_secret_value(),
        settings.qdrant_url or "",
        settings.s3_endpoint_url or "",
    ]
    hosts = {"localhost", "127.0.0.1", "::1"}
    for url in urls:
        if url:
            host = make_url(url).host if "://" in url else None
            if host:
                hosts.add(host)
    return hosts


async def test_ac5_no_network_and_pure_packs(
    client: httpx.AsyncClient,
    ws: Workspace,
    stack_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    allowed = _hosts(stack_settings)
    real = socket.getaddrinfo
    asked: list[str] = []

    def guarded(host: Any, *args: Any, **kw: Any) -> Any:
        name = host.decode() if isinstance(host, bytes) else str(host)
        asked.append(name)
        if name not in allowed:
            raise OSError(f"network access to {name!r} is not allowed in this test")
        return real(host, *args, **kw)

    inv = await an_invoice(client, ws)
    monkeypatch.setattr(socket, "getaddrinfo", guarded)
    run = ok(
        await client.post(
            GENERATE,
            json={"kind_code": "TEST_EINV_JSON", "record_ids": [inv["id"]]},
            headers=ws.headers(),
        ),
        201,
    )
    assert run["row_count"] == 1
    data = response_file({"invoice_no": inv["ref"], "irn": irn("offline")})
    imported = ok(await upload(client, ws.headers(), "TEST_EINV_RESPONSE", data))
    assert imported["applied_count"] == 1
    assert set(asked) <= allowed

    # Static: the gov-files modules import no HTTP or socket client.
    forbidden = {"httpx", "aiohttp", "requests", "urllib", "socket", "app.clients"}
    modules = [
        *sorted((ROOT / "app/services/gov_files").glob("*.py")),
        ROOT / "app/api/v1/endpoints/gov_files.py",
        ROOT / "app/packs/gov_files.py",
    ]
    for path in modules:
        tree = ast.parse(path.read_text())
        names: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names += [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.append(node.module)
        bad = [n for n in names if any(n == f or n.startswith(f"{f}.") for f in forbidden)]
        assert bad == [], f"{path.name} imports {bad}"


# ---------------------------------------------------------------- AC6: status


async def test_ac6_to_verify_status(client: httpx.AsyncClient, ws: Workspace) -> None:
    kinds = await _codes(client, ws.headers())
    assert kinds["TEST_EINV_JSON"]["status"] == "to_verify"
    assert kinds["TEST_EINV_RESPONSE_CSV"]["status"] == "to_verify"
    assert kinds["TEST_EINV_RESPONSE"]["status"] == "verified"


# ---------------------------------------------------------------- AC7: permissions, isolation


async def test_ac7_permissions_isolation(
    client: httpx.AsyncClient, ws: Workspace, make_workspace: WorkspaceFactory
) -> None:
    inv = await an_invoice(client, ws)
    body = {"kind_code": "TEST_EINV_JSON", "record_ids": [inv["id"]]}
    sales = await ws.add_member(Role.SALES)  # trade:write, no finance:write
    viewer = await ws.add_member(Role.VIEWER)  # no write at all
    assert (await client.post(GENERATE, json=body, headers=sales)).status_code == 403
    assert (await client.post(GENERATE, json=body, headers=viewer)).status_code == 403
    data = response_file({"invoice_no": inv["ref"], "irn": irn("perm")})
    assert (await upload(client, sales, "TEST_EINV_RESPONSE", data)).status_code == 403
    assert BUILD_CALLS == []
    finance = await ws.add_member(Role.FINANCE)
    mine = ok(await client.post(GENERATE, json=body, headers=finance), 201)

    other = await make_workspace()  # also IN, so the kinds exist there
    # Its second invoice: a number this workspace (one invoice so far) hasn't used.
    await an_invoice(client, other)
    theirs = await an_invoice(client, other)
    assert theirs["ref"] not in {inv["ref"]}
    cross = {"kind_code": "TEST_EINV_JSON", "record_ids": [theirs["id"]]}
    assert (await client.post(GENERATE, json=cross, headers=ws.headers())).status_code == 404
    data = response_file({"invoice_no": theirs["ref"], "irn": irn("cross")})
    run = ok(await upload(client, ws.headers(), "TEST_EINV_RESPONSE", data))
    assert [r["outcome"] for r in run["rows"]] == ["not_found"]
    got = ok(await client.get(f"{INVOICES}/{theirs['id']}", headers=other.headers()))
    assert got["e_invoice_reference"] is None

    other_runs = ok(await client.get(RUNS, headers=other.headers()))
    assert mine["id"] not in {r["id"] for r in other_runs["items"]}
    assert run["id"] not in {r["id"] for r in other_runs["items"]}
    my_runs = ok(await client.get(RUNS, headers=ws.headers()))
    assert {mine["id"], run["id"]} <= {r["id"] for r in my_runs["items"]}
    # Runs on invoices are finance data: a trade-only role lists none of them.
    assert ok(await client.get(RUNS, headers=sales))["items"] == []
