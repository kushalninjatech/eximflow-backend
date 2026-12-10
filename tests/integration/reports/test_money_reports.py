"""Receivables ageing (RPT-06), realisation pending (RPT-07), incentives pending (RPT-08) and the
export register (RPT-09) on the real database, built through the API: buckets in FC and base at
the listed rate, the pack's realisation deadline, shipping-bill data with the pack's labels,
amounts only for finance, and reports a workspace's pack has no use for don't exist there."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.customs.conftest import sb_body
from tests.integration.reports.support import (
    API,
    NOW,
    REPORTS,
    SHIP,
    cargo,
    fx,
    invoice,
    ok,
    order,
    party,
    product,
    report,
    shipment,
    so_line,
    total,
)

pytestmark = pytest.mark.asyncio
AMOUNTS = {"outstanding", "bucket_current", "bucket_1_30", "outstanding_base", "base_rate"}


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


@dataclass(frozen=True)
class Money:
    alpha: str
    busan: str
    shipment: str
    sb: dict[str, Any]
    usd: dict[str, Any]
    eur: dict[str, Any]


async def _money(client: httpx.AsyncClient, ws: Workspace) -> Money:
    h = ws.headers()
    alpha = await party(client, ws, "Alpha Chemie Synthetic GmbH", ["customer"])
    busan = await party(client, ws, "Busan Synthetic Co", ["customer"], country="KR")
    acetone = await product(client, ws)
    so_usd = await order(client, ws, alpha, [so_line(acetone, "1000", "12.4500")])
    so_eur = await order(client, ws, busan, [so_line(acetone, "500", "3.0000")], currency="EUR")
    sid = await shipment(client, ws, alpha, so_id=so_usd["id"])
    await cargo(client, ws, sid, so_usd["lines"][0]["id"], "1000", hs="29141100")
    await ok(
        await client.post(
            f"{SHIP}/{sid}/transport-documents",
            json={"number": "SYNBL0421", "on_board_date": "2026-10-18"},
            headers=h,
        ),
        201,
    )
    sb = await ok(
        await client.post(
            f"{API}/customs-declarations",
            json=sb_body(
                sid,
                number="7800421",
                declaration_date="2026-10-14",
                value="12450.00",
                exchange_rate="84.00",
                lines=[
                    {
                        "description": "Acetone, 160 kg drums",
                        "tariff_code": "29141100",
                        "quantity": "1000",
                        "quantity_unit": "KGM",
                        "value": "12450.00",
                        "data": {
                            "scheme_code": "19",
                            "rodtep": True,
                            "drawback_serial_no": "290101",
                        },
                    }
                ],
            ),
            headers=h,
        ),
        201,
    )
    await ok(
        await client.post(
            f"{API}/customs-declarations/{sb['id']}/events",
            json={"kind": "leo", "date": "2026-10-15"},
            headers=h,
        ),
        201,
    )
    usd = await invoice(
        client, ws, so_usd["id"], shipment_id=sid, issue_date="2026-10-15", payment_terms_days=30
    )
    eur = await invoice(client, ws, so_eur["id"], issue_date="2026-11-25", payment_terms_days=60)
    payment = await ok(
        await client.post(
            f"{API}/payments",
            json={
                "amount": "8000.00",
                "currency": "USD",
                "value_date": "2026-11-30",
                "bank_reference": "SYN-UTR-0421",
                "bank_charges": "25.00",
            },
            headers=h,
        ),
        201,
    )
    await ok(
        await client.post(
            f"{API}/payments/{payment['id']}/allocate",
            json={
                "lines": [{"invoice_id": usd["id"], "amount": "8000.00", "bank_charges": "25.00"}]
            },
            headers=h,
        )
    )
    await fx(client, ws, "USD", "INR", "84.00", "2026-11-30")
    return Money(alpha, busan, sid, sb, usd, eur)


async def test_receivables_ageing(client: httpx.AsyncClient, ws: Workspace) -> None:
    m = await _money(client, ws)
    h = ws.headers()
    data = await report(client, h, "receivables-ageing")
    rows = {r["values"]["invoice_ref"]: r["values"] for r in data["rows"]}
    usd = rows[m.usd["ref"]]
    assert (usd["due_date"], usd["days_overdue"], usd["bucket"]) == ("2026-11-14", 17, "1_30")
    assert (usd["outstanding"], usd["bucket_1_30"], usd["bucket_current"]) == (
        "4425.0000",
        "4425.0000",
        None,
    )
    assert (usd["outstanding_base"], usd["base_rate"], usd["base_rate_date"]) == (
        "371700.00",
        "84.00000000",
        "2026-11-30",
    )
    eur = rows[m.eur["ref"]]
    assert (eur["bucket"], eur["days_overdue"], eur["outstanding_base"]) == ("current", 0, None)
    assert total(data["totals"], "outstanding") == [("EUR", "1500.0000"), ("USD", "4425.0000")]
    assert total(data["totals"], "bucket_1_30") == [("USD", "4425.0000")]
    assert total(data["totals"], "outstanding_base") == [("INR", None)]
    assert data["missing_rates"] == ["EUR"]
    # The same base figure as the ageing endpoint (one invoice per bucket and currency here).
    ageing = await ok(await client.get(f"{API}/payments/ageing?currency=USD", headers=h))
    assert ageing["base"]["total"] == "371700.0000"
    grouped = await report(client, h, "receivables-ageing", group_by="customer")
    blocks = {g["key"]: g for g in grouped["groups"]}
    assert total(blocks[m.alpha], "bucket_1_30") == [("USD", "4425.0000")]
    assert total(blocks[m.alpha], "outstanding_base") == [("INR", "371700.00")]
    assert total(blocks[m.busan], "outstanding_base") == [("INR", None)]
    late = await report(client, h, "receivables-ageing", filters={"overdue_only": True})
    assert [r["values"]["invoice_ref"] for r in late["rows"]] == [m.usd["ref"]]
    buckets = await report(client, h, "receivables-ageing", filters={"bucket": ["current"]})
    assert [r["values"]["invoice_ref"] for r in buckets["rows"]] == [m.eur["ref"]]
    manual_only = await report(client, h, "receivables-ageing", filters={"rate_source": "manual"})
    assert sorted(manual_only["missing_rates"]) == ["EUR", "USD"]
    # Ops and viewers chase invoices, not money: no amount columns at all.
    viewer = await ws.add_member(Role.VIEWER)
    hidden = await report(client, viewer, "receivables-ageing")
    assert hidden["amounts_visible"] is False
    assert not AMOUNTS & {c["key"] for c in hidden["columns"]}
    assert {r["values"]["bucket"] for r in hidden["rows"]} == {"1_30", "current"}
    assert hidden["rates"] == []
    assert hidden["totals"]["values"] == {}


async def test_realisation_pending(client: httpx.AsyncClient, ws: Workspace) -> None:
    m = await _money(client, ws)
    h = ws.headers()
    data = await report(client, h, "realisation-pending")
    rows = {r["values"]["invoice_ref"]: r["values"] for r in data["rows"]}
    usd = rows[m.usd["ref"]]
    # The pack's period in force on the invoice date (9 months from 1 Oct 2026 for USD).
    assert (usd["deadline"], usd["days_left"], usd["overdue"]) == ("2027-07-15", 226, False)
    assert (usd["received"], usd["outstanding"], usd["awaiting_certificate"]) == (
        "8000.0000",
        "4425.0000",
        "8000.0000",
    )
    assert usd["progress"] == "part_received"
    assert (usd["declaration_number"], usd["declaration_date"], usd["port"]) == (
        "7800421",
        "2026-10-14",
        "INNSA1",
    )
    eur = rows[m.eur["ref"]]
    assert (eur["progress"], eur["deadline"], eur["declaration_number"]) == (
        "not_received",
        "2027-08-25",
        None,
    )
    columns = {c["key"]: c["label"] for c in data["columns"]}
    assert columns["declaration_number"] == "Shipping bill number"
    assert columns["port"] == "Port code"
    only = await report(client, h, "realisation-pending", filters={"progress": ["part_received"]})
    assert [r["values"]["invoice_ref"] for r in only["rows"]] == [m.usd["ref"]]
    by = await report(client, h, "realisation-pending", group_by="progress")
    assert {g["key"]: g["label"] for g in by["groups"]} == {
        "not_received": "Nothing received",
        "part_received": "Part received",
    }
    assert total(data["totals"], "awaiting_certificate") == [("EUR", "0"), ("USD", "8000.0000")]


async def test_incentives_pending(client: httpx.AsyncClient, ws: Workspace) -> None:
    m = await _money(client, ws)
    h = ws.headers()
    facts = {"invoice_value": "12450.00", "invoice_currency": "USD"}
    # #703: the filed shipping bill opened the RoDTEP (and drawback) claims; fill in RoDTEP.
    opened = await ok(
        await client.get(f"{API}/incentives", params={"shipment_id": m.shipment}, headers=h)
    )
    (found,) = [c for c in opened["items"] if c["programme_code"] == "RODTEP"]
    assert found["customs_declaration_id"] == m.sb["id"]
    rodtep = await ok(
        await client.patch(
            f"{API}/incentives/{found['id']}",
            json={
                "declaration_data": facts,
                "currency": "INR",
                "expected_amount": "8715.00",
                "claim_deadline": "2026-11-30",
            },
            headers={**h, "If-Match": f'W/"{found["version"]}"'},
        )
    )
    igst = await ok(
        await client.post(
            f"{API}/incentives",
            json={
                "shipment_id": m.shipment,
                "programme_code": "IGST_REFUND",
                "declaration_ref": "7800421",
                "declaration_date": "2026-10-14",
                "declaration_data": {**facts, "egm_filed": False},
                "currency": "INR",
                "expected_amount": "188244.00",
            },
            headers=h,
        ),
        201,
    )
    data = await report(client, h, "incentives-pending")
    rows = {r["id"]: r["values"] for r in data["rows"]}
    one = rows[rodtep["id"]]
    assert (one["programme"], one["status"], one["pending"]) == ("RODTEP", "eligible", "8715.0000")
    assert (one["overdue"], one["days_left"]) == (True, -1)
    assert one["declaration_number"] == "7800421"
    two = rows[igst["id"]]
    assert two["status"] == "blocked"
    assert two["blockers"] >= 1
    assert two["blocker"]
    programme = next(c for c in data["columns"] if c["key"] == "programme")
    assert {o["code"]: o["label"] for o in programme["options"]}["RODTEP"].startswith("RoDTEP")
    blocked = await report(client, h, "incentives-pending", filters={"blocked_only": True})
    assert [r["id"] for r in blocked["rows"]] == [igst["id"]]
    assert total(data["totals"], "pending") == [("INR", "196959.0000")]
    grouped = await report(client, h, "incentives-pending", group_by="programme")
    # #703: the SB's scheme-19 line also opened a drawback claim.
    assert {g["key"] for g in grouped["groups"]} == {"RODTEP", "IGST_REFUND", "DRAWBACK"}
    r = await client.get(
        f"{REPORTS}/incentives-pending", params={"filters": '{"programme": ["MEIS"]}'}, headers=h
    )
    assert r.status_code == 422


async def test_export_register(client: httpx.AsyncClient, ws: Workspace) -> None:
    m = await _money(client, ws)
    h = ws.headers()
    data = await report(client, h, "export-register")
    rows = {r["values"]["invoice_ref"]: r["values"] for r in data["rows"]}
    usd = rows[m.usd["ref"]]
    assert (usd["declaration_number"], usd["port"], usd["cleared_on"]) == (
        "7800421",
        "INNSA1",
        "2026-10-15",
    )
    assert (usd["fob_currency"], usd["fob_value"], usd["fob_base_currency"]) == (
        "USD",
        "12450.0000",
        "INR",
    )
    assert (usd["fob_base"], usd["fob_rate"]) == ("1045800.0000", "84.000000")
    assert (usd["hs_codes"], usd["bl_number"], usd["bl_date"]) == (
        "29141100",
        "SYNBL0421",
        "2026-10-18",
    )
    assert (usd["invoice_value"], usd["realised"], usd["realisation"]) == (
        "12450.0000",
        "8000.0000",
        "part_received",
    )
    assert usd["certificate_number"] is None
    # HS codes come from each invoice's own shipment (none here).
    assert rows[m.eur["ref"]]["hs_codes"] is None
    labels = {c["key"]: c["label"] for c in data["columns"]}
    assert labels["declaration_number"] == "Shipping bill number"
    assert labels["fob_value"] == "FOB value"
    assert labels["certificate_number"] == "e-BRC number"
    missing = await report(client, h, "export-register", filters={"missing_declaration": True})
    assert [r["values"]["invoice_ref"] for r in missing["rows"]] == [m.eur["ref"]]
    by_month = await report(client, h, "export-register", group_by="invoice_month")
    assert [g["key"] for g in by_month["groups"]] == ["2026-10", "2026-11"]
    assert total(data["totals"], "fob_base") == [("INR", "1045800.0000")]
    viewer = await ws.add_member(Role.VIEWER)
    seen = await report(client, viewer, "export-register")
    keys = {c["key"] for c in seen["columns"]}
    assert "fob_value" in keys
    assert not {"invoice_value", "realised"} & keys


async def test_reports_the_pack_has_no_use_for(
    client: httpx.AsyncClient, other_ws: Workspace
) -> None:
    h = other_ws.headers()
    catalogue = await ok(await client.get(REPORTS, headers=h))
    keys = {i["key"] for i in catalogue["items"]}
    assert "realisation-pending" not in keys
    assert {"order-book", "export-register", "receivables-ageing"} <= keys
    register = next(i for i in catalogue["items"] if i["key"] == "export-register")
    assert "certificate_number" not in {c["key"] for c in register["columns"]}
    r = await client.get(f"{REPORTS}/realisation-pending", headers=h)
    assert r.status_code == 404
    assert (await report(client, h, "export-register"))["rows"] == []
