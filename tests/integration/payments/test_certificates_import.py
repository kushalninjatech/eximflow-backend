"""Importing e-BRC data (ADR 0104): DGFT JSON and spreadsheets, matching to realisation records,
completion of their stages, duplicates, waiting certificates linked by hand, refusals."""

from __future__ import annotations

import io
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from openpyxl import Workbook

from app.core import clock
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import (
    EBRCS,
    allocate,
    ebrc_json,
    ebrc_record,
    get,
    import_ebrcs,
    irm,
    rows,
)
from tests.integration.payments.support import (
    NOW,
    REALISATION,
    customer,
    if_match,
    invoice,
    ok,
    payment,
    post,
    sales_order,
    shipment,
)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def _realised(
    client: httpx.AsyncClient, ws: Workspace, *payments: str, total: str = "200.00"
) -> dict[str, Any]:
    """One USD invoice on a shipment, paid in parts: one realisation record per payment."""
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    ship = await shipment(client, ws, cust, so["id"])
    inv = await invoice(client, ws, so["id"], shipment_id=ship["id"], amount=total)
    ids = []
    for n, amount in enumerate(payments):
        p = await payment(client, ws, amount, bank_reference=f"FT-{inv['id'][-6:]}-{n}")
        ids += (await allocate(client, ws, p["id"], inv["id"], amount))["realisation_ids"]
    return {"invoice": inv, "shipment": ship, "records": ids}


async def _record(client: httpx.AsyncClient, ws: Workspace, record_id: str) -> dict[str, Any]:
    page = await get(client, f"{REALISATION}?status=open&status=complete", ws.headers())
    return next(r for r in page["items"] if r["id"] == record_id)


async def test_json_from_dgft_completes_the_realisation(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _realised(client, ws, "200.00")
    (record_id,) = made["records"]
    # The IRM mapping names the shipping bill on the realisation (and so on its e-BRC).
    remittance = await irm(client, ws, "200.00")
    ok(
        await client.post(
            f"/api/v1/irms/{remittance['id']}/allocations",
            json={
                "lines": [
                    {
                        "amount": "200.00",
                        "invoice_id": made["invoice"]["id"],
                        "declaration_ref": "7800001",
                        "declaration_date": "2026-11-20",
                    }
                ]
            },
            headers=if_match(ws.headers(), remittance["version"]),
        )
    )
    # Numbers as the specification sends them (sbCumInvoiceNumber 7800001.0), read exactly.
    data = (
        b'[{"eBRCNumber": "SYNB0001234A00000031", "eBRCDate": "01122026", "eBRCStatus": "F",'
        b' "billNo": "B-1", "sbCumInvoiceNumber": 7800001.0, "sbCumInvoiceDate": "20112026",'
        b' "realisedValueFCC": 200.00, "currencyCode": "USD", "realizationDt": "01122026",'
        b' "brcUtilStatus": "Available"}]'
    )
    result = await import_ebrcs(client, ws, data)
    assert (result["format"], result["name"], result["rows"]) == ("json", "e-BRC", 1)
    assert (result["matched"], result["unmatched"], result["duplicates"]) == (1, 0, 0)
    (cert,) = result["created"]
    assert (cert["match_status"], cert["realisation_ids"]) == ("matched", [record_id])
    assert (cert["declaration_ref"], cert["realised_amount"]) == ("7800001", "200.0000")
    rec = await _record(client, ws, record_id)
    assert (rec["status"], rec["current_stage"]) == ("complete", "ebrc_issued")
    stages = {s["code"]: s for s in rec["stages"]}
    assert stages["ebrc_issued"]["reference"] == "SYNB0001234A00000031"
    assert all(s["done"] for s in rec["stages"])
    assert rec["filing_draft"]["shipping_bill_number"] == "7800001"
    events = await rows(
        ws, "SELECT type FROM domain_events WHERE subject_id = :id ORDER BY id", id=record_id
    )
    assert events[-1][0] == "realisation.certified"
    # Importing the same data again creates nothing.
    again = await import_ebrcs(client, ws, data)
    assert (again["created"], again["duplicates"]) == ([], 1)


async def test_spreadsheet_with_the_printed_labels_and_bill_number(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _realised(client, ws, "120.00", "80.00")
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.append(
        [
            "Bank Realisation Certificate No.",
            "Date",
            "Bill ID No.",
            "Total Realised Value",
            "Currency of Realisation",
            "Date of Realisation of Money by Bank",
        ]
    )
    sheet.append(["SYN-XLSX-1", "02-12-2026", made["invoice"]["ref"], 200, "USD", "01/12/2026"])
    sheet.append(["SYN-XLSX-2", "not a date", "X", 5, "USD", "01/12/2026"])
    buf = io.BytesIO()
    book.save(buf)
    result = await import_ebrcs(client, ws, buf.getvalue(), filename="ebrc.xlsx")
    assert result["format"] == "xlsx"
    assert [i["code"] for i in result["issues"]] == ["bad_date"]
    assert result["issues"][0]["line_no"] == 3
    (cert,) = result["created"]
    # Both payments of the invoice together make the realised value.
    assert sorted(cert["realisation_ids"]) == sorted(made["records"])
    for record_id in made["records"]:
        assert (await _record(client, ws, record_id))["status"] == "complete"
    detail = await get(client, f"/api/v1/shipments/{made['shipment']['id']}", ws.headers())
    assert detail["tracks"]["money"]["state"] == "realised"


async def test_csv_and_outcomes(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await _realised(client, ws, "100.00", "100.00")
    ref = made["invoice"]["ref"]
    csv = (
        "eBRCNumber,eBRCDate,eBRCStatus,billNo,realisedValueFCC,currencyCode,realizationDt\n"
        f"SYN-AMB-1,01122026,F,{ref},100.00,USD,01122026\n"
        f"SYN-MIS-1,01122026,F,{ref},150.00,USD,01122026\n"
        "SYN-NONE-1,01122026,F,NO-SUCH-INVOICE,100.00,USD,01122026\n"
        f"SYN-CAN-1,01122026,C,{ref},200.00,USD,01122026\n"
        f"SYN-EUR-1,01122026,F,{ref},200.00,EUR,01122026\n"
    ).encode()
    result = await import_ebrcs(client, ws, csv, filename="ebrc.csv")
    outcome = {c["number"]: (c["match_status"], c["match_note"]) for c in result["created"]}
    assert outcome == {
        "SYN-AMB-1": ("ambiguous", "ambiguous"),
        "SYN-MIS-1": ("unmatched", "amount_mismatch"),
        "SYN-NONE-1": ("unmatched", "no_record"),
        "SYN-CAN-1": ("skipped", "cancelled"),
        "SYN-EUR-1": ("unmatched", "no_record"),
    }
    assert (result["matched"], result["unmatched"]) == (0, 5)
    waiting = await get(
        client, f"{EBRCS}?match_status=unmatched&match_status=ambiguous", ws.headers()
    )
    assert len(waiting["items"]) == 4
    note = next(c for c in waiting["items"] if c["number"] == "SYN-NONE-1")["match_note_label"]
    assert "No open realisation" in note
    for record_id in made["records"]:
        assert (await _record(client, ws, record_id))["status"] == "open"


async def test_a_waiting_certificate_is_linked_when_recorded_by_hand(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _realised(client, ws, "90.00", total="90.00")
    (record_id,) = made["records"]
    result = await import_ebrcs(
        client, ws, ebrc_json(ebrc_record("SYN-HAND-1", "89.00", bill=made["invoice"]["ref"]))
    )
    assert result["created"][0]["match_status"] == "unmatched"
    rec = await _record(client, ws, record_id)
    for stage, ref in (
        ("bank_advice", "IRM-H-1"),
        ("ebrc_filed", None),
        ("ebrc_issued", "syn-hand-1"),
    ):
        body: dict[str, Any] = {"stage": stage}
        if ref:
            body["reference"] = ref
        rec = await post(
            client,
            f"{REALISATION}/{record_id}/stages",
            body,
            if_match(ws.headers(), rec["version"]),
            200,
        )
    assert rec["status"] == "complete"
    (cert,) = (await get(client, f"{EBRCS}?q=SYN-HAND", ws.headers()))["items"]
    assert (cert["match_status"], cert["realisation_ids"]) == ("matched", [record_id])


async def test_an_unmatched_certificate_matches_on_a_later_import(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    data = ebrc_json(ebrc_record("SYN-LATE-1", "75.00", bill="INV/26-27/9999"))
    first = await import_ebrcs(client, ws, data)
    assert first["created"][0]["match_note"] == "no_record"
    made = await _realised(client, ws, "75.00", total="75.00")
    data = ebrc_json(ebrc_record("SYN-LATE-1", "75.00", bill=made["invoice"]["ref"]))
    second = await import_ebrcs(client, ws, data)
    # Same number: the stored certificate (with its own references) is tried again.
    assert second["duplicates"] == 1
    later = ebrc_json(ebrc_record("SYN-LATE-2", "75.00", bill=made["invoice"]["ref"]))
    assert (await import_ebrcs(client, ws, later))["matched"] == 1


@pytest.mark.parametrize(
    ("data", "filename", "code"),
    [
        (b"", "ebrc.csv", "certificate_empty"),
        (b"{broken", "ebrc.json", "certificate_unreadable"),
        (b"Invoice,Amount\nA,1\n", "ebrc.csv", "certificate_columns"),
        (b"\x00\x01binary", "ebrc.xls", "certificate_unreadable"),
    ],
)
async def test_refused_files(
    client: httpx.AsyncClient, ws: Workspace, data: bytes, filename: str, code: str
) -> None:
    body = await import_ebrcs(client, ws, data, filename=filename, code=422)
    assert body["details"]["code"] == code


async def test_a_workspace_without_certificates(
    client: httpx.AsyncClient, other_ws: Workspace
) -> None:
    body = await import_ebrcs(
        client, other_ws, ebrc_json(ebrc_record("X-1", "1", bill="B")), code=422
    )
    assert body["details"]["code"] == "certificates_not_in_pack"


@pytest.mark.parametrize("role", [Role.OPS, Role.VIEWER, Role.ADMIN])
async def test_finance_imports(client: httpx.AsyncClient, ws: Workspace, role: Role) -> None:
    headers = await ws.add_member(role)
    data = ebrc_json(ebrc_record("X-1", "1", bill="B"))
    r = await client.post(
        f"{EBRCS}/import", files={"file": ("e.json", data, "application/json")}, headers=headers
    )
    assert r.status_code == 403
    if role is not Role.ADMIN:
        assert (await client.get(EBRCS, headers=headers)).status_code == 403


async def test_certificates_are_per_workspace(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, make_workspace: Any
) -> None:
    await import_ebrcs(client, ws, ebrc_json(ebrc_record("SYN-ISO-1", "1", bill="B")))
    indian = await make_workspace()
    assert (await get(client, EBRCS, indian.headers()))["items"] == []
    # The same number in another workspace is another certificate.
    again = await import_ebrcs(client, indian, ebrc_json(ebrc_record("SYN-ISO-1", "1", bill="B")))
    assert len(again["created"]) == 1
