"""Finalising (and creating as issued) checks the invoice's tax treatment end to end (#60, ADR 0281
amendment): seller registrations live on the issue date, the buyer's tax ids, every problem in one
422, `to_verify` rules flagged, the snapshot on success (with the e-invoice reference it requires
when the entity is in scope; a missing reference never refuses), proformas never refused, and
packs or supplies that state nothing. All data is synthetic."""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core import clock
from app.core.constants import TradeDirection
from app.db.session import tenant_session
from app.packs.base import CountryPack
from app.packs.facts import Destination, FactStatus, TaxEffect, TaxTreatment, verified
from app.packs.registry import EU_MEMBER_STATES, get_pack
from app.services.invoice_tax.selection import tax_treatments_in_force
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.masters.support import default_entity, dubai_entity
from tests.integration.payments.money_support import ctx, get, rows
from tests.integration.payments.support import (
    API,
    INVOICES,
    NOW,
    customer,
    if_match,
    ok,
    post,
    sales_order,
)
from tests.packs.no_pack import pack_without_treatments

CODE = "invoice_tax_requirements_unmet"
LUT_NUMBER = "AD2703190001234"
# Synthetic, check-digit valid French VAT number (ticket §7); the same SIREN with a wrong key.
FR_VAT = "FR40303265045"
FR_VAT_BAD_KEY = "FR99303265045"
IRN = "c0ffee00" * 8  # 64 hex characters, as the IRP returns
TODAY = NOW.date()
VERIFIED = {"fact_status": "verified", "verify": None}


def _irn_required() -> dict[str, Any]:
    """The snapshot's `e_invoice` for an IN invoice in scope of IRN (label from the pack)."""
    scheme = get_pack("IN").e_invoice_scheme("IRN", TODAY)
    label = (scheme.reference_label if scheme is not None else None) or "IRN"
    return {"scheme": "IRN", "label": label, "required": True}


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


# ---------------------------------------------------------------- helpers


async def _buyer(
    client: httpx.AsyncClient,
    ws: Workspace,
    country: str,
    tax_ids: list[dict[str, str]] | None = None,
) -> str:
    if not tax_ids:
        return await customer(client, ws, country=country)
    body = {
        "legal_name": f"Synthetic Buyer {uuid.uuid4().hex[:6]}",
        "roles": ["customer"],
        "country": country,
        "payment_terms_days": 30,
        "tax_ids": tax_ids,
    }
    return str((await post(client, f"{API}/parties", body, ws.headers()))["id"])


async def _create(
    client: httpx.AsyncClient,
    ws: Workspace,
    *,
    country: str = "DE",
    currency: str = "USD",
    tax_ids: list[dict[str, str]] | None = None,
    **kw: Any,
) -> httpx.Response:
    """POST /invoices from a fresh order; the response as it came (201 or a refusal)."""
    buyer = await _buyer(client, ws, country, tax_ids)
    so = await sales_order(client, ws, buyer, currency=currency)
    return await client.post(
        INVOICES, json={"sales_order_id": so["id"], **kw}, headers=ws.headers()
    )


async def _draft(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> dict[str, Any]:
    return ok(await _create(client, ws, draft=True, **kw), 201)


async def _finalize(
    client: httpx.AsyncClient,
    ws: Workspace,
    draft: dict[str, Any],
    body: dict[str, Any] | None = None,
) -> httpx.Response:
    return await client.post(
        f"{INVOICES}/{draft['id']}/finalize",
        json=body or {},
        headers=if_match(ws.headers(), draft["version"]),
    )


def _problems(r: httpx.Response) -> list[dict[str, Any]]:
    assert r.status_code == 422, r.text
    body = r.json()
    assert body["details"]["code"] == CODE
    assert body["detail"]
    problems: list[dict[str, Any]] = body["details"]["problems"]
    return problems


async def _lut(
    client: httpx.AsyncClient, ws: Workspace, number: str = LUT_NUMBER, **dates: str
) -> dict[str, Any]:
    body: dict[str, Any] = {"type_code": "LUT", "number": number, "valid_to": "2027-03-31"}
    body.update(dates)
    return await post(client, f"{API}/registrations", body, ws.headers())


async def _scope(
    client: httpx.AsyncClient, ws: Workspace, scheme: str, *, in_scope: bool, since: str | None
) -> None:
    entity = await default_entity(client, ws)
    r = await client.put(
        f"{API}/entities/{entity['id']}/e-invoicing/{scheme}",
        json={"in_scope": in_scope, "since": since, "basis": "Synthetic turnover answer"},
        headers=ws.headers(),
    )
    ok(r)


async def _stored_snapshot(ws: Workspace, invoice_id: str) -> dict[str, Any] | None:
    [(snap,)] = await rows(ws, "SELECT tax_treatment FROM invoices WHERE id = :id", id=invoice_id)
    return dict(snap) if snap is not None else None


async def _de_workspace(make_workspace: WorkspaceFactory) -> Workspace:
    return await make_workspace(country="DE", currency="EUR", fiscal_year_start_month=1)


# ---------------------------------------------------------------- AC1: IN export under LUT


async def test_ac1_no_lut_refuses_then_a_live_lut_issues_with_the_snapshot(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    draft = await _draft(client, ws)
    assert draft["tax_treatment_code"] == "EXPORT_LUT"
    refused = await _finalize(client, ws, draft)
    assert _problems(refused) == [
        {"kind": "registration_missing", "registration": "LUT", **VERIFIED}
    ]
    still = await get(client, f"{INVOICES}/{draft['id']}", ws.headers())
    assert (still["status"], still["ref"], still["version"]) == ("draft", None, draft["version"])
    assert still["tax_treatment"] is None

    await _lut(client, ws)
    issued = ok(await _finalize(client, ws, draft))
    assert issued["status"] == "open"
    assert issued["ref"]
    snap = issued["tax_treatment"]
    lut = get_pack("IN").tax_treatment("EXPORT_LUT")
    assert lut is not None
    assert snap == {
        "code": "EXPORT_LUT",
        "name": lut.name,
        "effect": "zero_rated",
        "legal_basis": lut.legal_basis,
        "legend": lut.legend,
        "legend_verbatim": True,
        "status": "verified",
        "sources": list(lut.provenance.sources),
    }
    stored = await _stored_snapshot(ws, draft["id"])
    assert stored == {**snap, "taken_on": TODAY.isoformat(), "e_invoice": None}


async def test_ac1_an_archived_lut_does_not_count(client: httpx.AsyncClient, ws: Workspace) -> None:
    lut = await _lut(client, ws)
    r = await client.delete(
        f"{API}/registrations/{lut['id']}", headers=if_match(ws.headers(), lut["version"])
    )
    assert r.status_code in (200, 204), r.text
    draft = await _draft(client, ws)
    assert [p["kind"] for p in _problems(await _finalize(client, ws, draft))] == [
        "registration_missing"
    ]


async def test_ac1_another_workspaces_lut_does_not_count(
    client: httpx.AsyncClient, ws: Workspace, make_workspace: WorkspaceFactory
) -> None:
    await _lut(client, await make_workspace())
    draft = await _draft(client, ws)
    assert [p["kind"] for p in _problems(await _finalize(client, ws, draft))] == [
        "registration_missing"
    ]


async def test_ac1_another_entitys_lut_does_not_count(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """The LUT must be the invoice's legal entity's (ADR 0130), not any entity's."""
    other = await dubai_entity(
        client,
        ws,
        code="INB",
        legal_name=f"Synthetic Exports Pvt Ltd {uuid.uuid4().hex[:6]}",
        country="IN",
        base_currency="INR",
        timezone="Asia/Kolkata",
    )
    await _lut(client, ws, entity_id=other["id"])
    draft = await _draft(client, ws)
    assert [p["kind"] for p in _problems(await _finalize(client, ws, draft))] == [
        "registration_missing"
    ]


# ---------------------------------------------------------------- AC2: an expired LUT


async def test_ac2_lut_ended_before_the_issue_date_is_expired(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await _lut(client, ws, valid_from="2025-04-01", valid_to="2026-03-31")
    draft = await _draft(client, ws)
    assert _problems(await _finalize(client, ws, draft)) == [
        {
            "kind": "registration_expired",
            "registration": "LUT",
            "valid_to": "2026-03-31",
            **VERIFIED,
        }
    ]


async def test_ac2_the_check_uses_the_issue_date_given_at_finalise(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """Issued on a date inside the LUT's validity, the same LUT is live."""
    await _lut(client, ws, valid_from="2025-04-01", valid_to="2026-03-31")
    draft = await _draft(client, ws)
    issued = ok(await _finalize(client, ws, draft, {"issue_date": "2026-03-31"}))
    assert (issued["status"], issued["issue_date"]) == ("open", "2026-03-31")
    assert issued["tax_treatment"]["code"] == "EXPORT_LUT"


# ---------------------------------------------------------------- AC3: DE seller, FR buyer


async def test_ac3_intra_eu_without_buyer_vat_is_buyer_id_missing(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    de = await _de_workspace(make_workspace)
    draft = await _draft(
        client, de, country="FR", currency="EUR", tax_treatment_code="INTRA_EU_SUPPLY"
    )
    assert _problems(await _finalize(client, de, draft)) == [
        {"kind": "buyer_id_missing", "buyer_id": "VAT", **VERIFIED}
    ]


async def test_ac3_intra_eu_with_an_invalid_buyer_vat_is_buyer_id_invalid(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    """An id stored before its pack checked it (or edited around the API) is re-checked by the
    buyer's pack at finalise."""
    de = await _de_workspace(make_workspace)
    draft = await _draft(
        client,
        de,
        country="FR",
        currency="EUR",
        tax_ids=[{"type": "VAT", "value": FR_VAT}],
        tax_treatment_code="INTRA_EU_SUPPLY",
    )
    async with tenant_session(ctx(de), de.sessions) as s:
        await s.execute(
            text(
                "UPDATE parties SET tax_ids = CAST(:ids AS jsonb) "
                "WHERE id = (SELECT customer_id FROM invoices WHERE id = :id)"
            ),
            {"id": draft["id"], "ids": f'[{{"type": "VAT", "value": "{FR_VAT_BAD_KEY}"}}]'},
        )
    assert _problems(await _finalize(client, de, draft)) == [
        {"kind": "buyer_id_invalid", "buyer_id": "VAT", "value": FR_VAT_BAD_KEY, **VERIFIED}
    ]


async def test_ac3_intra_eu_with_a_valid_buyer_vat_issues(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    de = await _de_workspace(make_workspace)
    draft = await _draft(
        client, de, country="FR", currency="EUR", tax_ids=[{"type": "VAT", "value": FR_VAT}]
    )
    assert draft["tax_treatment_code"] == "INTRA_EU_SUPPLY"
    issued = ok(await _finalize(client, de, draft))
    assert issued["status"] == "open"
    assert (issued["tax_treatment"]["code"], issued["tax_treatment"]["effect"]) == (
        "INTRA_EU_SUPPLY",
        "zero_rated",
    )


async def test_a_treatment_that_applies_but_was_cleared_is_treatment_missing(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """An IN export has an applicable treatment (the default): with none on the invoice at
    finalise, a person must choose."""
    await _lut(client, ws)
    draft = await _draft(client, ws)
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE invoices SET tax_treatment_code = NULL WHERE id = :id"),
            {"id": draft["id"]},
        )
    assert _problems(await _finalize(client, ws, draft)) == [{"kind": "treatment_missing"}]


@pytest.mark.parametrize(
    ("buyer_country", "currency"), [("DE", "EUR"), ("FR", "EUR")], ids=["domestic", "union_b2c"]
)
async def test_a_supply_no_stated_treatment_covers_issues_without_one(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory, buyer_country: str, currency: str
) -> None:
    """A DE domestic sale, or one to a FR buyer without a VAT id, matches none of the DE pack's
    treatments (export, intra-EU B2B): the pack states nothing for it, so it issues as before."""
    de = await _de_workspace(make_workspace)
    draft = await _draft(client, de, country=buyer_country, currency=currency)
    assert draft["tax_treatment_code"] is None
    issued = ok(await _finalize(client, de, draft))
    assert (issued["status"], issued["tax_treatment"]) == ("open", None)
    created = ok(await _create(client, de, country=buyer_country, currency=currency), 201)
    assert (created["status"], created["tax_treatment"]) == ("open", None)


# ---------------------------------------------------------------- AC4 (amended): e-invoice


async def test_ac4_in_scope_without_a_reference_issues_and_the_snapshot_requires_it(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """Finalise numbers the invoice, and the IRN is built from that number: it never refuses for
    the reference. The snapshot states it as required; the person records it on the open
    invoice."""
    await _lut(client, ws)
    await _scope(client, ws, "IRN", in_scope=True, since="2026-01-01")
    draft = await _draft(client, ws)
    issued = ok(await _finalize(client, ws, draft))
    assert (issued["status"], issued["e_invoice_reference"]) == ("open", None)
    assert issued["ref"]
    stored = await _stored_snapshot(ws, draft["id"])
    assert stored is not None
    assert stored["e_invoice"] == _irn_required()
    assert stored["e_invoice"]["required"] is True

    recorded = ok(
        await client.put(
            f"{INVOICES}/{draft['id']}/e-invoice",
            json={"scheme": "IRN", "reference": IRN},
            headers=if_match(ws.headers(), issued["version"]),
        )
    )
    assert (recorded["status"], recorded["e_invoice_reference"]) == ("open", IRN)


async def test_ac4_issued_on_create_in_scope_without_a_reference_is_created(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await _lut(client, ws)
    await _scope(client, ws, "IRN", in_scope=True, since="2026-01-01")
    created = ok(await _create(client, ws), 201)
    assert (created["status"], created["e_invoice_reference"]) == ("open", None)
    stored = await _stored_snapshot(ws, created["id"])
    assert stored is not None
    assert stored["e_invoice"] == _irn_required()


@pytest.mark.parametrize(
    ("in_scope", "since"),
    [(False, None), (True, "2027-01-01")],
    ids=["out_of_scope", "in_scope_after_the_issue_date"],
)
async def test_ac4_out_of_scope_states_no_reference(
    client: httpx.AsyncClient, ws: Workspace, in_scope: bool, since: str | None
) -> None:
    await _lut(client, ws)
    await _scope(client, ws, "IRN", in_scope=in_scope, since=since)
    draft = await _draft(client, ws)
    issued = ok(await _finalize(client, ws, draft))
    assert (issued["status"], issued["e_invoice_reference"]) == ("open", None)
    stored = await _stored_snapshot(ws, draft["id"])
    assert stored is not None
    assert stored["e_invoice"] is None


async def test_ac4_no_scope_answer_states_no_reference(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await _lut(client, ws)
    draft = await _draft(client, ws)
    assert ok(await _finalize(client, ws, draft))["status"] == "open"
    stored = await _stored_snapshot(ws, draft["id"])
    assert stored is not None
    assert stored["e_invoice"] is None


# ---------------------------------------------------------------- AC5: together


SYN_ALL = TaxTreatment(
    code="SYN_ALL_CONDITIONS",
    name="Synthetic export with every condition",
    applies_when="Goods leave the country",
    legal_basis="Synthetic Act s.1",
    destinations=(Destination.ABROAD,),
    effect=TaxEffect.ZERO_RATED,
    required_registrations=("LUT", "EORI"),
    buyer_ids=("VAT",),
    e_invoice="IRN",
    provenance=verified("https://example.test/synthetic-statute"),
)


@pytest.fixture
def every_condition(monkeypatch: pytest.MonkeyPatch) -> None:
    """The seller pack states only a synthetic treatment with registrations, a buyer id and an
    e-invoice scheme (no real treatment has all three; the real pack stays as it is)."""

    def pack(code: str | None) -> CountryPack:
        return dataclasses.replace(get_pack(code), tax_treatments=(SYN_ALL,))

    monkeypatch.setattr("app.services.invoice_tax.service.get_pack", pack)


@pytest.mark.usefixtures("every_condition")
async def test_ac5_every_failure_in_one_response(client: httpx.AsyncClient, ws: Workspace) -> None:
    await _scope(client, ws, "IRN", in_scope=True, since="2026-01-01")
    draft = await _draft(client, ws)
    assert draft["tax_treatment_code"] == SYN_ALL.code
    assert _problems(await _finalize(client, ws, draft)) == [
        {"kind": "registration_missing", "registration": "LUT", **VERIFIED},
        {"kind": "registration_missing", "registration": "EORI", **VERIFIED},
        {"kind": "buyer_id_missing", "buyer_id": "VAT", **VERIFIED},
    ]


# ---------------------------------------------------------------- AC6: rules to verify


def _to_verify_union_treatment() -> tuple[str, TaxTreatment] | None:
    """A member state whose pack states a `to_verify` intra-EU treatment that needs a buyer id
    (picked from the registry, so pack work that verifies one doesn't break the test)."""
    for state in sorted(EU_MEMBER_STATES):
        for t in tax_treatments_in_force(get_pack(state), TradeDirection.EXPORT, TODAY):
            if (
                t.status is FactStatus.TO_VERIFY
                and t.buyer_ids
                and Destination.UNION in t.destinations
            ):
                return state, t
    return None


async def test_ac6_to_verify_problems_carry_the_status_and_the_note(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    found = _to_verify_union_treatment()
    if found is None:
        pytest.skip("no member state states a to_verify intra-EU treatment (unit test covers it)")
    state, treatment = found
    seller = await make_workspace(country=state, currency="EUR", fiscal_year_start_month=1)
    buyer_country = "FR" if state != "FR" else "DE"
    draft = await _draft(
        client, seller, country=buyer_country, currency="EUR", tax_treatment_code=treatment.code
    )
    problems = _problems(await _finalize(client, seller, draft))
    assert problems
    assert {p["kind"] for p in problems} >= {"buyer_id_missing"}
    for p in problems:
        assert p["fact_status"] == "to_verify"
        assert p["verify"] == treatment.provenance.verify


# ---------------------------------------------------------------- AC7: a pack with no treatments


_NO_TREATMENTS = pack_without_treatments()


async def test_ac7_a_pack_without_treatments_finalises_unchanged(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    country, currency = _NO_TREATMENTS
    seller = await make_workspace(country=country, currency=currency, fiscal_year_start_month=1)
    draft = await _draft(client, seller)
    assert draft["tax_treatment_code"] is None
    issued = ok(await _finalize(client, seller, draft))
    assert (issued["status"], issued["tax_treatment"]) == ("open", None)
    created = ok(await _create(client, seller), 201)
    assert (created["status"], created["tax_treatment"]) == ("open", None)


# ---------------------------------------------------------------- AC8: issued on create


async def test_ac8_issued_on_create_applies_the_same_checks(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    refused = await _create(client, ws)
    assert _problems(refused) == [
        {"kind": "registration_missing", "registration": "LUT", **VERIFIED}
    ]
    listed = await get(client, INVOICES, ws.headers())
    assert listed["items"] == []

    await _lut(client, ws)
    created = ok(await _create(client, ws), 201)
    assert (created["status"], created["tax_treatment_code"]) == ("open", "EXPORT_LUT")
    assert created["tax_treatment"]["code"] == "EXPORT_LUT"
    stored = await _stored_snapshot(ws, created["id"])
    assert stored is not None
    assert stored["taken_on"] == TODAY.isoformat()


async def test_ac8_issued_on_create_checks_the_buyer_ids(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    de = await _de_workspace(make_workspace)
    refused = await _create(
        client, de, country="FR", currency="EUR", tax_treatment_code="INTRA_EU_SUPPLY"
    )
    assert [p["kind"] for p in _problems(refused)] == ["buyer_id_missing"]
    created = ok(
        await _create(
            client, de, country="FR", currency="EUR", tax_ids=[{"type": "VAT", "value": FR_VAT}]
        ),
        201,
    )
    assert created["tax_treatment"]["code"] == "INTRA_EU_SUPPLY"


async def test_ac8_a_draft_create_is_not_checked(client: httpx.AsyncClient, ws: Workspace) -> None:
    draft = await _draft(client, ws)
    assert (draft["status"], draft["tax_treatment_code"], draft["tax_treatment"]) == (
        "draft",
        "EXPORT_LUT",
        None,
    )


async def test_a_stored_code_the_pack_no_longer_offers_is_treatment_missing(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """A code that isn't a treatment in force on the issue date (a pack change since the draft)
    can't be issued under: the person picks again."""
    await _lut(client, ws)
    draft = await _draft(client, ws)
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE invoices SET tax_treatment_code = 'RETIRED_TREATMENT' WHERE id = :id"),
            {"id": draft["id"]},
        )
    assert _problems(await _finalize(client, ws, draft)) == [{"kind": "treatment_missing"}]


# ---------------------------------------------------------------- proformas


async def _pi_order(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    buyer = await _buyer(client, ws, "DE")
    return await sales_order(client, ws, buyer, status="pi_issued", advance_pct="30")


async def test_a_proforma_without_a_lut_finalises_with_the_snapshot(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """A proforma isn't the tax invoice: no refusal checks, but the snapshot is written (#66
    prints its legend). No e-invoice reference is stated for it."""
    await _scope(client, ws, "IRN", in_scope=True, since="2026-01-01")
    so = await _pi_order(client, ws)
    draft = ok(
        await client.post(
            INVOICES,
            json={"sales_order_id": so["id"], "kind": "proforma", "draft": True},
            headers=ws.headers(),
        ),
        201,
    )
    assert (draft["kind"], draft["tax_treatment_code"]) == ("proforma", "EXPORT_LUT")
    issued = ok(await _finalize(client, ws, draft))
    assert issued["status"] == "open"
    assert issued["tax_treatment"]["code"] == "EXPORT_LUT"
    stored = await _stored_snapshot(ws, draft["id"])
    assert stored is not None
    assert (stored["code"], stored["taken_on"], stored["e_invoice"]) == (
        "EXPORT_LUT",
        TODAY.isoformat(),
        None,
    )


async def test_a_proforma_without_a_lut_is_created_issued(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    so = await _pi_order(client, ws)
    created = ok(
        await client.post(
            INVOICES,
            json={"sales_order_id": so["id"], "kind": "proforma", "draft": False},
            headers=ws.headers(),
        ),
        201,
    )
    assert (created["kind"], created["status"]) == ("proforma", "open")
    assert created["tax_treatment"]["code"] == "EXPORT_LUT"
