"""Document checks through the API: runs, discrepancy lifecycle across re-runs, LC terms."""

from __future__ import annotations

import uuid
from typing import Any

import httpx

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.links_support import new_shipment
from tests.integration.rules.helpers import create_lc, if_match, matrix, run_body

RUN = "/api/v1/checks/run"
DISC = "/api/v1/discrepancies"


async def run(client: httpx.AsyncClient, ws: Workspace, body: dict[str, Any]) -> dict[str, Any]:
    r = await client.post(RUN, json=body, headers=ws.headers())
    assert r.status_code == 200, r.text
    return r.json()


def keyed(result: dict[str, Any]) -> dict[tuple[str, str | None], dict[str, Any]]:
    return {(d["rule_key"], d["subject_source"]): d for d in result["discrepancies"]}


async def test_run_finds_the_wrong_hs_code_with_both_sources_and_a_fix(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    shipment = await new_shipment(client, ws)
    result = await run(client, ws, run_body(shipment))
    assert result["rules_source"] == "starter"
    assert result["blocking_count"] == 2
    found = keyed(result)
    hs = found[("hs.consistent", "BL_DRAFT")]
    assert hs["severity"] == "blocking"
    assert hs["status"] == "open"
    assert hs["suggested_fix"] == "BL draft: HS code 5205.24 should be 52052310 as per master data."
    assert [(s["source"], s["role"]) for s in hs["sources"]] == [
        ("MASTER", "reference"),
        ("BL_DRAFT", "subject"),
    ]
    notify = found[("notify.present", "BL_DRAFT")]
    assert notify["explanation"] == "BL draft has no notify party."
    # The consignee only differs in punctuation: not a discrepancy.
    assert ("consignee.consistent", "BL_DRAFT") not in found
    listed = (
        await client.get(DISC, params={"shipment_id": str(shipment)}, headers=ws.headers())
    ).json()
    assert {d["id"] for d in listed["items"]} == {d["id"] for d in result["discrepancies"]}
    got = (await client.get(f"/api/v1/check-runs/{result['id']}", headers=ws.headers())).json()
    assert {d["id"] for d in got["discrepancies"]} == {d["id"] for d in result["discrepancies"]}


async def test_rerun_keeps_decisions_fixes_what_is_gone_and_reopens_regressions(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    shipment = await new_shipment(client, ws)
    first = keyed(await run(client, ws, run_body(shipment)))
    hs, notify = first[("hs.consistent", "BL_DRAFT")], first[("notify.present", "BL_DRAFT")]
    r = await client.post(
        f"{DISC}/{notify['id']}/dismiss",
        json={"note": "Buyer said no notify"},
        headers=ws.headers(),
    )
    assert (r.status_code, r.json()["status"]) == (200, "dismissed")
    assert r.json()["resolved_by"] is not None

    # Same documents again: no duplicates, the dismissal stands.
    second = await run(client, ws, run_body(shipment))
    again = keyed(second)
    assert again[("hs.consistent", "BL_DRAFT")]["id"] == hs["id"]
    assert again[("notify.present", "BL_DRAFT")]["status"] == "dismissed"
    assert second["fixed_discrepancy_ids"] == []

    # A run without the BL draft can't fix the BL draft's problems.
    partial = matrix()
    for key in partial:
        partial[key].pop("BL_DRAFT", None)
    third = await run(
        client, ws, run_body(shipment, fields=partial, documents=["MASTER", "CI", "PL"])
    )
    assert third["fixed_discrepancy_ids"] == []

    # The corrected BL draft fixes the HS discrepancy.
    fixed_fields = matrix(
        **{"goods.hs_code": {"MASTER": "52052310", "CI": "5205.23", "BL_DRAFT": "5205.23"}}
    )
    fourth = await run(client, ws, run_body(shipment, fields=fixed_fields))
    assert fourth["fixed_discrepancy_ids"] == [hs["id"]]
    assert (await client.get(f"{DISC}/{hs['id']}", headers=ws.headers())).json()[
        "status"
    ] == "fixed"
    open_only = await client.get(
        DISC, params={"shipment_id": str(shipment), "status": "open"}, headers=ws.headers()
    )
    assert open_only.json()["items"] == []

    # The old mistake comes back: the same discrepancy reopens.
    fifth = keyed(await run(client, ws, run_body(shipment)))
    assert fifth[("hs.consistent", "BL_DRAFT")]["id"] == hs["id"]
    assert fifth[("hs.consistent", "BL_DRAFT")]["status"] == "open"


async def test_accept_and_dismiss_rules(client: httpx.AsyncClient, ws: Workspace) -> None:
    found = keyed(await run(client, ws, run_body(await new_shipment(client, ws))))
    hs = found[("hs.consistent", "BL_DRAFT")]
    r = await client.post(f"{DISC}/{hs['id']}/accept", headers=ws.headers())
    assert (r.status_code, r.json()["status"]) == (200, "accepted")
    assert (
        await client.post(f"{DISC}/{hs['id']}/dismiss", headers=ws.headers())
    ).status_code == 409
    missing = f"{DISC}/00000000-0000-7000-8000-000000000000"
    assert (await client.post(f"{missing}/accept", headers=ws.headers())).status_code == 404
    assert (await client.get(missing, headers=ws.headers())).status_code == 404
    viewer = await ws.add_member(Role.VIEWER)
    notify = found[("notify.present", "BL_DRAFT")]
    assert (await client.post(f"{notify['id']}/accept", headers=viewer)).status_code == 404
    assert (await client.post(f"{DISC}/{notify['id']}/accept", headers=viewer)).status_code == 403
    assert (await client.post(RUN, json=run_body(uuid.uuid4()), headers=viewer)).status_code == 403
    assert (await client.get(DISC, headers=viewer)).status_code == 200
    blocking = await client.get(DISC, params={"severity": "blocking"}, headers=ws.headers())
    assert {d["severity"] for d in blocking.json()["items"]} == {"blocking"}


async def test_lc_terms_are_checked_when_an_lc_is_given(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lc = await create_lc(client, ws)
    fields = matrix(
        **{
            "invoice.amount": {"CI": "140,000.00"},
            "transport.shipped_on_board_date": {"BL_DRAFT": "2026-12-20"},
            "goods.hs_code": {"MASTER": "52052310", "CI": "5205.23"},
        }
    )
    without = keyed(await run(client, ws, run_body(await new_shipment(client, ws), fields=fields)))
    assert not any(k[0].startswith("lc.") for k in without)
    result = await run(
        client, ws, run_body(await new_shipment(client, ws), fields=fields, lc_id=lc["id"])
    )
    found = keyed(result)
    amount = found[("lc.amount_within_tolerance", "CI")]
    assert amount["reference"] == "UCP 600 Art. 18(b), 30"
    assert "maximum USD 137500.55" in amount["explanation"]
    late = found[("lc.latest_shipment", "BL_DRAFT")]
    assert "after the LC latest shipment date 2026-12-15 (44C)" in late["explanation"]
    assert result["lc_id"] == lc["id"]
    r = await client.post(
        RUN, json=run_body(uuid.uuid4(), lc_id=str(uuid.uuid4())), headers=ws.headers()
    )
    assert r.status_code == 404


async def test_tenant_check_rules_replace_the_starters(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    h = ws.headers()
    installed = (await client.post("/api/v1/check-rules/install-starter", headers=h)).json()
    assert len(installed) >= 30
    assert all(r["origin"] == "starter" for r in installed)
    assert (await client.post("/api/v1/check-rules/install-starter", headers=h)).json() == []
    hs = next(r for r in installed if r["rule_key"] == "hs.consistent")
    r = await client.patch(
        f"/api/v1/check-rules/{hs['id']}",
        json={"is_active": False},
        headers=if_match(ws, hs["version"]),
    )
    assert (r.status_code, r.json()["is_active"], r.headers["etag"]) == (200, False, 'W/"2"')
    assert (
        await client.patch(f"/api/v1/check-rules/{hs['id']}", json={}, headers=if_match(ws, 1))
    ).status_code == 412
    assert (
        await client.patch(f"/api/v1/check-rules/{hs['id']}", json={}, headers=h)
    ).status_code == 428
    assert (
        await client.patch(f"/api/v1/check-rules/{uuid.uuid4()}", json={}, headers=if_match(ws, 1))
    ).status_code == 404
    result = await run(client, ws, run_body(await new_shipment(client, ws)))
    assert result["rules_source"] == "tenant"
    found = keyed(result)
    assert ("hs.consistent", "BL_DRAFT") not in found
    notify = found[("notify.present", "BL_DRAFT")]
    assert notify["check_rule_id"] == next(
        r["id"] for r in installed if r["rule_key"] == "notify.present"
    )
    rules = (await client.get("/api/v1/check-rules", headers=h)).json()
    assert len(rules) == len(installed)


async def test_run_validation(client: httpx.AsyncClient, ws: Workspace) -> None:
    bad = [
        run_body(uuid.uuid4(), fields={"Bad Key": {"CI": "1"}}),
        run_body(uuid.uuid4(), fields={"goods.hs_code": {"ci": "1"}}),
        run_body(uuid.uuid4(), documents=["bl draft"]),
        run_body(uuid.uuid4(), trigger="whenever"),
        {"fields": {}},
    ]
    for body in bad:
        assert (await client.post(RUN, json=body, headers=ws.headers())).status_code == 422, body
    assert (
        await client.get(f"/api/v1/check-runs/{uuid.uuid4()}", headers=ws.headers())
    ).status_code == 404


async def test_values_carry_document_ids_and_evidence(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    doc = str(uuid.uuid4())
    fields = matrix(
        **{
            "goods.hs_code": {
                "MASTER": {"value": "52052310", "evidence_ref": "products.hs_code"},
                "BL_DRAFT": {
                    "value": "5205.24",
                    "document_id": doc,
                    "evidence_ref": "page 1, box 12",
                },
            }
        }
    )
    found = keyed(await run(client, ws, run_body(await new_shipment(client, ws), fields=fields)))
    subject = found[("hs.consistent", "BL_DRAFT")]["sources"][1]
    assert (subject["document_id"], subject["evidence_ref"]) == (doc, "page 1, box 12")
