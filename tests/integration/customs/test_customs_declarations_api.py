"""Customs declarations over HTTP (CUS-01/04/05, ADR 0098): IN shipping bill validation, events,
the register, concurrency, permissions, tenants and the regulatory track (ADR 0101)."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.customs.conftest import (
    API,
    code,
    declaration,
    event,
    make_shipment,
    match,
    ok,
    sb_body,
    sb_date,
    shipment_states,
    today,
    waive_all,
)

pytestmark = pytest.mark.asyncio
URL = f"{API}/customs-declarations"


async def test_declaration_types_come_from_the_pack(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    types = await ok(
        await client.get(
            f"{API}/customs-declaration-types",
            params={"country": "IN", "direction": "export"},
            headers=ws.headers(),
        )
    )
    assert [t["code"] for t in types] == ["SHIPPING_BILL"]
    sb = types[0]
    assert sb["base_currency"] == "INR"
    assert sb["value_basis"] == "FOB"
    assert {f["key"] for f in sb["fields"]} >= {"sb_type", "igst_status", "lut_arn"}
    assert {f["key"] for f in sb["line_fields"]} >= {"rodtep", "drawback", "licence_number"}
    assert [e["code"] for e in sb["events"]] == ["leo", "egm", "amendment"]
    # Default: the workspace's country, both directions; a country without a deep pack is generic.
    both = await ok(await client.get(f"{API}/customs-declaration-types", headers=ws.headers()))
    assert {t["code"] for t in both} == {"SHIPPING_BILL", "BILL_OF_ENTRY"}
    sg = await ok(
        await client.get(
            f"{API}/customs-declaration-types", params={"country": "SG"}, headers=ws.headers()
        )
    )
    assert {t["base_currency"] for t in sg} == {"SGD"}
    assert {e["code"] for e in sg[0]["events"]} >= {"release", "amendment"}


async def test_a_valid_shipping_bill_is_filed(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = (await make_shipment(client, ws))["id"]
    r = await client.post(URL, json=sb_body(sid), headers=ws.headers())
    d = await ok(r, 201)
    assert r.headers["ETag"] == 'W/"1"'
    assert d["status"] == "filed"
    assert d["country"] == "IN"
    assert d["type_name"] == "Shipping bill"
    assert d["base_currency"] == "INR"
    assert d["value_basis"] == "FOB"
    assert d["base_value"] == "3784542.0500"
    assert d["exchange_rate"] == "84.100000"
    assert d["lines"][0]["line_no"] == 1
    assert d["lines"][0]["data"]["drawback_serial_no"] == "390701"
    assert d["facts"]["rodtep_claimed"] is True
    assert d["facts"]["egm_filed"] is False
    assert d["shipment_ref"]
    assert d["warnings"] == []


async def test_an_invalid_shipping_bill_is_refused_with_every_issue(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    body = sb_body(
        sid,
        customs_office="NSA",
        base_value="1000",
        data={"sb_type": "drawback", "igst_status": "lut"},
        lines=[
            {
                "description": "Resin",
                "tariff_code": "3907",
                "data": {"scheme_code": "19", "colour": "red"},
            }
        ],
    )
    r = await client.post(URL, json=body, headers=ws.headers())
    assert r.status_code == 422
    assert code(r) == "declaration_invalid"
    issues = {(i["field"], i["code"]) for i in r.json()["details"]["issues"]}
    assert ("customs_office", "office_format") in issues
    assert ("base_value", "base_value_mismatch") in issues
    assert ("lines.1.tariff_code", "tariff_code") in issues
    assert ("lines.1.data.colour", "field_unknown") in issues
    listed = await ok(await client.get(URL, params={"shipment_id": sid}, headers=ws.headers()))
    assert listed["items"] == []


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"type_code": "EEI"}, "declaration_type_unknown"),
        ({"type_code": "BILL_OF_ENTRY"}, "declaration_direction"),
        ({"shipment_id": "01937000-0000-7000-8000-000000000009"}, "shipment_not_found"),
    ],
)
async def test_type_direction_and_shipment_are_checked(
    client: httpx.AsyncClient, ws: Workspace, overrides: dict[str, Any], expected: str
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    r = await client.post(URL, json={**sb_body(sid), **overrides}, headers=ws.headers())
    assert r.status_code == 422
    assert code(r) == expected


async def test_schema_errors_are_422(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = (await make_shipment(client, ws))["id"]
    for bad in (
        {"value": 45000.5},  # a float, not exact
        {"lines": [{"description": "x", "quantity": "1"}]},  # a quantity without unit
        {"data": {"sb_type": 1.5}},
    ):
        r = await client.post(URL, json=sb_body(sid, **bad), headers=ws.headers())
        assert r.status_code == 422, (bad, r.text)


async def test_number_and_date_are_unique_and_creates_are_idempotent(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    body = sb_body(sid)
    headers = {**ws.headers(), "Idempotency-Key": f"sb-{uuid.uuid4()}"}
    first = await ok(await client.post(URL, json=body, headers=headers), 201)
    replay = await ok(await client.post(URL, json=body, headers=headers), 201)
    assert replay["id"] == first["id"]
    dup = await client.post(URL, json=body, headers=ws.headers())
    assert dup.status_code == 409
    assert code(dup) == "declaration_number_taken"


async def test_register_filters_and_pages(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = (await make_shipment(client, ws))["id"]
    filed = await declaration(client, ws, sid)
    draft = await declaration(client, ws, sid, number=None, declaration_date=None)
    assert draft["status"] == "draft"
    page = await ok(await client.get(URL, params={"shipment_id": sid}, headers=ws.headers()))
    assert [d["id"] for d in page["items"]] == [draft["id"], filed["id"]]
    only = await ok(
        await client.get(URL, params={"shipment_id": sid, "status": "filed"}, headers=ws.headers())
    )
    assert [d["id"] for d in only["items"]] == [filed["id"]]
    typed = await ok(
        await client.get(
            URL, params={"shipment_id": sid, "type": "shipping_bill"}, headers=ws.headers()
        )
    )
    assert len(typed["items"]) == 2
    first = await ok(
        await client.get(URL, params={"shipment_id": sid, "limit": 1}, headers=ws.headers())
    )
    assert first["next_cursor"]
    second = await ok(
        await client.get(
            URL,
            params={"shipment_id": sid, "limit": 1, "cursor": first["next_cursor"]},
            headers=ws.headers(),
        )
    )
    assert [d["id"] for d in [*first["items"], *second["items"]]] == [draft["id"], filed["id"]]
    assert (
        await client.get(URL, params={"status": "nope"}, headers=ws.headers())
    ).status_code == 422


async def test_patch_files_a_draft_merges_data_and_replaces_lines(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    draft = await declaration(client, ws, sid, number=None, declaration_date=None)
    url = f"{URL}/{draft['id']}"
    body = {"number": "7654321", "declaration_date": sb_date().isoformat()}
    assert (await client.patch(url, json=body, headers=ws.headers())).status_code == 428
    stale = await client.patch(url, json=body, headers={**ws.headers(), **match(7)})
    assert stale.status_code == 412
    r = await client.patch(url, json=body, headers={**ws.headers(), **match(1)})
    filed = await ok(r)
    assert filed["status"] == "filed"
    assert r.headers["ETag"] == 'W/"2"'
    merged = await ok(
        await client.patch(
            url,
            json={
                "data": {"igst_status": "bond", "lut_arn": None},
                "lines": [
                    {"description": "Line A", "value": "20000.50"},
                    {"description": "Line B", "value": "25000"},
                ],
            },
            headers={**ws.headers(), **match(2)},
        )
    )
    assert merged["data"] == {"sb_type": "drawback", "igst_status": "bond"}
    assert [ln["line_no"] for ln in merged["lines"]] == [1, 2]
    history = await ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "customs_declaration", "subject_id": draft["id"]},
            headers=ws.headers(),
        )
    )
    assert len(history["items"]) == 3
    invalid = await client.patch(
        url, json={"data": {"igst_status": "lut"}}, headers={**ws.headers(), **match(3)}
    )
    assert invalid.status_code == 422
    assert code(invalid) == "declaration_invalid"


async def test_events_leo_then_egm_and_their_rules(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    draft = await declaration(client, ws, sid, number=None, declaration_date=None)
    r = await event(client, ws, draft["id"], "leo")
    assert r.status_code == 409
    assert code(r) == "declaration_not_filed"

    d = await declaration(client, ws, sid)
    did = d["id"]
    unknown = await event(client, ws, did, "ooc")
    assert unknown.status_code == 422
    assert code(unknown) == "event_kind_unknown"
    assert "leo" in unknown.json()["details"]["allowed"]
    early = await event(client, ws, did, "egm", ref="EGM-1")
    assert early.status_code == 409
    assert code(early) == "not_cleared"
    before = await event(client, ws, did, "leo", on=sb_date() - timedelta(days=1))
    assert before.status_code == 422
    assert code(before) == "event_before_declaration"
    future = await event(client, ws, did, "leo", on=today() + timedelta(days=5))
    assert future.status_code == 422
    assert code(future) == "event_in_future"

    leo = await event(client, ws, did, "LEO", on=sb_date() + timedelta(days=1))
    cleared = await ok(leo, 201)
    assert cleared["status"] == "cleared"
    assert cleared["cleared_on"] == (sb_date() + timedelta(days=1)).isoformat()
    assert cleared["events"][0]["kind_name"].startswith("Let export order")
    twice = await event(client, ws, did, "leo", on=sb_date() + timedelta(days=1))
    assert twice.status_code == 409
    assert code(twice) == "already_cleared"
    no_ref = await event(client, ws, did, "egm", on=sb_date() + timedelta(days=2))
    assert no_ref.status_code == 422
    assert code(no_ref) == "event_ref_required"
    egm = await ok(
        await event(client, ws, did, "egm", on=sb_date() + timedelta(days=2), ref="EGM-5521"), 201
    )
    assert egm["status"] == "completed"
    assert egm["exit_ref"] == "EGM-5521"
    assert egm["facts"]["egm_filed"] is True
    assert egm["version"] == 3
    amended = await ok(await event(client, ws, did, "amendment", ref="AMD-1"), 201)
    assert amended["status"] == "completed"
    assert len(amended["events"]) == 3

    # Cleared: identity is fixed and it can't be cancelled; values can still be corrected.
    url = f"{URL}/{did}"
    fixed = await client.patch(
        url, json={"number": "1111111"}, headers={**ws.headers(), **match(4)}
    )
    assert fixed.status_code == 409
    assert code(fixed) == "declaration_cleared"
    notes = await client.patch(
        url, json={"notes": "post-LEO"}, headers={**ws.headers(), **match(4)}
    )
    assert (await ok(notes))["status"] == "completed"
    cancel = await client.post(
        f"{url}/transitions",
        json={"to": "cancelled", "reason": "x"},
        headers={**ws.headers(), **match(5)},
    )
    assert cancel.status_code == 409


async def test_cancel_with_reason_then_read_only(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = (await make_shipment(client, ws))["id"]
    d = await declaration(client, ws, sid)
    url = f"{URL}/{d['id']}/transitions"
    body = {"to": "cancelled", "reason": "Filed against the wrong invoice"}
    assert (await client.post(url, json=body, headers=ws.headers())).status_code == 428
    no_reason = await client.post(
        url, json={"to": "cancelled"}, headers={**ws.headers(), **match(1)}
    )
    assert no_reason.status_code == 422
    cancelled = await ok(await client.post(url, json=body, headers={**ws.headers(), **match(1)}))
    assert cancelled["status"] == "cancelled"
    assert cancelled["cancel_reason"] == body["reason"]
    again = await client.patch(
        f"{URL}/{d['id']}", json={"notes": "x"}, headers={**ws.headers(), **match(2)}
    )
    assert again.status_code == 409
    assert code(again) == "declaration_cancelled"
    assert (await event(client, ws, d["id"], "leo")).status_code == 409
    # The number is free again once the declaration is cancelled.
    reuse = await client.post(
        URL,
        json=sb_body(sid, number=d["number"], declaration_date=d["declaration_date"]),
        headers=ws.headers(),
    )
    assert reuse.status_code == 201


async def test_permissions_and_tenants(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    d = await declaration(client, ws, sid)
    viewer = await ws.add_member(Role.VIEWER)
    finance = await ws.add_member(Role.FINANCE)
    ops = await ws.add_member(Role.OPERATIONS)
    assert (await client.get(f"{URL}/{d['id']}", headers=viewer)).status_code == 200
    for headers in (viewer, finance):
        assert (await client.post(URL, json=sb_body(sid), headers=headers)).status_code == 403
        r = await client.post(
            f"{URL}/{d['id']}/events", json={"kind": "leo", "date": str(sb_date())}, headers=headers
        )
        assert r.status_code == 403
    assert (await client.post(URL, json=sb_body(sid), headers=ops)).status_code == 201
    other = other_ws.headers()
    assert (await client.get(f"{URL}/{d['id']}", headers=other)).status_code == 404
    assert (await ok(await client.get(URL, headers=other)))["items"] == []
    patch = await client.patch(f"{URL}/{d['id']}", json={}, headers={**other, **match(1)})
    assert patch.status_code == 404
    r = await client.post(URL, json=sb_body(sid), headers=other)
    assert r.status_code == 422
    assert code(r) == "shipment_not_found"


async def test_records_framework_works_on_declarations(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    d = await declaration(client, ws, sid)
    comment = await client.post(
        f"{API}/comments",
        json={"subject_type": "customs_declaration", "subject_id": d["id"], "body": "Check FOB"},
        headers=ws.headers(),
    )
    assert comment.status_code == 201, comment.text
    found = await ok(
        await client.get(f"{API}/lookup", params={"ref": d["number"]}, headers=ws.headers())
    )
    assert any(h["subject_id"] == d["id"] for h in found["matches"])


async def test_filing_and_clearance_move_the_regulatory_track(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    await waive_all(client, ws, sid)
    d = await declaration(client, ws, sid)
    assert (await shipment_states(client, ws, sid))["regulatory"] == "filed"
    await ok(await event(client, ws, d["id"], "leo"), 201)
    assert (await shipment_states(client, ws, sid))["regulatory"] == "cleared"
    track = await ok(await client.get(f"{API}/shipments/{sid}/track-changes", headers=ws.headers()))
    evidence = [c for c in track["items"] if c["track"] == "regulatory"]
    assert evidence
    assert "customs:cleared" in evidence[0]["evidence"]
