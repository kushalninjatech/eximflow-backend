"""Certificates of origin on a shipment, end to end (#317, ADR 0359; DOC-14).

Synthetic parties, products and shipments only. Forms a pack "lists" here are test doubles
registered for the run (no country's real forms are written anywhere in the core).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.packs import origin
from app.packs.origin import GLOBAL_PACK, OriginFormSpec, OriginKind, no_origin_forms
from app.packs.registry import get_pack
from tests.integration.conftest import Workspace
from tests.integration.documents.conftest import uploaded
from tests.integration.masters.support import API, dubai_entity, member_headers

SHIPMENTS = "/api/v1/shipments"
TABLES = ("origin_certificates", "origin_certificate_lines")


@pytest.fixture(autouse=True)
def _no_pack_lists_forms(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every pack lists no forms (the `_global` default) unless a test registers a synthetic
    provider: these tests use synthetic form codes, and country packs register their real forms
    as E07 lands them."""
    monkeypatch.setattr(origin, "_PROVIDERS", {GLOBAL_PACK: no_origin_forms})


@dataclass(frozen=True)
class World:
    shipment: dict[str, Any]
    lines: list[dict[str, Any]]
    certifier: str
    customer: str
    product: dict[str, Any]

    @property
    def sid(self) -> str:
        return str(self.shipment["id"])

    @property
    def url(self) -> str:
        return f"{SHIPMENTS}/{self.sid}/origin-certificates"


async def _post(
    client: httpx.AsyncClient, ws: Workspace, url: str, body: dict[str, Any]
) -> dict[str, Any]:
    r = await client.post(url, json=body, headers=ws.headers())
    assert r.status_code == 201, r.text
    return dict(r.json())


async def _party(
    client: httpx.AsyncClient, ws: Workspace, name: str, roles: list[str], country: str
) -> str:
    body = {"legal_name": name, "roles": roles, "country": country}
    return str((await _post(client, ws, "/api/v1/parties", body))["id"])


async def make_world(client: httpx.AsyncClient, ws: Workspace) -> World:
    tag = uuid.uuid4().hex[:6]
    customer = await _party(client, ws, f"Synthetic Buyer LLC {tag}", ["customer"], "AE")
    certifier = await _party(
        client, ws, f"Synthetic Chamber of Commerce {tag}", ["certifying_body"], "IN"
    )
    product = await _post(
        client,
        ws,
        "/api/v1/products",
        {
            "sku": f"SYN-{tag}",
            "name": "Synthetic cotton towels",
            "unit": "PCE",
            "hs_code": "630260",
            "origin_country": "IN",
        },
    )
    shipment = await _post(
        client,
        ws,
        SHIPMENTS,
        {
            "customer_id": customer,
            "origin_country": "IN",
            "destination_country": "AE",
            "pol": "INNSA",
            "pod": "AEJEA",
            "incoterm": "FOB",
            "incoterm_place": "Nhava Sheva",
            "payment_method": "advance",
        },
    )
    sid = shipment["id"]
    first = await _post(
        client,
        ws,
        f"{SHIPMENTS}/{sid}/lines",
        {
            "description": "Cotton towels, 500 gsm",
            "hs_code": "6302.60",
            "quantity": "1000",
            "quantity_unit": "PCE",
            "origin_country": "IN",
        },
    )
    second = await _post(
        client,
        ws,
        f"{SHIPMENTS}/{sid}/lines",
        {
            "product_id": product["id"],
            "description": "Cotton bath mats",
            "hs_code": "5702.99",
            "quantity": "200",
            "quantity_unit": "PCE",
        },
    )
    return World(shipment, [first, second], certifier, customer, product)


def body(w: World, **overrides: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "kind": "non_preferential",
        "form_code": "chamber_coo",
        "form_name": "Certificate of Origin (chamber of commerce)",
        "issuing_body_party_id": w.certifier,
        "exporting_country": "IN",
        "importing_country": "AE",
        "lines": [{"shipment_line_id": line["id"]} for line in w.lines],
    }
    out.update(overrides)
    return out


def preferential(w: World, **overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "kind": "preferential",
        "form_code": "SYN-PREF",
        "form_name": "Synthetic preferential certificate",
        "agreement_code": "SYN-FTA",
        "lines": [{"shipment_line_id": line["id"], "origin_criterion": "WO"} for line in w.lines],
    }
    data.update(overrides)
    return body(w, **data)


def etag(version: int) -> dict[str, str]:
    return {"If-Match": f'W/"{version}"'}


async def create(
    client: httpx.AsyncClient, ws: Workspace, w: World, data: dict[str, Any] | None = None
) -> dict[str, Any]:
    return await _post(client, ws, w.url, data or body(w))


async def move(
    client: httpx.AsyncClient,
    ws: Workspace,
    w: World,
    cert: dict[str, Any],
    payload: dict[str, Any],
    code: int = 200,
) -> dict[str, Any]:
    r = await client.post(
        f"{w.url}/{cert['id']}/transitions",
        json=payload,
        headers={**ws.headers(), **etag(cert["version"])},
    )
    assert r.status_code == code, r.text
    return dict(r.json())


def error_code(r: httpx.Response) -> str | None:
    details = r.json().get("details") or {}
    return details.get("code")


def expect(r: httpx.Response, status: int, code: str) -> None:
    assert r.status_code == status, r.text
    assert error_code(r) == code, r.text


# ---------------------------------------------------------------- AC1


async def test_ac1_create_defaults(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await make_world(client, ws)
    r = await client.post(w.url, json=body(w), headers=ws.headers())
    assert r.status_code == 201, r.text
    assert r.headers["ETag"] == 'W/"1"'
    cert = r.json()
    assert cert["status"] == "draft"
    assert cert["kind"] == "non_preferential"
    assert cert["issuing_body_party_id"] == w.certifier
    assert cert["issuing_body_name"].startswith("Synthetic Chamber of Commerce")
    assert (cert["exporting_country"], cert["importing_country"]) == ("IN", "AE")
    assert cert["agreement_code"] is None
    assert cert["certificate_no"] is None
    lines = cert["lines"]
    assert [x["line_no"] for x in lines] == [w.lines[0]["line_no"], w.lines[1]["line_no"]]
    assert lines[0]["description"] == "Cotton towels, 500 gsm"
    assert lines[0]["hs_code"] == w.lines[0]["hs_code"]
    assert lines[1]["description"] == "Cotton bath mats"
    assert lines[1]["hs_code"] == w.lines[1]["hs_code"]
    # Origin from the line, then from its product.
    assert [x["origin_country"] for x in lines] == ["IN", "IN"]
    assert all(x["origin_criterion"] is None for x in lines)

    listed = await client.get(w.url, headers=ws.headers())
    assert listed.status_code == 200
    assert [c["id"] for c in listed.json()] == [cert["id"]]


async def test_ac1_countries_default_from_the_shipment(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await make_world(client, ws)
    data = body(w)
    del data["exporting_country"], data["importing_country"]
    data["lines"] = [{"shipment_line_id": w.lines[0]["id"], "origin_country": "bd"}]
    cert = await create(client, ws, w, data)
    assert (cert["exporting_country"], cert["importing_country"]) == ("IN", "AE")
    assert cert["lines"][0]["origin_country"] == "BD"  # stated by the person, upper-cased


async def test_ac1_create_is_audited_with_an_event(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await make_world(client, ws)
    cert = await create(client, ws, w)
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        events = (
            await s.execute(
                text(
                    "SELECT type, payload->>'certificate_id' FROM domain_events "
                    "WHERE subject_id = :sid AND type LIKE 'origin_certificate.%'"
                ),
                {"sid": w.sid},
            )
        ).all()
        audits = (
            await s.execute(
                text("SELECT summary FROM audit_log WHERE subject_id = :sid AND action = 'create'"),
                {"sid": w.sid},
            )
        ).all()
    assert ("origin_certificate.created", cert["id"]) in [tuple(e) for e in events]
    assert any("chamber_coo" in (a[0] or "") for a in audits)


# ---------------------------------------------------------------- AC2


async def test_ac2_validation(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await make_world(client, ws)
    other = await make_world(client, ws)
    buyer_only = w.customer

    cases: list[tuple[dict[str, Any], str]] = [
        (preferential(w, agreement_code=None), "agreement_required"),
        (
            body(
                w,
                lines=[{"shipment_line_id": w.lines[0]["id"], "origin_criterion": "WO"}],
            ),
            "criterion_on_non_preferential",
        ),
        (
            body(w, lines=[{"shipment_line_id": other.lines[0]["id"]}]),
            "certificate_line_foreign",
        ),
        (
            body(w, lines=[{"shipment_line_id": str(uuid.uuid4())}]),
            "certificate_line_foreign",
        ),
        (body(w, issuing_body_party_id=buyer_only), "issuing_body_invalid"),
        (body(w, issuing_body_party_id=str(uuid.uuid4())), "issuing_body_invalid"),
        (body(w, agreement_code="SYN-FTA"), "agreement_on_non_preferential"),
    ]
    for data, code in cases:
        r = await client.post(w.url, json=data, headers=ws.headers())
        assert r.status_code == 422, (code, r.text)
        assert error_code(r) == code, r.text
    # Nothing was recorded by the refused requests.
    assert (await client.get(w.url, headers=ws.headers())).json() == []


async def test_ac2_an_empty_form_name_or_no_lines_is_refused(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await make_world(client, ws)
    for data in (
        body(w, form_name="  "),
        body(w, lines=[]),
        body(w, lines=[{"shipment_line_id": w.lines[0]["id"]}] * 2),
    ):
        r = await client.post(w.url, json=data, headers=ws.headers())
        assert r.status_code == 422, r.text


async def test_ac2_a_line_without_any_origin_is_refused(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await make_world(client, ws)
    bare = await _post(
        client,
        ws,
        f"{SHIPMENTS}/{w.sid}/lines",
        {"description": "Unknown origin", "quantity": "1", "quantity_unit": "PCE"},
    )
    r = await client.post(
        w.url, json=body(w, lines=[{"shipment_line_id": bare["id"]}]), headers=ws.headers()
    )
    assert r.status_code == 422
    assert error_code(r) == "origin_country_required"


# ---------------------------------------------------------------- AC3


async def test_ac3_transitions_and_lock(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await make_world(client, ws)
    cert = await create(client, ws, w, preferential(w))

    # A draft can't be issued straight away.
    r = await client.post(
        f"{w.url}/{cert['id']}/transitions",
        json={"to": "issued", "certificate_no": "SYN-1", "issued_on": "2026-12-03"},
        headers={**ws.headers(), **etag(cert["version"])},
    )
    expect(r, 409, "certificate_transition_invalid")

    # Applied stamps the date and reference.
    applied = await move(
        client,
        ws,
        w,
        cert,
        {"to": "applied", "applied_on": "2026-12-01", "application_ref": "APP-SYN-7"},
    )
    assert applied["status"] == "applied"
    assert (applied["applied_on"], applied["application_ref"]) == ("2026-12-01", "APP-SYN-7")
    assert applied["version"] == cert["version"] + 1

    # Lines and form are draft-only.
    r = await client.patch(
        f"{w.url}/{cert['id']}",
        json={"form_name": "Changed"},
        headers={**ws.headers(), **etag(applied["version"])},
    )
    expect(r, 409, "certificate_not_draft")

    # Issued needs a number and a date.
    for missing in (
        {"to": "issued", "issued_on": "2026-12-03"},
        {"to": "issued", "certificate_no": "SYN-1"},
    ):
        r = await client.post(
            f"{w.url}/{cert['id']}/transitions",
            json=missing,
            headers={**ws.headers(), **etag(applied["version"])},
        )
        assert r.status_code == 422, r.text
    r = await client.post(
        f"{w.url}/{cert['id']}/transitions",
        json={"to": "issued", "certificate_no": "SYN-1", "issued_on": "2026-11-30"},
        headers={**ws.headers(), **etag(applied["version"])},
    )
    expect(r, 422, "issued_before_applied")

    issued = await move(
        client,
        ws,
        w,
        applied,
        {"to": "issued", "certificate_no": "SYN-CERT-0001", "issued_on": "2026-12-03"},
    )
    assert issued["status"] == "issued"
    assert (issued["certificate_no"], issued["issued_on"]) == ("SYN-CERT-0001", "2026-12-03")

    # Issued locks lines and form, even with a stale ETag (status before version).
    for patch in (
        {"lines": [{"shipment_line_id": w.lines[0]["id"], "origin_criterion": "PE"}]},
        {"form_code": "OTHER"},
    ):
        for version in (issued["version"], applied["version"]):
            r = await client.patch(
                f"{w.url}/{cert['id']}",
                json=patch,
                headers={**ws.headers(), **etag(version)},
            )
            assert r.status_code == 409, r.text
            assert error_code(r) == "certificate_issued_locked"
    # Issued is final: no cancel, no reject.
    for payload in ({"to": "cancelled", "reason": "x"}, {"to": "rejected", "reason": "x"}):
        r = await client.post(
            f"{w.url}/{cert['id']}/transitions",
            json=payload,
            headers={**ws.headers(), **etag(issued["version"])},
        )
        expect(r, 409, "certificate_transition_invalid")
    # The worksheet reference (E06) may still be filled in.
    r = await client.patch(
        f"{w.url}/{cert['id']}",
        json={"worksheet_ref": "FTA-WS-SYN-1"},
        headers={**ws.headers(), **etag(issued["version"])},
    )
    assert r.status_code == 200, r.text
    assert r.json()["worksheet_ref"] == "FTA-WS-SYN-1"


async def test_ac3_reject_and_cancel_need_a_reason(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await make_world(client, ws)
    cert = await create(client, ws, w)
    applied = await move(client, ws, w, cert, {"to": "applied", "applied_on": "2026-12-01"})
    for payload in ({"to": "rejected"}, {"to": "rejected", "reason": " "}, {"to": "cancelled"}):
        r = await client.post(
            f"{w.url}/{cert['id']}/transitions",
            json=payload,
            headers={**ws.headers(), **etag(applied["version"])},
        )
        assert r.status_code == 422, r.text
    rejected = await move(
        client, ws, w, applied, {"to": "rejected", "reason": "Invoice value missing"}
    )
    assert (rejected["status"], rejected["reason"]) == ("rejected", "Invoice value missing")
    # Rejected can't be re-applied, only cancelled.
    r = await client.post(
        f"{w.url}/{cert['id']}/transitions",
        json={"to": "applied", "applied_on": "2026-12-02"},
        headers={**ws.headers(), **etag(rejected["version"])},
    )
    expect(r, 409, "certificate_transition_invalid")
    cancelled = await move(
        client, ws, w, rejected, {"to": "cancelled", "reason": "Applying again on a new form"}
    )
    assert cancelled["status"] == "cancelled"
    r = await client.patch(
        f"{w.url}/{cert['id']}",
        json={"worksheet_ref": "WS-1"},
        headers={**ws.headers(), **etag(cancelled["version"])},
    )
    expect(r, 409, "certificate_cancelled")

    # A draft can be cancelled directly.
    draft = await create(client, ws, w)
    gone = await move(client, ws, w, draft, {"to": "cancelled", "reason": "Not needed"})
    assert gone["status"] == "cancelled"


async def test_ac3_a_draft_edit_replaces_lines_and_revalidates(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await make_world(client, ws)
    cert = await create(client, ws, w)
    r = await client.patch(
        f"{w.url}/{cert['id']}",
        json={
            "kind": "preferential",
            "agreement_code": "SYN-FTA",
            "lines": [{"shipment_line_id": w.lines[1]["id"], "origin_criterion": "PSR"}],
        },
        headers={**ws.headers(), **etag(cert["version"])},
    )
    assert r.status_code == 200, r.text
    edited = r.json()
    assert r.headers["ETag"] == f'W/"{edited["version"]}"'
    assert edited["version"] == cert["version"] + 1
    assert edited["kind"] == "preferential"
    assert [(x["shipment_line_id"], x["origin_criterion"]) for x in edited["lines"]] == [
        (w.lines[1]["id"], "PSR")
    ]
    # Back to non-preferential while lines still carry a criterion: refused.
    r = await client.patch(
        f"{w.url}/{cert['id']}",
        json={"kind": "non_preferential", "agreement_code": None},
        headers={**ws.headers(), **etag(edited["version"])},
    )
    expect(r, 422, "criterion_on_non_preferential")
    # A required field can't be cleared.
    r = await client.patch(
        f"{w.url}/{cert['id']}",
        json={"form_code": None},
        headers={**ws.headers(), **etag(edited["version"])},
    )
    expect(r, 422, "field_required")
    # Sending the same values changes nothing.
    r = await client.patch(
        f"{w.url}/{cert['id']}",
        json={"form_code": edited["form_code"]},
        headers={**ws.headers(), **etag(edited["version"])},
    )
    assert r.status_code == 200
    assert r.json()["version"] == edited["version"]


# ---------------------------------------------------------------- AC4


async def requirement(
    client: httpx.AsyncClient, ws: Workspace, sid: str, code: str
) -> dict[str, Any] | None:
    r = await client.get(f"{SHIPMENTS}/{sid}/requirements", headers=ws.headers())
    assert r.status_code == 200, r.text
    return next((d for d in r.json()["documents"] if d["document_type_code"] == code), None)


async def ensure_requirement(
    client: httpx.AsyncClient, ws: Workspace, w: World, code: str
) -> dict[str, Any]:
    row = await requirement(client, ws, w.sid, code)
    if row is None:
        shipment = (await client.get(f"{SHIPMENTS}/{w.sid}", headers=ws.headers())).json()
        r = await client.post(
            f"{SHIPMENTS}/{w.sid}/requirements",
            json={"document_type_code": code, "needed_by_stage": "docs"},
            headers={**ws.headers(), **etag(shipment["version"])},
        )
        assert r.status_code == 201, r.text
        row = await requirement(client, ws, w.sid, code)
    assert row is not None
    return row


async def test_ac4_requirement_satisfied(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await make_world(client, ws)
    before = await ensure_requirement(client, ws, w, "COO")
    assert before["status"] != "approved"
    doc = await uploaded(client, ws, document_type_code="COO_CERT", shipment_id=w.sid)
    cert = await create(client, ws, w)
    applied = await move(client, ws, w, cert, {"to": "applied", "applied_on": "2026-12-01"})
    assert (await requirement(client, ws, w.sid, "COO") or {})["status"] == before["status"]
    await move(
        client,
        ws,
        w,
        applied,
        {
            "to": "issued",
            "certificate_no": "SYN-COO-42",
            "issued_on": "2026-12-02",
            "issued_document_id": doc["id"],
        },
    )
    after = await requirement(client, ws, w.sid, "COO")
    assert after is not None
    assert after["status"] == "approved"
    assert after["current_document_id"] == doc["id"]


async def test_ac4_only_the_certificates_own_shipment_is_satisfied(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    a = await make_world(client, ws)
    b = await make_world(client, ws)
    await ensure_requirement(client, ws, a, "COO")
    b_before = await ensure_requirement(client, ws, b, "COO")
    assert b_before["status"] != "approved"
    cert = await create(client, ws, a)
    applied = await move(client, ws, a, cert, {"to": "applied", "applied_on": "2026-12-01"})
    await move(
        client,
        ws,
        a,
        applied,
        {"to": "issued", "certificate_no": "SYN-COO-A", "issued_on": "2026-12-02"},
    )
    assert (await requirement(client, ws, a.sid, "COO") or {})["status"] == "approved"
    b_after = await requirement(client, ws, b.sid, "COO")
    assert b_after is not None
    assert b_after["status"] == b_before["status"]
    assert b_after["current_document_id"] == b_before["current_document_id"]


async def test_ac4_a_preferential_certificate_also_satisfies_the_preferential_requirement(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await make_world(client, ws)
    await ensure_requirement(client, ws, w, "COO_PREF")
    cert = await create(client, ws, w, preferential(w))
    applied = await move(client, ws, w, cert, {"to": "applied", "applied_on": "2026-12-01"})
    await move(
        client,
        ws,
        w,
        applied,
        {"to": "issued", "certificate_no": "SYN-P-1", "issued_on": date(2026, 12, 2).isoformat()},
    )
    row = await requirement(client, ws, w.sid, "COO_PREF")
    assert row is not None
    assert row["status"] == "approved"


async def test_ac4_the_issued_document_must_be_an_issued_certificate(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await make_world(client, ws)
    other = await make_world(client, ws)
    wrong_type = await uploaded(client, ws, document_type_code="CI", shipment_id=w.sid)
    other_shipment = await uploaded(
        client, ws, document_type_code="COO_CERT", shipment_id=other.sid
    )
    cert = await create(client, ws, w)
    applied = await move(client, ws, w, cert, {"to": "applied", "applied_on": "2026-12-01"})
    no_shipment = await uploaded(client, ws, document_type_code="COO_CERT")
    for document_id in (
        wrong_type["id"],
        other_shipment["id"],
        no_shipment["id"],
        str(uuid.uuid4()),
    ):
        r = await client.post(
            f"{w.url}/{cert['id']}/transitions",
            json={
                "to": "issued",
                "certificate_no": "SYN-1",
                "issued_on": "2026-12-02",
                "issued_document_id": document_id,
            },
            headers={**ws.headers(), **etag(applied["version"])},
        )
        expect(r, 422, "issued_document_invalid")


# ---------------------------------------------------------------- AC5


SYN_FORMS = (
    OriginFormSpec(
        code="SYN-NP",
        name="Synthetic non-preferential form",
        kind=OriginKind.NON_PREFERENTIAL,
        agreement_code=None,
        issuing_body_kind="chamber of commerce",
        verified=False,
    ),
    OriginFormSpec(
        code="SYN-PREF",
        name="Synthetic preferential form",
        kind=OriginKind.PREFERENTIAL,
        agreement_code="SYN-FTA",
        issuing_body_kind="customs authority",
        verified=False,
    ),
)


def _synthetic_provider(destination_iso2: str) -> tuple[OriginFormSpec, ...]:
    return SYN_FORMS if destination_iso2 == "AE" else ()


async def test_ac5_forms_from_pack(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = await make_world(client, ws)
    forms_url = f"{SHIPMENTS}/{w.sid}/origin-forms"

    # The `_global` default (and a pack that lists nothing): [] and any named form is accepted.
    r = await client.get(forms_url, headers=ws.headers())
    assert r.status_code == 200
    assert r.json() == []
    assert (await create(client, ws, w))["form_code"] == "chamber_coo"

    monkeypatch.setitem(origin._PROVIDERS, get_pack("IN").code, _synthetic_provider)
    listed = (await client.get(forms_url, headers=ws.headers())).json()
    codes = {f["code"] for f in listed}
    assert {"SYN-NP", "SYN-PREF"} <= codes
    pref = next(f for f in listed if f["code"] == "SYN-PREF")
    assert pref == {
        "code": "SYN-PREF",
        "name": "Synthetic preferential form",
        "kind": "preferential",
        "agreement_code": "SYN-FTA",
        "issuing_body_kind": "customs authority",
        "verified": False,
        "criteria": [],
        "self_certified": False,
    }
    # Another destination: the pack lists nothing for it.
    other = await client.get(forms_url, params={"importing_country": "DE"}, headers=ws.headers())
    assert other.json() == []

    r = await client.post(w.url, json=body(w), headers=ws.headers())
    expect(r, 422, "form_unknown")
    # The right code but the wrong kind is not one of the listed forms either.
    r = await client.post(w.url, json=body(w, form_code="SYN-PREF"), headers=ws.headers())
    expect(r, 422, "form_unknown")
    assert (await create(client, ws, w, body(w, form_code="SYN-NP")))["form_code"] == "SYN-NP"
    # A listed form is stored as the pack lists it, whatever case and name were typed.
    typed = await create(client, ws, w, body(w, form_code="syn-np", form_name="Our words"))
    assert (typed["form_code"], typed["form_name"]) == (
        "SYN-NP",
        "Synthetic non-preferential form",
    )
    assert (await create(client, ws, w, preferential(w)))["form_code"] == "SYN-PREF"
    # To a destination the pack lists nothing for, any named form goes.
    loose = await create(client, ws, w, body(w, importing_country="DE"))
    assert loose["importing_country"] == "DE"


# ---------------------------------------------------------------- AC7


async def test_ac7_concurrency_tenant_permissions(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    w = await make_world(client, ws)

    # Idempotency-Key: a retried create returns the first certificate.
    headers = {**ws.headers(), "Idempotency-Key": f"coo-{uuid.uuid4().hex}"}
    first = await client.post(w.url, json=body(w), headers=headers)
    again = await client.post(w.url, json=body(w), headers=headers)
    assert first.status_code == again.status_code == 201
    assert first.json()["id"] == again.json()["id"]
    assert len((await client.get(w.url, headers=ws.headers())).json()) == 1
    cert = first.json()
    item = f"{w.url}/{cert['id']}"

    # If-Match: required (428) and checked (412) on PATCH and transitions.
    r = await client.patch(item, json={"worksheet_ref": "WS"}, headers=ws.headers())
    assert r.status_code == 428
    r = await client.post(
        f"{item}/transitions",
        json={"to": "applied", "applied_on": "2026-12-01"},
        headers=ws.headers(),
    )
    assert r.status_code == 428
    r = await client.patch(
        item, json={"worksheet_ref": "WS"}, headers={**ws.headers(), **etag(cert["version"] + 5)}
    )
    assert r.status_code == 412
    r = await client.post(
        f"{item}/transitions",
        json={"to": "applied", "applied_on": "2026-12-01"},
        headers={**ws.headers(), **etag(cert["version"] + 5)},
    )
    assert r.status_code == 412

    # A viewer reads but can't write; operations can write.
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.get(w.url, headers=viewer)).status_code == 200
    assert (
        await client.get(f"{SHIPMENTS}/{w.sid}/origin-forms", headers=viewer)
    ).status_code == 200
    assert (await client.post(w.url, json=body(w), headers=viewer)).status_code == 403
    r = await client.patch(
        item, json={"worksheet_ref": "WS"}, headers={**viewer, **etag(cert["version"])}
    )
    assert r.status_code == 403
    r = await client.post(
        f"{item}/transitions",
        json={"to": "cancelled", "reason": "x"},
        headers={**viewer, **etag(cert["version"])},
    )
    assert r.status_code == 403
    ops = await ws.add_member(Role.OPERATIONS)
    r = await client.patch(
        item, json={"worksheet_ref": "WS-OPS"}, headers={**ops, **etag(cert["version"])}
    )
    assert r.status_code == 200, r.text

    # Another workspace: 404 everywhere, and it can't use our lines.
    theirs = other_ws.headers()
    assert (await client.get(w.url, headers=theirs)).status_code == 404
    assert (
        await client.get(f"{SHIPMENTS}/{w.sid}/origin-forms", headers=theirs)
    ).status_code == 404
    assert (await client.post(w.url, json=body(w), headers=theirs)).status_code == 404
    r = await client.patch(
        item, json={"worksheet_ref": "X"}, headers={**theirs, **etag(cert["version"] + 1)}
    )
    assert r.status_code == 404
    r = await client.post(
        f"{item}/transitions",
        json={"to": "cancelled", "reason": "x"},
        headers={**theirs, **etag(cert["version"] + 1)},
    )
    assert r.status_code == 404
    w2 = await make_world(client, other_ws)
    r = await client.post(
        w2.url,
        json={**body(w2), "lines": [{"shipment_line_id": w.lines[0]["id"]}]},
        headers=theirs,
    )
    expect(r, 422, "certificate_line_foreign")
    # A certificate id under another of our shipments is not found.
    w3 = await make_world(client, ws)
    r = await client.patch(
        f"{w3.url}/{cert['id']}",
        json={"worksheet_ref": "X"},
        headers={**ws.headers(), **etag(cert["version"] + 1)},
    )
    assert r.status_code == 404

    # RLS on both tables: the other tenant sees, changes and deletes nothing.
    mine = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    other = TenantContext(tenant_id=other_ws.tenant_id, actor_type=ActorType.SYSTEM)
    for table in TABLES:
        async with tenant_session(mine, ws.sessions) as s:
            assert (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() > 0
            row = (
                await s.execute(text(f"SELECT row_to_json(t)::text FROM {table} t LIMIT 1"))
            ).scalar_one()
        async with tenant_session(other, other_ws.sessions) as s:
            # other_ws has its own certificate's rows only if it created one; it made none.
            assert (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0
            updated = await s.execute(text(f"UPDATE {table} SET tenant_id = tenant_id"))
            assert updated.rowcount == 0  # type: ignore[attr-defined]
            deleted = await s.execute(text(f"DELETE FROM {table}"))
            assert deleted.rowcount == 0  # type: ignore[attr-defined]
        with pytest.raises(DBAPIError, match="row-level security"):
            async with tenant_session(other, other_ws.sessions) as s:
                await s.execute(
                    text(
                        f"INSERT INTO {table} SELECT * FROM json_populate_record("
                        f"NULL::{table}, CAST(:row AS json))"
                    ),
                    {"row": row},
                )


async def test_ac7_a_member_limited_to_another_entity_sees_nothing(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """Certificates follow their shipment's legal entity (ADR 0130)."""
    w = await make_world(client, ws)
    await create(client, ws, w)
    dxb = await dubai_entity(client, ws)
    ops, member_id = await member_headers(client, ws, Role.OPERATIONS)
    r = await client.put(
        f"{API}/workspace/members/{member_id}/entities",
        json={"entity_ids": [dxb["id"]]},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    assert (await client.get(w.url, headers=ops)).status_code == 404
    assert (await client.post(w.url, json=body(w), headers=ops)).status_code == 404
