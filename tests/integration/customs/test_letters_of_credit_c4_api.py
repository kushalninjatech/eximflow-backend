"""Letters of credit by hand, edits, lifecycle, scrutiny, links and utilisation (ADR 0099), over
HTTP."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.customs.conftest import (
    LC_URL,
    bank,
    code,
    create_lc,
    create_submission,
    lc_body,
    make_shipment,
    match,
    move,
    ok,
    today,
)
from tests.integration.links_support import new_sales_order

pytestmark = pytest.mark.asyncio

MT700 = """:20:SYNMT{n}
:31C:261101
:40E:UCP LATEST VERSION
:31D:270301INDIA
:50:SYNTHETIC BUYER GMBH
:59:SYNTHETIC EXPORTS PVT LTD
:32B:USD50000,00
:39A:10/10
:44E:NHAVA SHEVA
:44F:HAMBURG
:44C:270201
:45A:SYNTHETIC RESIN
:46A:+SIGNED COMMERCIAL INVOICE IN 3 COPIES
:47A:+ALL DOCUMENTS MUST SHOW THE LC NUMBER
:48:21 DAYS AFTER SHIPMENT
"""


async def test_create_by_hand(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.post(LC_URL, json=lc_body(), headers=ws.headers())
    lc = await ok(r, 201)
    assert r.headers["ETag"] == 'W/"1"'
    assert lc["source"] == "manual"
    assert lc["tags"] == {}
    assert lc["status"] == "received"
    assert [d["position"] for d in lc["documents"]] == [1, 2, 3]
    assert len(lc["conditions"]) == 1
    assert lc["utilised_amount"] == "0.0000"
    assert lc["balance"] == "105000.0000"
    assert lc["days_to_expiry"] == 90
    assert lc["days_to_latest_shipment"] == 60
    detail = await ok(await client.get(f"{LC_URL}/{lc['id']}", headers=ws.headers()))
    assert {"closed", "cancelled", "accepted"} <= set(detail["transitions"])
    assert "expired" not in detail["transitions"]


async def test_create_from_mt700_still_works(client: httpx.AsyncClient, ws: Workspace) -> None:
    text = MT700.format(n=uuid.uuid4().hex[:6].upper())
    lc = await ok(await client.post(LC_URL, json={"mt700": text}, headers=ws.headers()), 201)
    assert lc["source"] == "mt700"
    assert lc["amount"] == "50000.0000"
    assert lc["balance"] == "55000.0000"


@pytest.mark.parametrize(
    "body",
    [
        {"lc_number": "X1"},  # missing expiry, currency, amount
        {**lc_body(), "mt700": MT700.format(n="BOTH")},  # both sources
        lc_body(amount=1000.5),  # a float
        lc_body(amount="0"),
        lc_body(tolerance_plus_pct="101"),
        lc_body(presentation_days=400),
    ],
)
async def test_create_validation(
    client: httpx.AsyncClient, ws: Workspace, body: dict[str, Any]
) -> None:
    assert (await client.post(LC_URL, json=body, headers=ws.headers())).status_code == 422


async def test_dates_and_duplicate_numbers(client: httpx.AsyncClient, ws: Workspace) -> None:
    late = lc_body(latest_shipment_date=(today() + timedelta(days=200)).isoformat())
    r = await client.post(LC_URL, json=late, headers=ws.headers())
    assert r.status_code == 422
    assert code(r) == "lc_dates"
    lc = await create_lc(client, ws)
    dup = await client.post(LC_URL, json=lc_body(lc_number=lc["lc_number"]), headers=ws.headers())
    assert dup.status_code == 409


async def test_patch_edits_terms_and_resplits_clauses(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lc = await create_lc(client, ws)
    url = f"{LC_URL}/{lc['id']}"
    body = {"amount": "120000", "documents_required_text": "+COMMERCIAL INVOICE"}
    assert (await client.patch(url, json=body, headers=ws.headers())).status_code == 428
    assert (
        await client.patch(url, json=body, headers={**ws.headers(), **match(9)})
    ).status_code == 412
    r = await client.patch(url, json=body, headers={**ws.headers(), **match(1)})
    edited = await ok(r)
    assert r.headers["ETag"] == 'W/"2"'
    assert edited["amount"] == "120000.0000"
    assert len(edited["documents"]) == 1
    removed = await client.patch(url, json={"amount": None}, headers={**ws.headers(), **match(2)})
    assert removed.status_code == 422
    other = await create_lc(client, ws)
    taken = await client.patch(
        url, json={"lc_number": other["lc_number"]}, headers={**ws.headers(), **match(2)}
    )
    assert taken.status_code == 409
    history = await ok(
        await client.get(
            "/api/v1/audit",
            params={"subject_type": "letter_of_credit", "subject_id": lc["id"]},
            headers=ws.headers(),
        )
    )
    assert any("terms edited" in e["summary"] for e in history["items"])


async def test_lifecycle_transitions_and_guards(client: httpx.AsyncClient, ws: Workspace) -> None:
    lc = await create_lc(client, ws)
    url = f"{LC_URL}/{lc['id']}/transitions"

    async def go(to: str, version: int, reason: str | None = None) -> httpx.Response:
        body: dict[str, Any] = {"to": to}
        if reason:
            body["reason"] = reason
        return await client.post(url, json=body, headers={**ws.headers(), **match(version)})

    assert (await ok(await go("under_review", 1)))["status"] == "under_review"
    not_yet = await go("expired", 2)
    assert not_yet.status_code == 409
    assert code(not_yet) == "not_expired"
    no_reason = await go("cancelled", 2)
    assert no_reason.status_code == 409
    assert code(no_reason) == "reason_required"
    accepted = await ok(await go("accepted", 2))
    assert accepted["status_changed_at"] is not None
    closed = await ok(await go("closed", 3, reason="Fully drawn"))
    assert closed["status"] == "closed"
    assert closed["status_reason"] == "Fully drawn"
    # An ended LC takes no writes at all.
    again = await go("accepted", 4)
    assert again.status_code == 409
    patch = await client.patch(
        f"{LC_URL}/{lc['id']}", json={"amount": "1"}, headers={**ws.headers(), **match(4)}
    )
    assert patch.status_code == 409
    assert code(patch) == "lc_closed"


async def test_expired_after_the_date(client: httpx.AsyncClient, ws: Workspace) -> None:
    lc = await create_lc(
        client,
        ws,
        issue_date=(today() - timedelta(days=100)).isoformat(),
        expiry_date=(today() - timedelta(days=1)).isoformat(),
        latest_shipment_date=(today() - timedelta(days=30)).isoformat(),
    )
    url = f"{LC_URL}/{lc['id']}/transitions"
    expired = await client.post(url, json={"to": "expired"}, headers={**ws.headers(), **match(1)})
    assert (await ok(expired))["status"] == "expired"
    closed = await client.post(url, json={"to": "closed"}, headers={**ws.headers(), **match(2)})
    assert (await ok(closed))["status"] == "closed"


async def test_cancel_refused_while_a_drawing_is_live(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lc = await create_lc(client, ws)
    sid = (await make_shipment(client, ws))["id"]
    sub = await create_submission(
        client, ws, await bank(client, ws), [sid], route="lc", lc_id=lc["id"]
    )
    r = await client.post(
        f"{LC_URL}/{lc['id']}/transitions",
        json={"to": "cancelled", "reason": "Buyer cancelled"},
        headers={**ws.headers(), **match(1)},
    )
    assert r.status_code == 409
    assert code(r) == "has_dependents"
    assert r.json()["details"]["dependents"][0]["refs"] == [sub["ref"]]
    await ok(await move(client, ws, sub, "submitted", date=today().isoformat()))
    close = await client.post(
        f"{LC_URL}/{lc['id']}/transitions",
        json={"to": "closed"},
        headers={**ws.headers(), **match(1)},
    )
    assert close.status_code == 409
    assert code(close) == "open_drawings"


async def test_scrutiny_round_trip_and_staleness(client: httpx.AsyncClient, ws: Workspace) -> None:
    lc = await create_lc(client, ws)
    url = f"{LC_URL}/{lc['id']}/scrutiny"
    r = await client.get(url, headers=ws.headers())
    scrutiny = await ok(r)
    assert r.headers["ETag"] == 'W/"0"'
    keys = {i["clause_key"]: i for i in scrutiny["items"]}
    assert {"32B", "39A", "31D", "43T", "44C", "46A.1", "46A.3", "47A.1"} <= set(keys)
    assert "transhipment_prohibited" in keys["43T"]["flags"]
    assert keys["43T"]["flag_labels"]
    assert scrutiny["complete"] is False
    items = [{"clause_key": k, "decision": "ok"} for k in keys if k not in ("46A.3", "43T")] + [
        {
            "clause_key": "46A.3",
            "decision": "amend",
            "proposed_text": "INSPECTION CERTIFICATE BY AN INDEPENDENT SURVEYOR",
        },
        {"clause_key": "43T", "decision": "accept_risk", "comment": "Direct sailing booked"},
    ]
    assert (await client.put(url, json={"items": items}, headers=ws.headers())).status_code == 428
    saved = await ok(
        await client.put(url, json={"items": items}, headers={**ws.headers(), **match(0)})
    )
    assert saved["complete"] is True
    assert saved["version"] == 1
    assert saved["summary"]["amend"] == 1
    assert saved["summary"]["accept_risk"] == 1
    assert saved["summary"]["pending"] == 0
    # Editing a clause makes its decision stale (and the scrutiny incomplete again).
    patched = await client.patch(
        f"{LC_URL}/{lc['id']}",
        json={"goods_description": "SYNTHETIC RESIN, 25 KG BAGS"},
        headers={**ws.headers(), **match(1)},
    )
    await ok(patched)
    after = await ok(await client.get(url, headers=ws.headers()))
    stale = [i for i in after["items"] if i["stale"]]
    assert [i["clause_key"] for i in stale] == ["45A"]
    assert after["complete"] is False


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        ({"clause_key": "99Z", "decision": "ok"}, "clause_unknown"),
        ({"clause_key": "32B", "decision": "amend"}, "amend_needs_wording"),
        ({"clause_key": "32B", "decision": "accept_risk"}, "risk_needs_comment"),
    ],
)
async def test_scrutiny_validation(
    client: httpx.AsyncClient, ws: Workspace, item: dict[str, str], expected: str
) -> None:
    lc = await create_lc(client, ws)
    r = await client.put(
        f"{LC_URL}/{lc['id']}/scrutiny",
        json={"items": [item]},
        headers={**ws.headers(), **match(0)},
    )
    assert r.status_code == 422
    assert code(r) == expected


async def test_links_to_orders_and_shipments(client: httpx.AsyncClient, ws: Workspace) -> None:
    lc = await create_lc(client, ws)
    so = str(await new_sales_order(client, ws))
    ship = await make_shipment(client, ws)
    url = f"{LC_URL}/{lc['id']}/links"
    so_link = await ok(
        await client.post(
            url, json={"subject_type": "sales_order", "subject_id": so}, headers=ws.headers()
        ),
        201,
    )
    assert so_link["ref"]
    ship_link = await ok(
        await client.post(
            url, json={"subject_type": "shipment", "subject_id": ship["id"]}, headers=ws.headers()
        ),
        201,
    )
    dup = await client.post(
        url, json={"subject_type": "shipment", "subject_id": ship["id"]}, headers=ws.headers()
    )
    assert dup.status_code == 409
    assert code(dup) == "link_exists"
    missing = await client.post(
        url,
        json={"subject_type": "sales_order", "subject_id": str(uuid.uuid4())},
        headers=ws.headers(),
    )
    assert missing.status_code == 422
    # The shipment got the LC as its own (through the coordinator).
    shipment = await ok(await client.get(f"/api/v1/shipments/{ship['id']}", headers=ws.headers()))
    assert shipment["lc_id"] == lc["id"]
    detail = await ok(await client.get(f"{LC_URL}/{lc['id']}", headers=ws.headers()))
    assert {link["subject_type"] for link in detail["links"]} == {"sales_order", "shipment"}
    # Unlink: archived, the shipment's lc_id cleared.
    r = await client.delete(f"{url}/{ship_link['id']}", headers=ws.headers())
    assert r.status_code == 204
    shipment = await ok(await client.get(f"/api/v1/shipments/{ship['id']}", headers=ws.headers()))
    assert shipment["lc_id"] is None
    assert (
        await client.delete(f"{url}/{ship_link['id']}", headers=ws.headers())
    ).status_code == 404
    relinked = await client.post(
        url, json={"subject_type": "shipment", "subject_id": ship["id"]}, headers=ws.headers()
    )
    assert relinked.status_code == 201


async def test_unlink_refused_while_a_drawing_covers_the_shipment(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lc = await create_lc(client, ws)
    ship = await make_shipment(client, ws)
    link = await ok(
        await client.post(
            f"{LC_URL}/{lc['id']}/links",
            json={"subject_type": "shipment", "subject_id": ship["id"]},
            headers=ws.headers(),
        ),
        201,
    )
    await create_submission(
        client, ws, await bank(client, ws), [ship["id"]], route="lc", lc_id=lc["id"]
    )
    r = await client.delete(f"{LC_URL}/{lc['id']}/links/{link['id']}", headers=ws.headers())
    assert r.status_code == 409
    assert code(r) == "has_dependents"


async def test_utilisation_shows_drawings_and_balance(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lc = await create_lc(client, ws)
    ship = await make_shipment(client, ws, lc_id=lc["id"])
    bank_id = await bank(client, ws)
    first = await create_submission(
        client, ws, bank_id, [ship["id"]], route="lc", lc_id=lc["id"], amount="60000"
    )
    await ok(await move(client, ws, first, "submitted", date=today().isoformat()))
    draft = await create_submission(
        client, ws, bank_id, [ship["id"]], route="lc", lc_id=lc["id"], amount="40000"
    )
    u = await ok(await client.get(f"{LC_URL}/{lc['id']}/utilisation", headers=ws.headers()))
    assert u["maximum_amount"] == "105000.0000"
    assert u["minimum_full_drawing"] == "95000.0000"
    assert u["drawn_amount"] == "60000.0000"
    assert u["balance"] == "45000.0000"
    assert u["utilised_pct"] == "60.0000"
    drawings = {d["ref"]: d for d in u["drawings"]}
    assert drawings[first["ref"]]["counts_as_drawn"] is True
    assert drawings[draft["ref"]]["counts_as_drawn"] is False
    # The shipment named the LC at creation: it shows as linked without a link row.
    assert [(link["subject_id"], link["id"]) for link in u["links"]] == [(ship["id"], None)]
    page = await ok(await client.get(LC_URL, headers=ws.headers()))
    row = next(r for r in page["items"] if r["id"] == lc["id"])
    assert row["utilised_amount"] == "60000.0000"
    assert row["balance"] == "45000.0000"


async def test_permissions_and_tenants(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    lc = await create_lc(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.get(f"{LC_URL}/{lc['id']}/scrutiny", headers=viewer)).status_code == 200
    assert (await client.get(f"{LC_URL}/{lc['id']}/utilisation", headers=viewer)).status_code == 200
    for r in (
        await client.patch(
            f"{LC_URL}/{lc['id']}", json={"amount": "1"}, headers={**viewer, **match(1)}
        ),
        await client.post(f"{LC_URL}", json=lc_body(), headers=viewer),
        await client.post(
            f"{LC_URL}/{lc['id']}/links",
            json={"subject_type": "shipment", "subject_id": str(uuid.uuid4())},
            headers=viewer,
        ),
    ):
        assert r.status_code == 403
    other = other_ws.headers()
    for url in (
        f"{LC_URL}/{lc['id']}",
        f"{LC_URL}/{lc['id']}/scrutiny",
        f"{LC_URL}/{lc['id']}/utilisation",
    ):
        assert (await client.get(url, headers=other)).status_code == 404
    r = await client.post(
        f"{LC_URL}/{lc['id']}/transitions", json={"to": "accepted"}, headers={**other, **match(1)}
    )
    assert r.status_code == 404
