"""Leads from websites and marketplaces become enquiries (#316): lead sources, the public signed
intake URL, de-duplication, the `leads` import kind, secrets and tenant isolation."""

from __future__ import annotations

import io
import json
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app.api import ratelimits
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.core import clock
from app.core.config import get_settings
from app.core.constants import ActorType, Role
from app.core.order_constants import LEAD_RATE_BURST_WINDOW_S
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.services.lead_intake_service import sign
from tests.integration.conftest import Workspace
from tests.integration.orders_support import party

pytestmark = pytest.mark.integration

API = "/api/v1"
SOURCES = f"{API}/lead-sources"
REQUIREMENTS = f"{API}/orders/requirements"
IMPORTS = f"{API}/imports"

# The ticket's example lead (synthetic).
LEAD: dict[str, Any] = {
    "name": "Omar Synthetic",
    "company": "Synthetic Foods LLC",
    "email": "omar@synthfoods.example",
    "country": "AE",
    "message": "Need 2 FCL cumin seeds monthly",
    "product": "Cumin seeds",
}


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def _rows(ws: Workspace, sql: str, **params: Any) -> Sequence[Any]:
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        return (await s.execute(text(sql), params)).all()


async def _source(client: httpx.AsyncClient, ws: Workspace, **body: Any) -> dict[str, Any]:
    payload = {"name": f"Website form {uuid.uuid4().hex[:6]}", "kind": "website", **body}
    r = await client.post(SOURCES, json=payload, headers=ws.headers())
    assert r.status_code == 201, r.text
    data: dict[str, Any] = r.json()
    return data


async def _post_lead(
    client: httpx.AsyncClient,
    source: dict[str, Any],
    lead: dict[str, Any] | None = None,
    *,
    secret: str | None = None,
    signature: str | None = None,
) -> httpx.Response:
    body = json.dumps(lead if lead is not None else LEAD).encode()
    headers = {"Content-Type": "application/json"}
    key = secret if secret is not None else source.get("secret")
    if signature is not None:
        headers["X-EximFlow-Signature"] = signature
    elif key:
        headers["X-EximFlow-Signature"] = sign(key, body)
    return await client.post(f"{API}{source['intake_path']}", content=body, headers=headers)


async def _lead_enquiries(client: httpx.AsyncClient, ws: Workspace) -> list[dict[str, Any]]:
    r = await client.get(REQUIREMENTS, params={"limit": 200}, headers=ws.headers())
    assert r.status_code == 200, r.text
    return [i for i in r.json()["items"] if i["lead"] is not None]


async def _user_id(client: httpx.AsyncClient, headers: dict[str, str]) -> str:
    r = await client.get(f"{API}/me", headers=headers)
    assert r.status_code == 200, r.text
    return str(r.json()["user_id"])


def _problem(r: httpx.Response, status: int, code: str | None = None) -> None:
    assert r.status_code == status, r.text
    if code is not None:
        assert (r.json().get("details") or {}).get("code") == code, r.text


# ---------------------------------------------------------------- AC1


async def test_ac1_a_signed_json_lead_becomes_an_unverified_enquiry_and_notifies_the_owner(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sales = await ws.add_member(Role.SALES, name="Lead Owner")
    owner_id = await _user_id(client, sales)
    source = await _source(client, ws, default_owner_id=owner_id)

    r = await _post_lead(client, source)
    assert r.status_code == 202, r.text
    assert r.json() == {"status": "accepted"}

    [enquiry] = await _lead_enquiries(client, ws)
    assert enquiry["source_channel"] == "website"
    assert enquiry["customer_id"] is None
    assert enquiry["lead_source_id"] == source["id"]
    assert enquiry["lead_source_name"] == source["name"]
    assert enquiry["lead_duplicates"] == 0
    lead = enquiry["lead"]
    assert lead["contact_name"] == "Omar Synthetic"
    assert lead["company"] == "Synthetic Foods LLC"
    assert lead["email"] == "omar@synthfoods.example"
    assert lead["country"] == "AE"
    assert lead["message"] == "Need 2 FCL cumin seeds monthly"
    assert lead["product"] == "Cumin seeds"
    assert lead["verified"] is False
    assert lead["via"] == "intake"
    # Shown on the enquiry record too.
    detail = await client.get(f"{REQUIREMENTS}/{enquiry['id']}", headers=ws.headers())
    assert detail.json()["lead"]["product"] == "Cumin seeds"

    # The default owner is told in the app, and nobody by email.
    notes = await client.get(f"{API}/notifications", headers=sales)
    assert notes.status_code == 200, notes.text
    mine = [n for n in notes.json()["items"] if n["kind"] == "lead_received"]
    assert len(mine) == 1
    assert source["name"] in mine[0]["title"]
    rows = await _rows(
        ws,
        "SELECT recipient_id, emailed, subject_type, subject_id FROM notifications"
        " WHERE kind = 'lead_received'",
    )
    assert [(str(r[0]), r[1], r[2], str(r[3])) for r in rows] == [
        (owner_id, False, "requirement", enquiry["id"])
    ]
    # Logged as events; the source records when its last lead came.
    events = await _rows(
        ws,
        "SELECT type FROM domain_events WHERE subject_id = :id",
        id=uuid.UUID(enquiry["id"]),
    )
    assert {"requirement.created", "lead.received"} <= {e[0] for e in events}
    got = await client.get(f"{SOURCES}/{source['id']}", headers=ws.headers())
    assert got.json()["last_lead_at"] is not None


async def test_ac1_token_mode_marketplace_form_post_is_accepted(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    source = await _source(
        client, ws, kind="marketplace", marketplace="tradeindia", auth_mode="token"
    )
    r = await client.post(
        f"{API}{source['intake_path']}",
        content=b"name=Lin+Synthetic&email=lin%40synthetic.example&product=Fennel&id=TI-7",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert r.status_code == 202, r.text
    [enquiry] = await _lead_enquiries(client, ws)
    assert enquiry["source_channel"] == "marketplace"
    assert enquiry["lead"]["source_ref"] == "TI-7"


async def test_ac1_indiamart_preset_maps_the_push_payload(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    source = await _source(
        client,
        ws,
        kind="marketplace",
        marketplace="indiamart",
        auth_mode="token",
        preset="indiamart",
    )
    push = {
        "CODE": 200,
        "STATUS": "SUCCESS",
        "RESPONSE": {
            "UNIQUE_QUERY_ID": "2853617791",
            "SENDER_NAME": "Synthetic Buyer",
            "SENDER_EMAIL": "buyer@synthetic.example",
            "SENDER_COUNTRY_ISO": "IN",
            "QUERY_PRODUCT_NAME": "Cumin Seeds",
            "QUERY_MESSAGE": "Need 5 MT",
        },
    }
    assert (await _post_lead(client, source, push)).json() == {"status": "accepted"}
    assert (await _post_lead(client, source, push)).json() == {"status": "duplicate"}
    [enquiry] = await _lead_enquiries(client, ws)
    assert enquiry["lead"]["source_ref"] == "2853617791"
    assert enquiry["lead_duplicates"] == 1


async def test_ac1_a_lead_with_nothing_readable_is_a_400_and_creates_nothing(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    source = await _source(client, ws)
    _problem(await _post_lead(client, source, {"name": "Only A Name"}), 400, "lead_empty")
    _problem(await _post_lead(client, source, [1, 2]), 400, "lead_body_invalid")  # type: ignore[arg-type]
    assert await _lead_enquiries(client, ws) == []


# ---------------------------------------------------------------- AC2


async def test_ac2_a_wrong_or_missing_signature_is_a_401_and_creates_nothing(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    source = await _source(client, ws)
    _problem(await _post_lead(client, source, signature="sha256=" + "0" * 64), 401,
             "lead_signature_invalid")  # fmt: skip
    _problem(await _post_lead(client, source, secret=""), 401, "lead_signature_invalid")
    _problem(await _post_lead(client, source, secret="lss_not_the_secret"), 401,
             "lead_signature_invalid")  # fmt: skip
    assert await _lead_enquiries(client, ws) == []


async def test_ac2_unknown_disabled_and_archived_sources_are_a_404(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    unknown = {"intake_path": "/lead-intake/lsk_" + "x" * 43, "secret": "lss_x"}
    _problem(await _post_lead(client, unknown), 404, "lead_source_not_found")
    _problem(await _post_lead(client, {"intake_path": "/lead-intake/nonsense"}), 404)

    disabled = await _source(client, ws, enabled=False)
    _problem(await _post_lead(client, disabled), 404, "lead_source_not_found")

    archived = await _source(client, ws)
    r = await client.delete(f"{SOURCES}/{archived['id']}", headers=ws.headers())
    assert r.status_code == 200, r.text
    assert r.json()["archived_at"] is not None
    _problem(await _post_lead(client, archived), 404, "lead_source_not_found")
    assert await _lead_enquiries(client, ws) == []


async def test_ac2_a_body_over_64_kb_is_a_413(client: httpx.AsyncClient, ws: Workspace) -> None:
    source = await _source(client, ws)
    big = {**LEAD, "message": "x" * (64 * 1024)}
    _problem(await _post_lead(client, source, big), 413, "lead_too_large")
    just_under = {**LEAD, "message": "y" * (60 * 1024)}
    assert (await _post_lead(client, source, just_under)).status_code == 202


async def test_ac2_over_the_rate_is_a_429_and_wrong_signatures_count(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = get_settings()
    monkeypatch.setattr(
        ratelimits, "get_settings", lambda: real.model_copy(update={"http_rate_limits": True})
    )
    limiter = MemoryRateLimiter()
    app.dependency_overrides[ratelimits.get_request_rate_limiter] = lambda: limiter
    source = await _source(client, ws)
    other = await _source(client, ws)
    bad = "sha256=" + "0" * 64
    # The limiter counts in fixed 10-second windows: with the clock running, a slow burst could
    # straddle two windows and never reach the limit (it did under parallel load, #719). The burst
    # runs at the start of one window.
    now = int(clock.now().timestamp())
    window_start = datetime.fromtimestamp(now - now % LEAD_RATE_BURST_WINDOW_S, UTC)
    with clock.frozen_at(window_start):
        for _ in range(10):  # the burst: 10 in 10 seconds
            _problem(await _post_lead(client, source, signature=bad), 401)
        r = await _post_lead(client, source)
    _problem(r, 429)
    assert int(r.headers["Retry-After"]) >= 1
    assert await _lead_enquiries(client, ws) == []
    # Per source: another source isn't throttled.
    assert (await _post_lead(client, other)).status_code == 202


# ---------------------------------------------------------------- AC3


async def test_ac3_the_same_source_reference_again_counts_a_duplicate(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    source = await _source(client, ws)
    lead = {"id": "WEB-1", "email": "a@synthetic.example", "message": "Price for sesame?"}
    assert (await _post_lead(client, source, lead)).json() == {"status": "accepted"}
    # Even with other words, the same reference from the same source is the same lead.
    again = {**lead, "message": "Price for sesame please", "email": "b@synthetic.example"}
    assert (await _post_lead(client, source, again)).json() == {"status": "duplicate"}
    assert (await _post_lead(client, source, again)).json() == {"status": "duplicate"}
    [enquiry] = await _lead_enquiries(client, ws)
    assert enquiry["lead_duplicates"] == 2
    events = await _rows(
        ws,
        "SELECT count(*) FROM domain_events WHERE type = 'requirement.lead_duplicate'"
        " AND subject_id = :id",
        id=uuid.UUID(enquiry["id"]),
    )
    assert events[0][0] == 2
    # Only the first one notified anybody.
    notes = await _rows(ws, "SELECT count(*) FROM notifications WHERE kind = 'lead_received'")
    assert notes[0][0] == 1


async def test_ac3_same_email_and_product_from_any_source_is_a_duplicate(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    website = await _source(client, ws)
    market = await _source(client, ws, kind="marketplace", auth_mode="token")
    assert (await _post_lead(client, website)).json() == {"status": "accepted"}
    shouted = {**LEAD, "email": "OMAR@synthfoods.example", "product": "  CUMIN   seeds "}
    assert (await _post_lead(client, market, shouted)).json() == {"status": "duplicate"}
    other_product = {**LEAD, "product": "Fennel seeds"}
    assert (await _post_lead(client, website, other_product)).json() == {"status": "accepted"}
    enquiries = await _lead_enquiries(client, ws)
    assert sorted(e["lead_duplicates"] for e in enquiries) == [0, 1]


async def test_ac3_an_old_enquiry_does_not_make_a_new_lead_a_duplicate(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    source = await _source(client, ws)
    assert (await _post_lead(client, source)).json() == {"status": "accepted"}
    await _age_leads(ws, days=15)
    assert (await _post_lead(client, source)).json() == {"status": "accepted"}
    assert len(await _lead_enquiries(client, ws)) == 2


async def _age_leads(ws: Workspace, *, days: int) -> None:
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        await s.execute(
            text(
                "UPDATE requirements SET received_at = received_at - make_interval(days => :d)"
                " WHERE lead IS NOT NULL"
            ),
            {"d": days},
        )


# ---------------------------------------------------------------- AC4


async def test_ac4_no_party_is_created_or_matched_and_a_member_converts_it(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    # A party whose name and email match the lead exactly is still not linked.
    existing = await party(client, ws, "Synthetic Foods LLC", ["customer"], country="AE")
    before = await _rows(ws, "SELECT count(*) FROM parties")
    contacts_before = await _rows(ws, "SELECT count(*) FROM contacts")
    source = await _source(client, ws)
    assert (await _post_lead(client, source)).status_code == 202
    assert (await _rows(ws, "SELECT count(*) FROM parties")) == before
    assert (await _rows(ws, "SELECT count(*) FROM contacts")) == contacts_before
    [enquiry] = await _lead_enquiries(client, ws)
    assert enquiry["customer_id"] is None

    r = await client.patch(
        f"{REQUIREMENTS}/{enquiry['id']}",
        json={"customer_id": existing},
        headers={**ws.headers(), "If-Match": f'W/"{enquiry["version"]}"'},
    )
    assert r.status_code == 200, r.text
    converted = r.json()
    assert converted["customer_id"] == existing
    # The lead block stays as what the buyer said.
    assert converted["lead"]["company"] == "Synthetic Foods LLC"
    assert converted["lead_source_id"] == source["id"]


# ---------------------------------------------------------------- AC5


def _csv(rows: list[list[str]]) -> bytes:
    import csv

    out = io.StringIO()
    csv.writer(out).writerows(rows)
    return out.getvalue().encode()


HEADER = ["Lead source", "Lead reference", "Sender Name", "Company name", "Email", "Phone",
          "Country", "Product name", "Quantity", "Message"]  # fmt: skip


async def _import(
    client: httpx.AsyncClient, ws: Workspace, data: bytes, *, headers: dict[str, str] | None = None
) -> tuple[dict[str, Any], dict[int, dict[str, Any]]]:
    h = headers or ws.headers()
    r = await client.post(
        IMPORTS,
        files={"file": ("leads.csv", io.BytesIO(data), "text/csv")},
        data={"kind": "leads"},
        headers=h,
    )
    assert r.status_code == 201, r.text
    created = r.json()
    columns = [
        {"column": p["column"], "field": p["field"] or "ignore"} for p in created["proposal"]
    ]
    mapped = await client.post(
        f"{IMPORTS}/{created['id']}/confirm-mapping", json={"columns": columns}, headers=h
    )
    assert mapped.status_code == 200, mapped.text
    done = await client.post(f"{IMPORTS}/{created['id']}/confirm", headers=h)
    assert done.status_code == 200, done.text
    rows = await client.get(f"{IMPORTS}/{created['id']}/rows", params={"limit": 200}, headers=h)
    return done.json(), {row["row_number"]: row for row in rows.json()["items"]}


async def test_ac5_the_leads_import_creates_the_same_enquiries_with_the_same_dedupe(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    parties_before = await _rows(ws, "SELECT count(*) FROM parties")
    market = await _source(client, ws, name="IndiaMART export", kind="marketplace",
                           auth_mode="token")  # fmt: skip
    # Already received through the intake URL: email + product.
    website = await _source(client, ws)
    assert (await _post_lead(client, website)).json() == {"status": "accepted"}

    data = _csv(
        [
            HEADER,
            ["IndiaMART export", "IM-1", "Ana Synthetic", "Synthetic Spices", "ana@spice.example",
             "", "ES", "Turmeric", "1 FCL", "Quote CIF Valencia"],
            ["IndiaMART export", "IM-1", "Ana Again", "", "other@spice.example", "", "", "",
             "", ""],
            ["", "", "Omar", "", "OMAR@synthfoods.example", "", "", "cumin  seeds", "", ""],
            ["", "", "Phone Only", "", "", "+34 600 000 000", "", "Pepper", "", ""],
            ["No such source", "X-1", "Bad", "", "bad@spice.example", "", "", "", "", ""],
            ["", "", "Nobody", "", "", "", "", "Saffron", "", ""],
        ]
    )  # fmt: skip
    summary, rows = await _import(client, ws, data)
    statuses = {n: rows[n]["status"] for n in rows}
    assert statuses == {
        2: "created", 3: "duplicate", 4: "duplicate", 5: "created", 6: "invalid", 7: "invalid",
    }  # fmt: skip
    assert summary["status"] == "completed"
    assert {e["code"] for e in rows[6]["errors"]} >= {"lead_source_unknown"}
    assert {e["code"] for e in rows[7]["errors"]} >= {"required"}
    assert "Same lead reference" in (rows[3]["duplicate_reason"] or "")
    assert "Same email and product" in (rows[4]["duplicate_reason"] or "")

    enquiries = {e["id"]: e for e in await _lead_enquiries(client, ws)}
    assert len(enquiries) == 3
    imported = enquiries[rows[2]["entity_id"]]
    assert imported["source_channel"] == "marketplace"
    assert imported["customer_id"] is None
    assert imported["lead_source_id"] == market["id"]
    assert imported["lead_source_name"] == "IndiaMART export"
    assert imported["lead"]["via"] == "import"
    assert imported["lead"]["source_ref"] == "IM-1"
    assert imported["lead"]["quantity"] == "1 FCL"
    no_source = enquiries[rows[5]["entity_id"]]
    assert no_source["lead_source_id"] is None
    assert no_source["source_channel"] == "marketplace"
    # The duplicate row points at the intake's enquiry and doesn't change its count.
    assert enquiries[rows[4]["entity_id"]]["lead_duplicates"] == 0

    # The same file again: the referenced and the email + product leads are duplicates now (a
    # phone-only lead without a reference has no de-duplication key, as at the intake URL).
    _, again = await _import(client, ws, data)
    assert again[2]["status"] == "duplicate"
    assert again[2]["entity_id"] == rows[2]["entity_id"]
    assert again[4]["status"] == "duplicate"
    assert again[5]["status"] == "created"
    assert len(await _lead_enquiries(client, ws)) == 4
    # No party was made from any lead.
    assert (await _rows(ws, "SELECT count(*) FROM parties")) == parties_before


async def test_ac5_the_leads_import_needs_trade_write(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    viewer = await ws.add_member(Role.VIEWER)
    r = await client.post(
        IMPORTS,
        files={"file": ("leads.csv", io.BytesIO(_csv([HEADER])), "text/csv")},
        data={"kind": "leads"},
        headers=viewer,
    )
    assert r.status_code == 403, r.text


# ---------------------------------------------------------------- AC6


async def test_ac6_the_secret_is_encrypted_at_rest_and_only_returned_by_create_and_rotate(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    source = await _source(client, ws)
    secret = source["secret"]
    assert secret.startswith("lss_")
    assert source["has_secret"] is True
    assert source["intake_path"].startswith("/lead-intake/lsk_")

    [stored] = await _rows(
        ws, "SELECT secret_encrypted FROM lead_sources WHERE id = :id", id=uuid.UUID(source["id"])
    )
    raw = bytes(stored[0])
    assert secret.encode() not in raw
    assert raw.startswith(b"enc:v1:")

    got = await client.get(f"{SOURCES}/{source['id']}", headers=ws.headers())
    listed = await client.get(SOURCES, headers=ws.headers())
    assert "secret" not in got.json()
    assert all("secret" not in s for s in listed.json()["items"])
    assert source["id"] in {s["id"] for s in listed.json()["items"]}

    rotated = await client.post(f"{SOURCES}/{source['id']}/rotate-secret", headers=ws.headers())
    assert rotated.status_code == 200, rotated.text
    new_secret = rotated.json()["secret"]
    assert new_secret != secret
    _problem(await _post_lead(client, source, secret=secret), 401, "lead_signature_invalid")
    assert (await _post_lead(client, source, secret=new_secret)).status_code == 202
    audit = await _rows(
        ws,
        "SELECT summary, changes::text FROM audit_log WHERE subject_type = 'lead_source'"
        " AND subject_id = :id",
        id=uuid.UUID(source["id"]),
    )
    assert len(audit) == 2
    assert all(secret not in str(a) and new_secret not in str(a) for a in audit)


@pytest.mark.parametrize("role", [Role.SALES, Role.OPERATIONS, Role.VIEWER, Role.FINANCE])
async def test_ac6_lead_sources_need_settings_manage(
    client: httpx.AsyncClient, ws: Workspace, role: Role
) -> None:
    source = await _source(client, ws)
    member = await ws.add_member(role)
    calls = [
        ("GET", SOURCES, None),
        ("POST", SOURCES, {"name": "Nope", "kind": "website"}),
        ("GET", f"{SOURCES}/{source['id']}", None),
        ("PATCH", f"{SOURCES}/{source['id']}", {"enabled": False}),
        ("DELETE", f"{SOURCES}/{source['id']}", None),
        ("POST", f"{SOURCES}/{source['id']}/rotate-secret", None),
    ]
    for method, url, body in calls:
        r = await client.request(method, url, json=body, headers={**member, "If-Match": 'W/"1"'})
        assert r.status_code == 403, (method, url, r.text)


async def test_ac6_a_token_never_reaches_another_workspace(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    mine = await _source(client, ws)
    theirs = await _source(client, other_ws)
    assert (await _post_lead(client, mine)).status_code == 202
    assert await _lead_enquiries(client, other_ws) == []
    # Their secret doesn't open my source, nor mine theirs.
    _problem(await _post_lead(client, mine, secret=theirs["secret"]), 401)
    # The other workspace can't see or change my source.
    for method in ("GET", "PATCH", "DELETE"):
        r = await client.request(
            method,
            f"{SOURCES}/{mine['id']}",
            json={"enabled": False} if method == "PATCH" else None,
            headers={**other_ws.headers(), "If-Match": 'W/"1"'},
        )
        _problem(r, 404)
    r = await client.post(f"{SOURCES}/{mine['id']}/rotate-secret", headers=other_ws.headers())
    _problem(r, 404)
    assert mine["id"] not in {
        s["id"] for s in (await client.get(SOURCES, headers=other_ws.headers())).json()["items"]
    }
    # RLS: the other workspace's session sees none of my rows.
    assert (await _rows(other_ws, "SELECT count(*) FROM lead_sources WHERE id = :id",
                        id=uuid.UUID(mine["id"])))[0][0] == 0  # fmt: skip


# ---------------------------------------------------------------- settings CRUD


async def test_update_needs_if_match_and_checks_names_and_owner(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    source = await _source(client, ws, name="Website form")
    await _source(client, ws, name="Alibaba", kind="marketplace")
    url = f"{SOURCES}/{source['id']}"
    _problem(await client.patch(url, json={"enabled": False}, headers=ws.headers()), 428)
    stale = {**ws.headers(), "If-Match": 'W/"99"'}
    _problem(await client.patch(url, json={"enabled": False}, headers=stale), 412)
    current = {**ws.headers(), "If-Match": f'W/"{source["version"]}"'}
    _problem(await client.patch(url, json={"name": "alibaba"}, headers=current), 409,
             "lead_source_name_taken")  # fmt: skip
    _problem(
        await client.patch(url, json={"default_owner_id": str(uuid.uuid4())}, headers=current),
        422,
        "lead_owner_not_member",
    )
    _problem(await client.patch(url, json={"name": None}, headers=current), 422)
    r = await client.patch(
        url,
        json={"enabled": False, "field_map": {"email": "Email", "product": "Product"}},
        headers=current,
    )
    assert r.status_code == 200, r.text
    assert r.json()["enabled"] is False
    assert r.json()["field_map"] == {"email": "Email", "product": "Product"}
    assert r.headers["ETag"] == f'W/"{source["version"] + 1}"'
    audit = await _rows(
        ws,
        "SELECT action FROM audit_log WHERE subject_type = 'lead_source' AND subject_id = :id",
        id=uuid.UUID(source["id"]),
    )
    assert sorted(a[0] for a in audit) == ["create", "update"]


async def test_create_validates_and_refuses_duplicates(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await _source(client, ws, name="Website form")
    r = await client.post(
        SOURCES, json={"name": "WEBSITE FORM", "kind": "website"}, headers=ws.headers()
    )
    _problem(r, 409, "lead_source_name_taken")
    for bad in (
        {"name": "x", "kind": "fax"},
        {"name": "x", "kind": "website", "auth_mode": "none"},
        {"name": "x", "kind": "website", "field_map": {"nonsense": "a"}},
        {"name": "", "kind": "website"},
    ):
        _problem(await client.post(SOURCES, json=bad, headers=ws.headers()), 422)


async def test_archived_sources_are_hidden_unless_asked_by_an_admin(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    source = await _source(client, ws)
    await client.delete(f"{SOURCES}/{source['id']}", headers=ws.headers())
    live = await client.get(SOURCES, headers=ws.headers())
    assert source["id"] not in {s["id"] for s in live.json()["items"]}
    every = await client.get(SOURCES, params={"include_archived": True}, headers=ws.headers())
    assert source["id"] in {s["id"] for s in every.json()["items"]}
    # Archived: read-only.
    r = await client.post(f"{SOURCES}/{source['id']}/rotate-secret", headers=ws.headers())
    _problem(r, 409, "subject_archived")


# ---------------------------------------------------------------- review round


async def test_ac1_a_lead_whose_only_value_is_an_invalid_email_is_a_400(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    source = await _source(client, ws)
    _problem(await _post_lead(client, source, {"email": "not-an-email"}), 400, "lead_empty")
    _problem(
        await _post_lead(client, source, {"email": "not-an-email", "name": "Only A Name"}),
        400,
        "lead_empty",
    )
    assert await _lead_enquiries(client, ws) == []
    events = await _rows(ws, "SELECT count(*) FROM domain_events WHERE type = 'lead.received'")
    assert events[0][0] == 0


async def test_ac2_a_non_ascii_signature_header_is_a_401(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    source = await _source(client, ws)
    body = json.dumps(LEAD).encode()
    r = await client.post(
        f"{API}{source['intake_path']}",
        content=body,
        headers=[
            (b"Content-Type", b"application/json"),
            (b"X-EximFlow-Signature", b"sha256=\xe9" + b"0" * 63),
        ],
    )
    _problem(r, 401, "lead_signature_invalid")
    assert await _lead_enquiries(client, ws) == []


async def test_ac5_a_reference_without_a_source_is_a_duplicate_of_the_same_reference(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await _source(client, ws, name="TradeIndia", kind="marketplace", auth_mode="token")
    data = _csv(
        [
            HEADER,
            ["", "TI-7", "Ana Synthetic", "", "ana@spice.example", "", "", "Turmeric", "", ""],
            ["", "TI-7", "Ana Again", "", "", "+34 600 000 001", "", "", "", ""],
            ["TradeIndia", "TI-7", "Ana Sourced", "", "", "+34 600 000 002", "", "", "", ""],
        ]
    )  # fmt: skip
    _, rows = await _import(client, ws, data)
    assert {n: rows[n]["status"] for n in rows} == {2: "created", 3: "duplicate", 4: "created"}
    assert rows[3]["entity_id"] == rows[2]["entity_id"]
    assert "Same lead reference" in (rows[3]["duplicate_reason"] or "")
    # The same file again: every referenced row is now a duplicate of what it made.
    _, again = await _import(client, ws, data)
    assert {n: again[n]["status"] for n in again} == {2: "duplicate", 3: "duplicate",
                                                      4: "duplicate"}  # fmt: skip
    assert again[4]["entity_id"] == rows[4]["entity_id"]


async def test_only_a_marketplace_source_names_a_marketplace(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await client.post(
        SOURCES,
        json={"name": "Site", "kind": "website", "marketplace": "indiamart"},
        headers=ws.headers(),
    )
    _problem(r, 422, "lead_marketplace_kind")
    market = await _source(client, ws, name="IndiaMART", kind="marketplace",
                           marketplace="indiamart")  # fmt: skip
    url = f"{SOURCES}/{market['id']}"
    current = {**ws.headers(), "If-Match": f'W/"{market["version"]}"'}
    both = {"kind": "other", "marketplace": "tradeindia"}
    _problem(await client.patch(url, json=both, headers=current), 422, "lead_marketplace_kind")
    r = await client.patch(url, json={"kind": "website"}, headers=current)
    assert r.status_code == 200, r.text
    assert r.json()["kind"] == "website"
    assert r.json()["marketplace"] is None


async def test_reads_carrying_the_intake_token_are_not_cached(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    source = await _source(client, ws)
    got = await client.get(f"{SOURCES}/{source['id']}", headers=ws.headers())
    listed = await client.get(SOURCES, headers=ws.headers())
    assert got.headers["Cache-Control"] == "no-store"
    assert listed.headers["Cache-Control"] == "no-store"
