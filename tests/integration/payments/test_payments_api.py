"""Payments API end to end: recording, suggestions, allocation (exact, bank charges, partial,
several invoices, overpayment, FX), statement import, auto-apply threshold, concurrency."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core import clock
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.payments.support import (
    FX,
    INVOICES,
    NOW,
    PAYMENTS,
    customer,
    if_match,
    invoice,
    ok,
    payment,
    post,
    receivable,
    sales_order,
)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def suggestions(client: httpx.AsyncClient, ws: Workspace, pid: str) -> list[dict[str, Any]]:
    data = ok(await client.get(f"{PAYMENTS}/{pid}/suggestions", headers=ws.headers()))
    items: list[dict[str, Any]] = data["suggestions"]
    return items


async def allocate(
    client: httpx.AsyncClient,
    ws: Workspace,
    pid: str,
    lines: list[dict[str, Any]],
    code: int = 200,
    **kw: Any,
) -> dict[str, Any]:
    return await post(
        client, f"{PAYMENTS}/{pid}/allocate", {"lines": lines, **kw}, ws.headers(), code
    )


def confirm(suggestion: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "invoice_id": line["invoice_id"],
            "amount": line["amount"],
            "bank_charges": line["bank_charges"],
        }
        for line in suggestion["lines"]
    ]


async def test_exact_payment_suggested_and_confirmed(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    rec = await receivable(client, ws)
    inv = rec.invoice
    p = await payment(
        client,
        ws,
        "12450.00",
        payer_party_id=rec.customer_id,
        remitter_text=f"Payment {inv['ref']}",
        bank_reference="FT26332ABC01",
    )
    assert p["status"] == "unallocated"
    assert p["unallocated_amount"] == "12450.0000"
    (best, *_) = await suggestions(client, ws, p["id"])
    assert best["kind"] == "exact"
    assert best["allocatable"] is True
    assert best["auto_apply_eligible"] is False  # auto-apply is off by default
    assert {r["code"] for r in best["reasons"]} == {
        "amount_exact",
        "reference_match",
        "buyer_match",
    }
    assert float(best["confidence"]) >= 0.95
    result = await allocate(client, ws, p["id"], confirm(best), confidence=best["confidence"])
    assert result["payment"]["status"] == "allocated"
    assert result["payment"]["unallocated_amount"] == "0.0000"
    (alloc,) = result["payment"]["allocations"]
    assert alloc["method"] == "confirmed"
    assert alloc["invoice_ref"] == inv["ref"]
    (paid,) = result["invoices"]
    assert paid["status"] == "paid"
    assert paid["outstanding_amount"] == "0.0000"
    assert paid["settled_on"] == "2026-12-01"
    # IN workspace: realisation starts at "payment received".
    assert len(result["realisation_ids"]) == 1
    # Collection timers are cancelled once paid.
    async with tenant_session(
        TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM), ws.sessions
    ) as s:
        statuses = (
            (
                await s.execute(
                    text("SELECT status FROM timers WHERE subject_id = :i"), {"i": inv["id"]}
                )
            )
            .scalars()
            .all()
        )
    assert set(statuses) == {"cancelled"}
    assert (await suggestions(client, ws, p["id"])) == []
    r = await client.post(
        f"{PAYMENTS}/{p['id']}/allocate", json={"lines": confirm(best)}, headers=ws.headers()
    )
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "nothing_left"


async def test_short_by_bank_charges(client: httpx.AsyncClient, ws: Workspace) -> None:
    rec = await receivable(client, ws)
    p = await payment(
        client, ws, "12405.00", payer_party_id=rec.customer_id, remitter_text=rec.invoice["ref"]
    )
    (best, *_) = await suggestions(client, ws, p["id"])
    assert best["kind"] == "bank_charges"
    assert best["kind_label"] == "Short by bank charges"
    labels = [r["label"] for r in best["reasons"]]
    assert "Short USD 45.00 · bank charges, confirm" in labels
    assert best["lines"][0]["bank_charges"] == "45.0000"
    result = await allocate(client, ws, p["id"], confirm(best))
    assert result["invoices"][0]["status"] == "paid"
    assert result["payment"]["allocations"][0]["bank_charges"] == "45.0000"


async def test_charges_beyond_the_band_are_refused(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    rec = await receivable(client, ws)
    p = await payment(client, ws, "12000.00")
    lines = [{"invoice_id": rec.invoice["id"], "amount": "12000.00", "bank_charges": "450.00"}]
    r = await client.post(
        f"{PAYMENTS}/{p['id']}/allocate", json={"lines": lines}, headers=ws.headers()
    )
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "allocation_charges_too_high"


async def test_partial_payments_then_the_rest(client: httpx.AsyncClient, ws: Workspace) -> None:
    rec = await receivable(client, ws)
    inv_id = rec.invoice["id"]
    first = await payment(client, ws, "6000.00", payer_party_id=rec.customer_id)
    (best, *_) = await suggestions(client, ws, first["id"])
    assert best["kind"] == "partial"
    result = await allocate(client, ws, first["id"], confirm(best))
    assert result["invoices"][0]["status"] == "partially_paid"
    assert result["invoices"][0]["outstanding_amount"] == "6450.0000"
    second = await payment(client, ws, "6450.00", payer_party_id=rec.customer_id)
    (best, *_) = await suggestions(client, ws, second["id"])
    assert best["kind"] == "exact"
    result = await allocate(client, ws, second["id"], confirm(best))
    assert result["invoices"][0]["status"] == "paid"
    detail = ok(await client.get(f"{INVOICES}/{inv_id}", headers=ws.headers()))
    assert [a["amount"] for a in detail["allocations"]] == ["6000.0000", "6450.0000"]


async def test_one_payment_several_invoices(client: httpx.AsyncClient, ws: Workspace) -> None:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    a = await invoice(client, ws, so["id"], amount="5000.00", due_date="2026-12-10")
    b = await invoice(client, ws, so["id"], amount="7450.00", due_date="2026-12-20")
    p = await payment(
        client, ws, "12420.00", payer_party_id=cust, remitter_text=f"{a['ref']} {b['ref']}"
    )
    (best, *_) = await suggestions(client, ws, p["id"])
    assert best["kind"] == "multi_invoice"
    result = await allocate(client, ws, p["id"], confirm(best))
    by_id = {i["id"]: i for i in result["invoices"]}
    assert by_id[a["id"]]["status"] == "paid"
    assert by_id[b["id"]]["status"] == "paid"
    charges = {x["invoice_id"]: x["bank_charges"] for x in result["payment"]["allocations"]}
    assert charges == {a["id"]: "0.0000", b["id"]: "30.0000"}


async def test_overpayment_leaves_a_credit(client: httpx.AsyncClient, ws: Workspace) -> None:
    rec = await receivable(client, ws)
    p = await payment(
        client, ws, "13000.00", payer_party_id=rec.customer_id, remitter_text=rec.invoice["ref"]
    )
    (best, *_) = await suggestions(client, ws, p["id"])
    assert best["kind"] == "overpayment"
    assert best["unallocated"] == "550.0000"
    result = await allocate(client, ws, p["id"], confirm(best))
    assert result["payment"]["status"] == "partially_allocated"
    assert result["payment"]["unallocated_amount"] == "550.0000"
    lines = [{"invoice_id": rec.invoice["id"], "amount": "1.00"}]
    r = await client.post(
        f"{PAYMENTS}/{p['id']}/allocate", json={"lines": lines}, headers=ws.headers()
    )
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "allocation_invoice_closed"


async def test_allocation_guards(client: httpx.AsyncClient, ws: Workspace) -> None:
    rec = await receivable(client, ws)
    p = await payment(client, ws, "20000.00")
    url = f"{PAYMENTS}/{p['id']}/allocate"
    inv = rec.invoice["id"]
    cases: list[tuple[dict[str, Any], int, str | None]] = [
        ({"lines": [{"invoice_id": inv, "amount": "12451.00"}]}, 422, "allocation_exceeds_invoice"),
        ({"lines": [{"invoice_id": inv, "amount": "20001.00"}]}, 422, "allocation_exceeds_payment"),
        ({"lines": [{"invoice_id": inv, "amount": "1.005"}]}, 422, "allocation_currency"),
        ({"lines": [{"invoice_id": inv, "amount": 1.5}]}, 422, None),
        (
            {"lines": [{"invoice_id": inv, "amount": "1"}, {"invoice_id": inv, "amount": "1"}]},
            422,
            None,
        ),
        ({"lines": []}, 422, None),
        (
            {"lines": [{"invoice_id": "00000000-0000-0000-0000-000000000000", "amount": "1"}]},
            404,
            None,
        ),
    ]
    for body, code, err in cases:
        r = await client.post(url, json=body, headers=ws.headers())
        assert r.status_code == code, (body, r.text)
        if err:
            assert r.json()["details"]["code"] == err
    stale = await client.post(
        url, json={"lines": [{"invoice_id": inv, "amount": "1"}]}, headers=if_match(ws.headers(), 9)
    )
    assert stale.status_code == 412
    good = await client.post(
        url, json={"lines": [{"invoice_id": inv, "amount": "1"}]}, headers=if_match(ws.headers(), 1)
    )
    assert good.status_code == 200
    assert good.headers["ETag"] == 'W/"2"'
    missing = await client.post(
        f"{PAYMENTS}/00000000-0000-0000-0000-000000000000/allocate",
        json={"lines": [{"invoice_id": inv, "amount": "1"}]},
        headers=ws.headers(),
    )
    assert missing.status_code == 404


async def test_other_currency_needs_a_recorded_rate(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    rec = await receivable(client, ws, price="10.8500")  # USD 10,850.00
    p = await payment(
        client,
        ws,
        "10000.00",
        currency="EUR",
        payer_party_id=rec.customer_id,
        remitter_text=rec.invoice["ref"],
    )
    (best, *_) = await suggestions(client, ws, p["id"])
    assert best["kind"] == "currency_mismatch"
    assert best["allocatable"] is False
    assert "no_fx_rate" in {r["code"] for r in best["reasons"]}
    lines = [{"invoice_id": rec.invoice["id"], "amount": "10000.00"}]
    r = await client.post(
        f"{PAYMENTS}/{p['id']}/allocate", json={"lines": lines}, headers=ws.headers()
    )
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "allocation_needs_rate"

    rate = await post(
        client,
        FX,
        {"base": "EUR", "quote": "USD", "rate_date": "2026-11-30", "rate": "1.085"},
        ws.headers(),
    )
    assert rate["rate"] == "1.08500000"
    (best, *_) = await suggestions(client, ws, p["id"])
    assert best["kind"] == "exact"
    assert best["lines"][0]["fx_rate_id"] == rate["id"]
    assert best["lines"][0]["invoice_amount"] == "10850.0000"
    result = await allocate(client, ws, p["id"], lines)
    (alloc,) = result["payment"]["allocations"]
    assert alloc["fx_rate"] == "1.08500000"
    assert alloc["invoice_currency"] == "USD"
    assert result["invoices"][0]["status"] == "paid"


async def test_fx_rates_upsert_and_list(client: httpx.AsyncClient, ws: Workspace) -> None:
    body = {"base": "usd", "quote": "INR", "rate_date": "2026-12-01", "rate": "83.12345678"}
    first = await post(client, FX, body, ws.headers())
    again = await post(client, FX, {**body, "rate": "83.2"}, ws.headers())
    assert again["id"] == first["id"]
    assert again["rate"] == "83.20000000"
    listed = ok(await client.get(FX, params={"base": "USD"}, headers=ws.headers()))
    assert [r["id"] for r in listed["items"]] == [first["id"]]
    for bad in (
        {**body, "quote": "USD"},
        {**body, "rate": "0"},
        {**body, "rate": 83.1},
        {**body, "quote": "XAU"},
    ):
        r = await client.post(FX, json=bad, headers=ws.headers())
        assert r.status_code == 422, bad


async def test_payment_recording_validation(client: httpx.AsyncClient, ws: Workspace) -> None:
    base = {"amount": "100.00", "currency": "USD", "value_date": "2026-12-01"}
    cases = [
        ({**base, "amount": "100.005"}, 422),
        ({**base, "amount": 100.0}, 422),
        ({**base, "amount": "0"}, 422),
        ({**base, "currency": "XXX"}, 422),
        ({**base, "converted_amount": "8312.00"}, 422),
        (
            {
                **base,
                "converted_amount": "9999.00",
                "converted_currency": "INR",
                "fx_rate": "83.12",
                "fx_rate_date": "2026-12-01",
            },
            422,
        ),
        ({**base, "source": "statement_line"}, 422),
        ({**base, "payer_party_id": "00000000-0000-0000-0000-000000000000"}, 422),
    ]
    for body, code in cases:
        r = await client.post(PAYMENTS, json=body, headers=ws.headers())
        assert r.status_code == code, (body, r.text)
    converted = await payment(
        client,
        ws,
        "100.00",
        converted_amount="8312.00",
        converted_currency="INR",
        fx_rate="83.12",
        fx_rate_date="2026-12-01",
        source="advice_email",
    )
    assert converted["fx_rate"] == "83.12000000"
    assert converted["source"] == "advice_email"


async def test_duplicate_bank_line_is_refused_and_flagged(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    rec = await receivable(client, ws)
    first = await payment(client, ws, "500.00", bank_reference="FT-DUP-1")
    r = await client.post(
        PAYMENTS,
        json={
            "amount": "500.00",
            "currency": "USD",
            "value_date": "2026-12-01",
            "bank_reference": "ft-dup-1",
        },
        headers=ws.headers(),
    )
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "duplicate_payment"
    # Same reference, another amount: recorded, but its suggestions are flagged.
    second = await payment(
        client,
        ws,
        "12450.00",
        bank_reference="FT-DUP-1",
        payer_party_id=rec.customer_id,
        remitter_text=rec.invoice["ref"],
    )
    (best, *_) = await suggestions(client, ws, second["id"])
    assert float(best["confidence"]) <= 0.3
    assert [w["code"] for w in best["warnings"]] == ["duplicate_reference"]
    assert first["id"] != second["id"]


async def test_auto_apply_only_under_the_threshold(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    settings = ok(await client.get(f"{PAYMENTS}/settings", headers=ws.headers()))
    assert settings["auto_apply_max_amount"] is None
    r = await client.put(
        f"{PAYMENTS}/settings",
        json={"auto_apply_max_amount": "15000.00", "auto_apply_currency": "USD"},
        headers=if_match(ws.headers(), settings["version"]),
    )
    assert ok(r)["auto_apply_currency"] == "USD"
    small = await receivable(client, ws)
    auto = await payment(
        client, ws, "12450.00", payer_party_id=small.customer_id, remitter_text=small.invoice["ref"]
    )
    assert auto["status"] == "allocated"
    assert auto["allocations"][0]["method"] == "auto"
    big = await receivable(client, ws, price="20.0000")  # USD 20,000.00: above the limit
    manual = await payment(
        client, ws, "20000.00", payer_party_id=big.customer_id, remitter_text=big.invoice["ref"]
    )
    assert manual["status"] == "unallocated"
    (best, *_) = await suggestions(client, ws, manual["id"])
    assert best["auto_apply_eligible"] is False
    # Bank charges never auto-apply: a person confirms the shortfall.
    short = await receivable(client, ws)
    p = await payment(
        client, ws, "12405.00", payer_party_id=short.customer_id, remitter_text=short.invoice["ref"]
    )
    assert p["status"] == "unallocated"


async def test_settings_validation(client: httpx.AsyncClient, ws: Workspace) -> None:
    for body in (
        {"auto_apply_max_amount": "100"},
        {"charges_tolerance_pct": "25"},
        {"auto_apply_min_confidence": "0.2"},
        {"reminder_min_gap_days": 0},
    ):
        r = await client.put(f"{PAYMENTS}/settings", json=body, headers=ws.headers())
        assert r.status_code == 422, body
    r = await client.put(
        f"{PAYMENTS}/settings",
        json={"charges_tolerance_pct": "1", "charges_caps": {"usd": "10"}},
        headers=ws.headers(),
    )
    data = ok(r)
    assert data["charges_caps"] == {"USD": "10.0000"}
    stale = await client.put(f"{PAYMENTS}/settings", json={}, headers=if_match(ws.headers(), 1))
    assert stale.status_code == 412


CSV = """\
Value Date,Description,Reference,Remitter,Amount,Currency
01/12/2026,{ref},FT-CSV-1,Rhein Chemie Synthetic GmbH,"12,450.00",USD
01/12/2026,Bank charges,CHG1,,-25.00,USD
01/12/2026,Advance,FT-CSV-2,Someone Synthetic,300.00,USD
bad-date,x,FT-CSV-3,,1.00,USD
"""

MT940 = """\
:20:STMT-SYN
:25:SYNTH0001/1
:28C:1/1
:60F:C261130USD0,00
:61:2612011201CD500,00NTRFNONREF//FT-MT-1
:86:/ORDP//NAME/BUSAN TEXTILE SYNTHETIC CO/REMI/PAYMENT
:61:261201D10,00NCHGNONREF//CHG-MT
:86:Charges
:62F:C261201USD490,00
-"""


async def test_statement_import_csv_and_reimport(client: httpx.AsyncClient, ws: Workspace) -> None:
    rec = await receivable(client, ws)
    data = CSV.format(ref=rec.invoice["ref"]).encode()
    files = {"file": ("statement.csv", data, "text/csv")}
    result = await post_file(client, ws, files)
    assert result["format"] == "csv"
    assert [p["amount"] for p in result["created"]] == ["12450.0000", "300.0000"]
    assert all(p["source"] == "statement_line" for p in result["created"])
    assert result["skipped_debits"] == 1
    assert [i["code"] for i in result["issues"]] == ["bad_date"]
    first = result["created"][0]
    (best, *_) = await suggestions(client, ws, first["id"])
    assert best["kind"] == "exact"
    assert "reference_match" in {r["code"] for r in best["reasons"]}
    again = await post_file(client, ws, files)
    assert again["created"] == []
    assert again["skipped_duplicates"] == 2


async def test_statement_import_mt940(client: httpx.AsyncClient, ws: Workspace) -> None:
    result = await post_file(client, ws, {"file": ("stmt.sta", MT940.encode(), "text/plain")})
    assert result["format"] == "mt940"
    assert result["account"] == "SYNTH0001/1"
    (line,) = result["created"]
    assert line["payer_name"] == "BUSAN TEXTILE SYNTHETIC CO"
    assert line["bank_reference"] == "FT-MT-1"
    assert result["skipped_debits"] == 1


async def test_statement_errors(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.post(
        f"{PAYMENTS}/statements",
        files={"file": ("x.csv", b"foo,bar\n1,2\n", "text/csv")},
        headers=ws.headers(),
    )
    assert r.status_code == 422
    assert r.json()["details"]["reason"] == "csv_no_header"
    no_ccy = await post_file(
        client,
        ws,
        {"file": ("x.csv", b"Date,Amount\n2026-12-01,10\n", "text/csv")},
        data={"currency": "eur"},
    )
    assert [p["currency"] for p in no_ccy["created"]] == ["EUR"]


async def post_file(
    client: httpx.AsyncClient,
    ws: Workspace,
    files: dict[str, tuple[str, bytes, str]],
    data: dict[str, str] | None = None,
) -> dict[str, Any]:
    r = await client.post(f"{PAYMENTS}/statements", files=files, data=data, headers=ws.headers())
    return ok(r, 201)


async def test_payment_lists_and_detail(client: httpx.AsyncClient, ws: Workspace) -> None:
    a = await payment(client, ws, "1.00")
    b = await payment(client, ws, "2.00")
    page = ok(await client.get(PAYMENTS, params={"limit": 1}, headers=ws.headers()))
    assert [p["id"] for p in page["items"]] == [b["id"]]
    rest = ok(
        await client.get(PAYMENTS, params={"cursor": page["next_cursor"]}, headers=ws.headers())
    )
    assert a["id"] in [p["id"] for p in rest["items"]]
    filtered = ok(await client.get(PAYMENTS, params={"status": "allocated"}, headers=ws.headers()))
    assert filtered["items"] == []
    r = await client.get(f"{PAYMENTS}/{a['id']}", headers=ws.headers())
    assert ok(r)["amount"] == "1.0000"
    assert r.headers["ETag"] == 'W/"1"'
    for url in (
        f"{PAYMENTS}/00000000-0000-0000-0000-000000000000",
        f"{PAYMENTS}/00000000-0000-0000-0000-000000000000/suggestions",
    ):
        assert (await client.get(url, headers=ws.headers())).status_code == 404


async def test_idempotent_payment_create(client: httpx.AsyncClient, ws: Workspace) -> None:
    headers = {**ws.headers(), "Idempotency-Key": "pay-once"}
    body = {"amount": "10.00", "currency": "USD", "value_date": "2026-12-01"}
    first = ok(await client.post(PAYMENTS, json=body, headers=headers), 201)
    again = ok(await client.post(PAYMENTS, json=body, headers=headers), 201)
    assert first["id"] == again["id"]
