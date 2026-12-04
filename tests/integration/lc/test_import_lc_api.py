"""Import LCs as applicant through the API (ADR 0397, #349): drafted from an import purchase order,
submitted through a never-automatic approval, issued, then the shared amendments, scrutiny and
utilisation; the role filter, permissions and tenant isolation. Synthetic data only."""

from __future__ import annotations

import uuid
from typing import Any

import httpx

from app.core.constants import Role
from tests.integration.buying.support import (
    PO,
    Masters,
    import_po,
    masters,
    ok,
    po_line,
    post,
    problem,
)
from tests.integration.conftest import Workspace
from tests.integration.rules.helpers import create_lc
from tests.rules.samples import MT707_EXTEND

URL = "/api/v1/letters-of-credit"
APPROVALS = "/api/v1/approvals"
EXPIRY = "2027-03-31"


def from_po(po_id: str) -> str:
    return f"{URL}/from-purchase-order/{po_id}"


def match(headers: dict[str, str], version: int) -> dict[str, str]:
    return {**headers, "If-Match": f'W/"{version}"'}


async def application(
    client: httpx.AsyncClient,
    ws: Workspace,
    m: Masters | None = None,
    headers: dict[str, str] | None = None,
    **body: Any,
) -> dict[str, Any]:
    m = m or await masters(client, ws)
    po = await import_po(client, ws, m)
    r = await client.post(
        from_po(po["id"]), json={"expiry_date": EXPIRY, **body}, headers=headers or ws.headers()
    )
    return dict(ok(r, 201))


async def submit(
    client: httpx.AsyncClient, ws: Workspace, lc: dict[str, Any], headers: dict[str, str]
) -> dict[str, Any]:
    r = await client.post(
        f"{URL}/{lc['id']}/transitions",
        json={"to": "applied"},
        headers=match(headers, lc["version"]),
    )
    return dict(ok(r, 202))


async def approve(client: httpx.AsyncClient, ws: Workspace, approval_id: str) -> httpx.Response:
    return await client.post(f"{APPROVALS}/{approval_id}/approve", json={}, headers=ws.headers())


async def issued_lc(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    """An import LC the bank has issued: drafted, approved, numbered, issued."""
    lc = await application(client, ws)
    submitted = await submit(client, ws, lc, ws.headers())
    ok(await approve(client, ws, submitted["approval_id"]))
    number = f"SYN-ILC-{uuid.uuid4().hex[:8].upper()}"
    patched = ok(
        await client.patch(
            f"{URL}/{lc['id']}",
            json={"lc_number": number, "issue_date": "2026-12-04"},
            headers=match(ws.headers(), 2),
        )
    )
    return dict(
        ok(
            await client.post(
                f"{URL}/{lc['id']}/transitions",
                json={"to": "issued"},
                headers=match(ws.headers(), patched["version"]),
            )
        )
    )


# ---------------------------------------------------------------- AC1


async def test_ac1_from_po_prefill(client: httpx.AsyncClient, ws: Workspace) -> None:
    m = await masters(client, ws)
    finance = await ws.add_member(Role.FINANCE)
    po = await import_po(client, ws, m, [po_line(m.sorbitol, "1000", "2.5000")])
    h = {**finance, "Idempotency-Key": f"ilc-{uuid.uuid4().hex[:8]}"}
    body = {"expiry_date": EXPIRY, "expiry_place": "Mumbai"}
    r = await client.post(from_po(po["id"]), json=body, headers=h)
    lc = ok(r, 201)
    assert r.headers["etag"] == 'W/"1"'
    assert (lc["role"], lc["status"], lc["lc_number"]) == ("applicant", "application_draft", None)
    assert (lc["amount"], lc["currency"]) == (po["total_amount"], "USD")
    assert (lc["expiry_date"], lc["expiry_place"]) == (EXPIRY, "Mumbai")
    assert (lc["purchase_order_id"], lc["purchase_order_ref"]) == (po["id"], po["ref"])
    supplier = ok(await client.get(f"/api/v1/parties/{m.supplier}", headers=ws.headers()))
    assert lc["beneficiary_party_id"] == m.supplier
    assert lc["beneficiary_party_name"] == supplier["legal_name"]
    assert lc["beneficiary"].splitlines()[0] == supplier["legal_name"]
    assert lc["applicant"]  # our legal entity (field 50)
    assert lc["goods_description"].splitlines() == [
        "Sorbitol 70% solution, 1000 KGM",
        "FOB Ningbo (Incoterms 2020)",
        f"As per purchase order {po['ref']}",
    ]
    assert (lc["port_of_loading"], lc["port_of_discharge"]) == ("CNNGB", "INNSA")
    assert lc["latest_shipment_date"] is None
    assert set(lc["transitions"]) == {"applied", "cancelled"}
    # Idempotent: the same key returns the same application.
    again = ok(await client.post(from_po(po["id"]), json=body, headers=h), 201)
    assert again["id"] == lc["id"]
    # The latest shipment date comes from the body, else the PO's cargo-ready date.
    dated = await import_po(client, ws, m, cargo_ready_date="2027-01-20")
    lc2 = ok(
        await client.post(from_po(dated["id"]), json={"expiry_date": EXPIRY}, headers=finance), 201
    )
    assert lc2["latest_shipment_date"] == "2027-01-20"
    lc3 = ok(
        await client.post(
            from_po(dated["id"]),
            json={"expiry_date": EXPIRY, "latest_shipment_date": "2027-02-10"},
            headers=finance,
        ),
        201,
    )
    assert lc3["latest_shipment_date"] == "2027-02-10"
    got = ok(await client.get(f"{URL}/{lc['id']}", headers=finance))
    assert got["purchase_order_ref"] == po["ref"]
    # Audit + event on the LC.
    activity = ok(
        await client.get(
            "/api/v1/audit",
            params={"subject_type": "letter_of_credit", "subject_id": lc["id"]},
            headers=ws.headers(),
        )
    )
    assert any("application" in str(a).lower() for a in activity["items"])


# ---------------------------------------------------------------- AC2


async def test_ac2_validation(client: httpx.AsyncClient, ws: Workspace) -> None:
    m = await masters(client, ws)
    export = await post(
        client,
        PO,
        {"supplier_id": m.local_supplier, "currency": "USD", "lines": [po_line(m.sorbitol)]},
        ws.headers(),
    )
    assert export["trade_direction"] == "export"
    r = await client.post(from_po(export["id"]), json={"expiry_date": EXPIRY}, headers=ws.headers())
    problem(r, 422, "purchase_order_not_import")
    imp = await import_po(client, ws, m)
    # The beneficiary of an import LC must be a supplier.
    body = {
        "role": "applicant",
        "purchase_order_id": imp["id"],
        "beneficiary_party_id": m.customer,
        "expiry_date": EXPIRY,
        "currency": "USD",
        "amount": "2500",
    }
    problem(
        await client.post(URL, json=body, headers=ws.headers()), 422, "beneficiary_not_supplier"
    )
    body["purchase_order_id"] = export["id"]
    body["beneficiary_party_id"] = m.supplier
    problem(
        await client.post(URL, json=body, headers=ws.headers()), 422, "purchase_order_not_import"
    )
    # By hand as applicant: no LC number needed, the PO's supplier is the default beneficiary.
    body["purchase_order_id"] = imp["id"]
    del body["beneficiary_party_id"]
    lc = ok(await client.post(URL, json=body, headers=ws.headers()), 201)
    assert (lc["role"], lc["status"], lc["lc_number"]) == ("applicant", "application_draft", None)
    assert lc["beneficiary_party_id"] == m.supplier
    # Shape errors stay 422: role fields on an export LC, a sales order on an import LC.
    bad = {"expiry_date": EXPIRY, "currency": "USD", "amount": "1", "lc_number": "X-1"}
    assert (
        await client.post(URL, json={**bad, "purchase_order_id": imp["id"]}, headers=ws.headers())
    ).status_code == 422
    assert (
        await client.post(
            URL,
            json={**bad, "role": "applicant", "sales_order_id": str(uuid.uuid4())},
            headers=ws.headers(),
        )
    ).status_code == 422
    assert (
        await client.post(
            URL, json={**bad, "role": "applicant", "status": "received"}, headers=ws.headers()
        )
    ).status_code == 422
    # Past expiry, unknown PO.
    r = await client.post(
        from_po(imp["id"]), json={"expiry_date": "2020-01-01"}, headers=ws.headers()
    )
    problem(r, 422, "lc_dates")
    r = await client.post(
        from_po(str(uuid.uuid4())), json={"expiry_date": EXPIRY}, headers=ws.headers()
    )
    assert r.status_code == 404
    # Links stay with the PO for an import LC.
    r = await client.post(
        f"{URL}/{lc['id']}/links",
        json={"subject_type": "shipment", "subject_id": str(uuid.uuid4())},
        headers=ws.headers(),
    )
    problem(r, 422, "link_not_for_applicant")


# ---------------------------------------------------------------- AC3


async def test_ac3_application_approval_and_issue(client: httpx.AsyncClient, ws: Workspace) -> None:
    finance = await ws.add_member(Role.FINANCE)
    lc = await application(client, ws, headers=finance)
    url = f"{URL}/{lc['id']}"
    # An invalid pair is the existing 409.
    r = await client.post(f"{url}/transitions", json={"to": "accepted"}, headers=match(finance, 1))
    problem(r, 409, "illegal_transition")
    r = await client.post(f"{url}/transitions", json={"to": "issued"}, headers=match(finance, 1))
    problem(r, 409, "illegal_transition")
    # Submitting proposes the approval; the LC doesn't move.
    submitted = await submit(client, ws, lc, finance)
    assert submitted["status"] == "application_draft"
    again = await submit(client, ws, lc, finance)
    assert again["approval_id"] == submitted["approval_id"]
    still = ok(await client.get(url, headers=finance))
    assert (still["status"], still["version"]) == ("application_draft", 1)
    approval = ok(await client.get(f"{APPROVALS}/{submitted['approval_id']}", headers=ws.headers()))
    assert approval["action_type"] == "submit_lc_application"
    assert (approval["status"], approval["route"]) == ("pending", "require_approval")
    assert approval["route_reason"] == "never_automatic"
    assert approval["money"] == {"amount": lc["amount"], "currency": "USD"}
    assert (approval["subject_type"], approval["subject_id"]) == ("letter_of_credit", lc["id"])
    # Finance has no approval limit: only the owner may approve a money action here.
    r = await client.post(
        f"{APPROVALS}/{submitted['approval_id']}/approve", json={}, headers=finance
    )
    assert r.status_code == 403, r.text
    other_finance = await ws.add_member(Role.FINANCE)
    r = await client.post(
        f"{APPROVALS}/{submitted['approval_id']}/approve", json={}, headers=other_finance
    )
    assert r.status_code == 403, r.text
    refused = ok(await client.get(url, headers=finance))
    assert (refused["status"], refused["version"]) == ("application_draft", 1)
    assert (await approve(client, ws, submitted["approval_id"])).status_code == 200
    applied = ok(await client.get(url, headers=finance))
    assert (applied["status"], applied["version"]) == ("applied", 2)
    assert "issued" not in applied["transitions"]
    # Issued needs the bank's number and issue date first.
    r = await client.post(f"{url}/transitions", json={"to": "issued"}, headers=match(finance, 2))
    problem(r, 409, "issue_details_required")
    patched = ok(
        await client.patch(
            url,
            json={"lc_number": "SYN-ILC-0349", "issue_date": "2026-12-04"},
            headers=match(finance, 2),
        )
    )
    assert "issued" in patched["transitions"]
    r = await client.post(
        f"{url}/transitions", json={"to": "issued"}, headers=match(finance, patched["version"])
    )
    issued = ok(r)
    assert (issued["status"], issued["lc_number"]) == ("issued", "SYN-ILC-0349")
    assert set(issued["transitions"]) == {"amendment_requested", "utilized", "closed", "cancelled"}
    # A beneficiary status is refused on an issued import LC too.
    r = await client.post(
        f"{url}/transitions", json={"to": "received"}, headers=match(finance, issued["version"])
    )
    problem(r, 409, "illegal_transition")


async def test_ac3_changed_application_is_not_applied_and_rejection_keeps_the_draft(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lc = await application(client, ws)
    url = f"{URL}/{lc['id']}"
    submitted = await submit(client, ws, lc, ws.headers())
    # Edited after it was submitted: approving the old version is refused, nothing moves.
    ok(await client.patch(url, json={"amount": "9999"}, headers=match(ws.headers(), 1)))
    r = await approve(client, ws, submitted["approval_id"])
    problem(r, 409, "application_changed")
    pending = ok(await client.get(f"{APPROVALS}/{submitted['approval_id']}", headers=ws.headers()))
    assert pending["status"] == "pending"
    r = await client.post(
        f"{APPROVALS}/{submitted['approval_id']}/reject",
        json={"reason": "Terms changed"},
        headers=ws.headers(),
    )
    assert ok(r)["status"] == "rejected"
    after = ok(await client.get(url, headers=ws.headers()))
    assert (after["status"], after["version"]) == ("application_draft", 2)
    # Resubmitting the new version is a new approval; a stale ETag is 412.
    fresh = await submit(client, ws, after, ws.headers())
    assert fresh["approval_id"] != submitted["approval_id"]
    # Rejected without an edit: the same version can be submitted again (a new approval).
    r = await client.post(
        f"{APPROVALS}/{fresh['approval_id']}/reject", json={"reason": "Later"}, headers=ws.headers()
    )
    assert ok(r)["status"] == "rejected"
    third = await submit(client, ws, after, ws.headers())
    assert third["approval_id"] not in {fresh["approval_id"], submitted["approval_id"]}
    assert (await submit(client, ws, after, ws.headers()))["approval_id"] == third["approval_id"]
    r = await client.post(
        f"{url}/transitions", json={"to": "applied"}, headers=match(ws.headers(), 1)
    )
    assert r.status_code == 412
    # A beneficiary LC can't be "applied".
    export = await create_lc(client, ws)
    r = await client.post(
        f"{URL}/{export['id']}/transitions",
        json={"to": "applied"},
        headers=match(ws.headers(), export["version"]),
    )
    problem(r, 409, "illegal_transition")
    # Cancelling an application needs a reason, like any cancellation.
    r = await client.post(
        f"{url}/transitions",
        json={"to": "cancelled", "reason": "Supplier changed"},
        headers=match(ws.headers(), 2),
    )
    assert ok(r)["status"] == "cancelled"


# ---------------------------------------------------------------- AC4


async def test_ac4_shared_machinery(client: httpx.AsyncClient, ws: Workspace) -> None:
    lc = await issued_lc(client, ws)
    url = f"{URL}/{lc['id']}"
    # Finance runs import LCs (finance:write, no trade:write): amendments and scrutiny too.
    h = await ws.add_member(Role.FINANCE)
    # Amendments: stored pending, applied when accepted.
    r = await client.post(f"{url}/amendments", json={"mt707": MT707_EXTEND}, headers=h)
    amendment = ok(r, 201)
    assert amendment["changes"]["expiry_date"] == {"from": EXPIRY, "to": "2027-02-15"}
    r = await client.post(f"{url}/amendments/{amendment['id']}/accept", json={}, headers=h)
    assert ok(r)["status"] == "accepted"
    after = ok(await client.get(url, headers=h))
    assert (after["expiry_date"], after["amendment_count"]) == ("2027-02-15", 1)
    # Scrutiny: clauses with decisions, its own ETag.
    scrutiny = ok(await client.get(f"{url}/scrutiny", headers=h))
    keys = {i["clause_key"] for i in scrutiny["items"]}
    assert {"32B", "31D", "45A"} <= keys
    r = await client.put(
        f"{url}/scrutiny",
        json={"items": [{"clause_key": "32B", "decision": "ok"}]},
        headers=match(h, scrutiny["version"]),
    )
    assert ok(r)["summary"]["ok"] == 1
    # Utilisation: nothing drawn yet, the whole amount (and tolerance) is the balance.
    u = ok(await client.get(f"{url}/utilisation", headers=h))
    assert (u["lc_number"], u["status"]) == (lc["lc_number"], "issued")
    assert u["drawn_amount"] == "0.0000"
    assert u["balance"] == u["maximum_amount"]


# ---------------------------------------------------------------- AC5


async def test_ac5_role_filter(client: httpx.AsyncClient, ws: Workspace) -> None:
    export = await create_lc(client, ws)
    imp = await application(client, ws)
    h = ws.headers()

    async def ids(headers: dict[str, str], **params: str) -> set[str]:
        page = ok(await client.get(URL, params={"limit": "200", **params}, headers=headers))
        return {x["id"] for x in page["items"]}

    assert {export["id"], imp["id"]} <= await ids(h)
    applicants = await ids(h, role="applicant")
    assert imp["id"] in applicants
    assert export["id"] not in applicants
    beneficiaries = await ids(h, role="beneficiary")
    assert export["id"] in beneficiaries
    assert imp["id"] not in beneficiaries
    listed = ok(await client.get(URL, params={"role": "applicant"}, headers=h))["items"]
    assert all(x["role"] == "applicant" for x in listed)
    assert (await client.get(URL, params={"role": "both"}, headers=h)).status_code == 422
    # Members without finance:read don't see import LCs.
    ops = await ws.add_member(Role.OPERATIONS)
    seen = await ids(ops)
    assert export["id"] in seen
    assert imp["id"] not in seen
    assert (await client.get(URL, params={"role": "applicant"}, headers=ops)).status_code == 403
    assert (await client.get(f"{URL}/{imp['id']}", headers=ops)).status_code == 403
    assert (await client.get(f"{URL}/{imp['id']}/utilisation", headers=ops)).status_code == 403
    finance = await ws.add_member(Role.FINANCE)
    assert {export["id"], imp["id"]} <= await ids(finance)


# ---------------------------------------------------------------- AC6


async def test_ac6_permissions(client: httpx.AsyncClient, ws: Workspace) -> None:
    m = await masters(client, ws)
    po = await import_po(client, ws, m)
    lc = await application(client, ws, m)
    export = await create_lc(client, ws)
    body = {"expiry_date": EXPIRY}
    applicant_body = {
        "role": "applicant",
        "purchase_order_id": po["id"],
        "expiry_date": EXPIRY,
        "currency": "USD",
        "amount": "10",
    }
    for role in (Role.OPERATIONS, Role.SALES, Role.VIEWER, Role.ADMIN):
        h = await ws.add_member(role)
        # No finance:write: creating or transitioning an import LC is 403.
        assert (await client.post(from_po(po["id"]), json=body, headers=h)).status_code == 403
        assert (await client.post(URL, json=applicant_body, headers=h)).status_code == 403
        for to in ("applied", "cancelled"):
            r = await client.post(
                f"{URL}/{lc['id']}/transitions",
                json={"to": to, "reason": "x"},
                headers=match(h, 1),
            )
            assert r.status_code == 403, (role, to, r.text)
        r = await client.patch(
            f"{URL}/{lc['id']}", json={"expiry_place": "Pune"}, headers=match(h, 1)
        )
        assert r.status_code == 403
    # Finance runs import LCs, but export LCs still need trade:write.
    finance = await ws.add_member(Role.FINANCE)
    r = await client.post(
        f"{URL}/{export['id']}/transitions",
        json={"to": "under_review"},
        headers=match(finance, export["version"]),
    )
    assert r.status_code == 403
    export_body = {"lc_number": "SYN-ELC-0349", "expiry_date": EXPIRY, "currency": "USD"}
    assert (await client.post(URL, json=export_body, headers=finance)).status_code == 403
    assert (await client.post(URL, json={}, headers=finance)).status_code == 403
    r = await client.put(
        f"{URL}/{export['id']}/scrutiny",
        json={"items": [{"clause_key": "32B", "decision": "ok"}]},
        headers=match(finance, 0),
    )
    assert r.status_code == 403
    # ...and an import LC by hand (role: applicant) is theirs to create.
    by_hand = ok(await client.post(URL, json=applicant_body, headers=finance), 201)
    assert (by_hand["role"], by_hand["status"]) == ("applicant", "application_draft")
    assert by_hand["purchase_order_id"] == po["id"]
    r = await client.post(
        f"{URL}/{lc['id']}/transitions",
        json={"to": "cancelled", "reason": "Not needed"},
        headers=match(finance, 1),
    )
    assert ok(r)["status"] == "cancelled"
    # Operations (trade:write, no finance:write) can't amend or scrutinise an import LC.
    ops = await ws.add_member(Role.OPERATIONS)
    issued = await issued_lc(client, ws)
    r = await client.post(
        f"{URL}/{issued['id']}/amendments", json={"mt707": MT707_EXTEND}, headers=ops
    )
    assert r.status_code == 403
    r = await client.put(
        f"{URL}/{issued['id']}/scrutiny",
        json={"items": [{"clause_key": "32B", "decision": "ok"}]},
        headers=match(ops, 0),
    )
    assert r.status_code == 403
    # Operations still runs export LCs.
    r = await client.post(
        f"{URL}/{export['id']}/transitions",
        json={"to": "under_review"},
        headers=match(ops, export["version"]),
    )
    assert ok(r)["status"] == "under_review"


# ---------------------------------------------------------------- AC7


async def test_ac7_isolation_and_migration(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    """Tenant isolation through the API; the migration itself is
    `test_migration_0498.py::test_ac7_isolation_and_migration`."""
    m = await masters(client, ws)
    po = await import_po(client, ws, m)
    lc = await application(client, ws, m)
    other = other_ws.headers()
    for path in ("", "/scrutiny", "/utilisation", "/amendments"):
        assert (await client.get(f"{URL}/{lc['id']}{path}", headers=other)).status_code == 404
    r = await client.post(
        f"{URL}/{lc['id']}/transitions", json={"to": "applied"}, headers=match(other, 1)
    )
    assert r.status_code == 404
    r = await client.patch(f"{URL}/{lc['id']}", json={"expiry_place": "X"}, headers=match(other, 1))
    assert r.status_code == 404
    r = await client.post(from_po(po["id"]), json={"expiry_date": EXPIRY}, headers=other)
    assert r.status_code == 404
    listed = ok(await client.get(URL, params={"role": "applicant"}, headers=other))
    assert lc["id"] not in {x["id"] for x in listed["items"]}
    # The other workspace's PO can't be named on a hand-entered import LC either.
    body = {
        "role": "applicant",
        "purchase_order_id": po["id"],
        "expiry_date": EXPIRY,
        "currency": "USD",
        "amount": "10",
    }
    problem(await client.post(URL, json=body, headers=other), 422, "purchase_order_not_found")
