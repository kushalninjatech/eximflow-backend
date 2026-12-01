"""Manual required documents (DOC-12) and per-buyer document rules (PTY-03f, PTY-08), ADR 0093."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.execution.conftest import T0, URL, booked, call, iso, make_party

PARTIES = "/api/v1/parties"


def doc(checklist: dict[str, Any], code: str) -> dict[str, Any] | None:
    return next((d for d in checklist["documents"] if d["document_type_code"] == code), None)


async def checklist(client: httpx.AsyncClient, ws: Workspace, sid: str) -> dict[str, Any]:
    data: dict[str, Any] = await call(client, ws, "GET", f"{URL}/{sid}/requirements")
    return data


async def test_add_a_document_by_hand(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await booked(client, ws)
    sid = w["id"]
    owner = await ws.add_member(Role.OPS, name="Doc Owner")
    me = await call(client, ws, "GET", "/api/v1/me", headers=owner)
    due = iso(T0 - timedelta(hours=2))
    r = await client.post(
        f"{URL}/{sid}/requirements",
        json={
            "document_type_code": "coa",
            "needed_by_stage": "docs",
            "owner_user_id": me["user_id"],
            "due_at": due,
            "note": "Buyer's lab wants it",
        },
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    assert r.headers["etag"]
    coa = doc(r.json(), "COA")
    assert coa is not None
    assert coa["added_manually"] is True
    assert coa["name"] == "Certificate of analysis"
    assert coa["status"] == "missing"
    assert coa["overdue"] is True
    assert coa["note"] == "Buyer's lab wants it"
    # It survives recomputation from the rule packs.
    await call(client, ws, "POST", f"{URL}/{sid}/requirements/refresh")
    assert doc(await checklist(client, ws, sid), "COA") is not None
    # Twice is a conflict; a document the rules require too.
    r = await client.post(
        f"{URL}/{sid}/requirements",
        json={"document_type_code": "COA", "needed_by_stage": "docs"},
        headers=ws.headers(),
    )
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "requirement_exists"
    rule_doc = next(
        d for d in (await checklist(client, ws, sid))["documents"] if not d["added_manually"]
    )
    r = await client.post(
        f"{URL}/{sid}/requirements",
        json={"document_type_code": rule_doc["document_type_code"], "needed_by_stage": "docs"},
        headers=ws.headers(),
    )
    assert r.status_code == 409
    # Not needed after all: the waiver.
    await call(
        client,
        ws,
        "POST",
        f"{URL}/{sid}/requirements/COA/waive",
        {"reason": "Lab accepted the supplier's certificate"},
    )
    assert doc(await checklist(client, ws, sid), "COA")["status"] == "waived"  # type: ignore[index]


async def test_owner_and_due_date_on_any_document(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await booked(client, ws)
    sid = w["id"]
    rule_doc = (await checklist(client, ws, sid))["documents"][0]
    code = rule_doc["document_type_code"]
    due = iso(T0 + timedelta(days=3))
    r = await client.patch(
        f"{URL}/{sid}/requirements/{code.lower()}",
        json={"owner_user_id": str(ws.owner_id), "due_at": due, "note": "Chase the forwarder"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    row = doc(r.json(), code)
    assert row is not None
    assert row["owner_user_id"] == str(ws.owner_id)
    assert row["overdue"] is False
    # The rules decide the name, level, stage and provider of their documents.
    r = await client.patch(
        f"{URL}/{sid}/requirements/{code}", json={"level": "conditional"}, headers=ws.headers()
    )
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "requirement_rule_fields"
    # Owners are members.
    r = await client.patch(
        f"{URL}/{sid}/requirements/{code}",
        json={"owner_user_id": "01936f1e-0000-7000-8000-000000000000"},
        headers=ws.headers(),
    )
    assert r.status_code == 400
    r = await client.patch(
        f"{URL}/{sid}/requirements/NOPE", json={"note": "x"}, headers=ws.headers()
    )
    assert r.status_code == 404
    summary = await call(client, ws, "GET", f"{URL}/{sid}/summary")
    assert any(d["kind"] == "document_due" and d["ref"] == code for d in summary["next_deadlines"])
    # A manual document can change its rule fields.
    await call(
        client,
        ws,
        "POST",
        f"{URL}/{sid}/requirements",
        {"document_type_code": "INSP", "needed_by_stage": "booking"},
        code=201,
    )
    out = await call(
        client,
        ws,
        "PATCH",
        f"{URL}/{sid}/requirements/INSP",
        {
            "level": "conditional",
            "provider": "inspection_agency",
            "name": "Pre-shipment inspection",
        },
    )
    insp = doc(out, "INSP")
    assert insp is not None
    assert (insp["level"], insp["provider"], insp["name"]) == (
        "conditional",
        "inspection_agency",
        "Pre-shipment inspection",
    )


# ---------------------------------------------------------------- buyer rules


async def test_buyer_rules_reach_the_checklist(client: httpx.AsyncClient, ws: Workspace) -> None:
    customer = await make_party(client, ws, name="Synthetic Gulf Trading LLC", country="AE")
    w = await booked(client, ws, customer_id=customer, destination_country="AE", pod="AEJEA")
    sid = w["id"]
    assert doc(await checklist(client, ws, sid), "HALAL") is None
    r = await client.post(
        f"{PARTIES}/{customer}/document-requirements",
        json={
            "document_type_code": "HALAL",
            "needed_by_stage": "docs",
            "originals": 2,
            "copies": 1,
            "legalisation": "embassy",
            "wording": "Issued by an accredited body",
            "conditions": {"transport_modes": ["sea"]},
        },
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["shipments_refreshed"] == 1
    rule = created["rule"]
    assert rule["document_type_name"] == "Halal certificate"
    assert r.headers["etag"] == f'W/"{rule["version"]}"'
    halal = doc(await checklist(client, ws, sid), "HALAL")
    assert halal is not None
    assert halal["level"] == "mandatory"
    assert halal["provider"] == "us"
    assert halal["buyer_instructions"]["originals"] == 2
    assert halal["buyer_instructions"]["legalisation"] == "embassy"
    assert "legalised: Embassy" in halal["notes"][0]
    assert halal["reasons"][0]["pack_code"] == "buyer"
    # Only the customer's shipments.
    other = await booked(client, ws)
    assert doc(await checklist(client, ws, other["id"]), "HALAL") is None
    # A rule per document type.
    r = await client.post(
        f"{PARTIES}/{customer}/document-requirements",
        json={"document_type_code": "HALAL"},
        headers=ws.headers(),
    )
    assert r.status_code == 409
    # Conditions that no longer match take it off the checklist.
    url = f"{PARTIES}/{customer}/document-requirements/{rule['id']}"
    r = await client.patch(
        url,
        json={"conditions": {"transport_modes": ["air"]}},
        headers={**ws.headers(), "If-Match": f'W/"{rule["version"]}"'},
    )
    assert r.status_code == 200, r.text
    assert r.json()["rule"]["version"] == rule["version"] + 1
    assert doc(await checklist(client, ws, sid), "HALAL") is None
    # Back to sea, then archived: gone again.
    r = await client.patch(
        url, json={"conditions": {}}, headers={**ws.headers(), "If-Match": r.headers["etag"]}
    )
    assert doc(await checklist(client, ws, sid), "HALAL") is not None
    r = await client.delete(url, headers={**ws.headers(), "If-Match": r.headers["etag"]})
    assert r.status_code == 204, r.text
    assert doc(await checklist(client, ws, sid), "HALAL") is None
    listed = await call(client, ws, "GET", f"{PARTIES}/{customer}/document-requirements")
    assert listed == []
    archived = await call(
        client, ws, "GET", f"{PARTIES}/{customer}/document-requirements?include_archived=true"
    )
    assert archived[0]["archived_at"]
    r = await client.patch(
        url, json={"wording": "x"}, headers={**ws.headers(), "If-Match": 'W/"9"'}
    )
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "subject_archived"
    party = await call(client, ws, "GET", f"/api/v1/audit?subject_type=party&subject_id={customer}")
    assert any("Document rule HALAL" in e["summary"] for e in party["items"])


async def test_buyer_rule_guards(client: httpx.AsyncClient, ws: Workspace) -> None:
    customer = await make_party(client, ws)
    url = f"{PARTIES}/{customer}/document-requirements"
    created = await call(client, ws, "POST", url, {"document_type_code": "COO"}, code=201)
    one = f"{url}/{created['rule']['id']}"
    assert (await client.patch(one, json={"notes": "x"}, headers=ws.headers())).status_code == 428
    r = await client.patch(one, json={"notes": "x"}, headers={**ws.headers(), "If-Match": 'W/"7"'})
    assert r.status_code == 412
    viewer = await ws.add_member(Role.VIEWER)
    assert (
        await client.post(url, json={"document_type_code": "PHYTO"}, headers=viewer)
    ).status_code == 403
    assert (await client.get(url, headers=viewer)).status_code == 200
    r = await client.get(f"{url}?include_archived=true", headers=viewer)
    assert r.status_code == 403
    missing = f"{PARTIES}/01936f1e-0000-7000-8000-000000000000/document-requirements"
    assert (await client.get(missing, headers=ws.headers())).status_code == 404
    r = await client.post(
        url,
        json={"document_type_code": "PHYTO"},
        headers={**ws.headers(), "Idempotency-Key": "rule-phyto-1"},
    )
    again = await client.post(
        url,
        json={"document_type_code": "PHYTO"},
        headers={**ws.headers(), "Idempotency-Key": "rule-phyto-1"},
    )
    assert r.status_code == again.status_code == 201
    assert r.json()["rule"]["id"] == again.json()["rule"]["id"]
    # Archived customers keep their rules readable but take no new ones.
    party = await call(client, ws, "GET", f"{PARTIES}/{customer}")
    await client.delete(
        f"{PARTIES}/{customer}", headers={**ws.headers(), "If-Match": f'W/"{party["version"]}"'}
    )
    r = await client.post(url, json={"document_type_code": "INS"}, headers=ws.headers())
    assert r.status_code == 409
    assert len(await call(client, ws, "GET", url)) == 2


async def test_other_workspace_cannot_touch_the_rules(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    customer = await make_party(client, ws)
    url = f"{PARTIES}/{customer}/document-requirements"
    await call(client, ws, "POST", url, {"document_type_code": "COO"}, code=201)
    assert (await client.get(url, headers=other_ws.headers())).status_code == 404
    r = await client.post(url, json={"document_type_code": "INS"}, headers=other_ws.headers())
    assert r.status_code == 404
