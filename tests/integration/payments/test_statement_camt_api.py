"""POST /payments/statements with CAMT.053 files (synthetic fixtures)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx

from tests.integration.conftest import Workspace

PAYMENTS = "/api/v1/payments"
FIX = Path(__file__).resolve().parents[2] / "fixtures" / "statements"


def upload(name: str) -> dict[str, tuple[str, bytes, str]]:
    return {"file": (name, (FIX / name).read_bytes(), "application/xml")}


async def post(client: httpx.AsyncClient, ws: Workspace, name: str) -> httpx.Response:
    return await client.post(f"{PAYMENTS}/statements", files=upload(name), headers=ws.headers())


def body(r: httpx.Response, code: int) -> dict[str, Any]:
    assert r.status_code == code, r.text
    data: dict[str, Any] = r.json()
    return data


async def test_ac1_v02_creates_three_receipts(client: httpx.AsyncClient, ws: Workspace) -> None:
    result = body(await post(client, ws, "camt053_v02.xml"), 201)
    assert result["format"] == "camt053"
    assert len(result["created"]) == 3
    assert result["skipped_debits"] == 2
    first = next(p for p in result["created"] if p["bank_reference"] == "SYN-REF-1")
    assert first["amount"] == "12500.0000"
    assert first["payer_name"] == "Nordhafen Handel GmbH"
    assert first["value_date"] == "2026-12-01"


async def test_ac2_v08_gives_the_same_receipts(client: httpx.AsyncClient, ws: Workspace) -> None:
    result = body(await post(client, ws, "camt053_v08.xml"), 201)
    assert result["format"] == "camt053"
    assert sorted(p["bank_reference"] for p in result["created"]) == [
        "SYN-REF-1",
        "SYN-REF-3",
        "SYN-REF-5",
    ]
    assert result["skipped_debits"] == 2


async def test_ac3_batched_entry_two_receipts(client: httpx.AsyncClient, ws: Workspace) -> None:
    result = body(await post(client, ws, "camt053_batched.xml"), 201)
    got = {p["payer_name"]: p["amount"] for p in result["created"]}
    assert got == {
        "Alpha Trading Synthetic Ltd": "1000.0000",
        "Beta Imports Synthetic Ltd": "2000.0000",
    }


async def test_ac5_second_upload_is_all_duplicates(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    body(await post(client, ws, "camt053_v02.xml"), 201)
    again = body(await post(client, ws, "camt053_v02.xml"), 201)
    assert again["created"] == []
    assert again["skipped_duplicates"] == 3


async def test_ac5_batched_second_upload_is_all_duplicates(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    body(await post(client, ws, "camt053_batched.xml"), 201)
    again = body(await post(client, ws, "camt053_batched.xml"), 201)
    assert again["created"] == []
    assert again["skipped_duplicates"] == 2


async def test_ac4_issues_reach_the_response(client: httpx.AsyncClient, ws: Workspace) -> None:
    xml = (
        b'<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt><Stmt>'
        b"<Acct><Id><IBAN>DE00SYN9</IBAN></Id><Ccy>EUR</Ccy></Acct>"
        b'<Ntry><Amt Ccy="EUR">1.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><RvslInd>true</RvslInd>'
        b"<Sts>BOOK</Sts><ValDt><Dt>2026-12-01</Dt></ValDt></Ntry>"
        b'<Ntry><Amt Ccy="EUR">2.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><Sts>PDNG</Sts>'
        b"<ValDt><Dt>2026-12-01</Dt></ValDt></Ntry>"
        b"</Stmt></BkToCstmrStmt></Document>"
    )
    r = await client.post(
        f"{PAYMENTS}/statements",
        files={"file": ("s.xml", xml, "application/xml")},
        headers=ws.headers(),
    )
    result = body(r, 201)
    assert result["created"] == []
    assert [i["code"] for i in result["issues"]] == ["reversal_skipped", "not_booked"]


async def test_ac6_camt052_is_unsupported(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await post(client, ws, "camt052.xml")
    data = body(r, 422)
    assert data["details"]["code"] == "statement_unsupported"
    assert "camt.052.001.02" in data["detail"] or "camt.052.001.02" in str(data)


async def test_ac6_entity_declaration_is_invalid(client: httpx.AsyncClient, ws: Workspace) -> None:
    xml = b'<!DOCTYPE d [<!ENTITY boom "BOOM">]><Document>&boom;</Document>'
    r = await client.post(
        f"{PAYMENTS}/statements",
        files={"file": ("s.xml", xml, "application/xml")},
        headers=ws.headers(),
    )
    data = body(r, 422)
    assert data["details"]["code"] == "statement_invalid"
    assert "BOOM" not in r.text


async def test_ac6_malformed_xml_is_invalid(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.post(
        f"{PAYMENTS}/statements",
        files={"file": ("s.xml", b"<Document><x></Document>", "application/xml")},
        headers=ws.headers(),
    )
    assert body(r, 422)["details"]["code"] == "statement_invalid"
