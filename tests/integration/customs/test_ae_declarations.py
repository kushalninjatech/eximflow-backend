"""UAE export declarations (#114) through the API: the AE schema checks the customs client code and
the tariff-digit flow, and the exit certificate needs its number and marks the declaration exited
(AC2). All numbers are synthetic."""

from __future__ import annotations

import httpx
import pytest

from tests.integration.conftest import WorkspaceFactory
from tests.integration.customs.conftest import API, code, event, make_shipment, ok, sb_date

pytestmark = pytest.mark.asyncio
URL = f"{API}/customs-declarations"


def ae_export(shipment_id: str, **overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "shipment_id": shipment_id,
        "type_code": "EXPORT_DECLARATION",
        "number": "1012345678901",
        "declaration_date": sb_date().isoformat(),
        "currency": "USD",
        "value": "45000.50",
        "exchange_rate": "3.6725",
        "data": {"customs_client_code": "AE-1234567", "exit_point": "Jebel Ali"},
        "lines": [
            {
                "description": "Synthetic resin, 25 kg bags",
                "tariff_code": "39073000",
                "quantity": "20000",
                "quantity_unit": "KGM",
                "value": "45000.50",
                "data": {"net_mass_kg": "20000"},
            }
        ],
    }
    body.update(overrides)
    return body


async def test_ac2_ae_exit_certificate_needs_its_number_and_exits_the_declaration(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    ws = await make_workspace(country="AE", currency="AED", fiscal_year_start_month=1)
    sid = (await make_shipment(client, ws, origin_country="AE", pol="AEJEA"))["id"]

    # The AE schema applies: no client code, refused.
    r = await client.post(
        URL, json=ae_export(sid, data={"exit_point": "Jebel Ali"}), headers=ws.headers()
    )
    assert r.status_code == 422, r.text
    assert "customs_client_code" in r.text

    # A local export to the rest of the world on 8 digits: filed, no tariff warning.
    d = await ok(await client.post(URL, json=ae_export(sid), headers=ws.headers()), 201)
    assert (d["country"], d["type_code"], d["status"]) == ("AE", "EXPORT_DECLARATION", "filed")
    assert d["data"]["customs_client_code"] == "AE-1234567"
    assert d["warnings"] == []

    cleared = await event(client, ws, d["id"], "cleared")
    assert cleared.status_code in (200, 201), cleared.text
    assert cleared.json()["status"] == "cleared"

    # The exit certificate's number is required.
    missing = await event(client, ws, d["id"], "exit_certificate")
    assert missing.status_code == 422, missing.text
    assert code(missing) == "event_ref_required"
    still = await ok(await client.get(f"{URL}/{d['id']}", headers=ws.headers()))
    assert still["status"] == "cleared"
    assert still["exited_on"] is None

    # With it, the declaration is exited and keeps the certificate number.
    exited = await event(client, ws, d["id"], "exit_certificate", ref="EC-26-000123")
    assert exited.status_code in (200, 201), exited.text
    after = await ok(await client.get(f"{URL}/{d['id']}", headers=ws.headers()))
    assert after["status"] == "completed"
    assert after["exited_on"] == sb_date().isoformat()
    assert after["exit_ref"] == "EC-26-000123"
    assert [e["kind"] for e in after["events"]] == ["cleared", "exit_certificate"]

    # A second exit certificate is refused.
    again = await event(client, ws, d["id"], "exit_certificate", ref="EC-26-000124")
    assert again.status_code == 409, again.text
    assert code(again) == "already_exited"


async def test_ae_twelve_digit_export_to_the_rest_of_the_world_is_filed_with_a_warning(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    ws = await make_workspace(country="AE", currency="AED", fiscal_year_start_month=1)
    sid = (await make_shipment(client, ws, origin_country="AE", pol="AEJEA"))["id"]
    lines = [
        {
            "description": "Synthetic resin, 25 kg bags",
            "tariff_code": "390730000000",
            "quantity": "20000",
            "quantity_unit": "KGM",
            "value": "45000.50",
        }
    ]
    d = await ok(
        await client.post(URL, json=ae_export(sid, lines=lines), headers=ws.headers()), 201
    )
    assert d["status"] == "filed"
    assert [(w["field"], w["code"]) for w in d["warnings"]] == [
        ("lines.1.tariff_code", "tariff_code_12_digits")
    ]
