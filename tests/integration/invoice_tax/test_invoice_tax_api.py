"""Invoice tax treatments and e-invoice references end to end (ADR 0281): the default stored on
create, `GET /invoices/{id}/tax-treatments`, choosing a treatment on a draft, recording an
e-invoice reference, tenant isolation and permissions. All data is synthetic."""

from __future__ import annotations

import dataclasses
import re
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.payments import Invoice
from app.packs.base import CountryPack
from app.packs.facts import Destination, EInvoiceScheme, verified
from app.packs.registry import get_pack
from app.services.invoice_tax.service import InvoiceTaxService
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.masters.support import ENTITIES, default_entity, dubai_entity, with_etag
from tests.integration.payments.money_support import ctx, finalize, get, rows
from tests.integration.payments.support import (
    API,
    INVOICES,
    NOW,
    customer,
    if_match,
    invoice,
    ok,
    post,
    sales_order,
)
from tests.packs.no_pack import pack_without_treatments

# Synthetic, check-digit valid French VAT number (FR + key + SIREN 123456782).
FR_VAT = "FR11123456782"
# The same SIREN with a wrong key: fails the FR pack's check digit.
FR_VAT_BAD_KEY = "FR99123456782"
IRN = "a1b2c3d4" * 8  # 64 hex characters, as the IRP returns
LUT_NUMBER = "AD2703190001234"


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


def treatments_url(invoice_id: str) -> str:
    return f"{INVOICES}/{invoice_id}/tax-treatments"


def e_invoice_url(invoice_id: str) -> str:
    return f"{INVOICES}/{invoice_id}/e-invoice"


async def _invoice(
    client: httpx.AsyncClient,
    ws: Workspace,
    *,
    country: str = "DE",
    currency: str = "USD",
    tax_ids: list[dict[str, str]] | None = None,
    **kw: Any,
) -> dict[str, Any]:
    if tax_ids:
        body = {
            "legal_name": f"Synthetic Buyer {uuid.uuid4().hex[:6]}",
            "roles": ["customer"],
            "country": country,
            "payment_terms_days": 30,
            "tax_ids": tax_ids,
        }
        cust = str((await post(client, f"{API}/parties", body, ws.headers()))["id"])
    else:
        cust = await customer(client, ws, country=country)
    so = await sales_order(client, ws, cust, currency=currency)
    return await invoice(client, ws, so["id"], **kw)


async def _draft(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> dict[str, Any]:
    # No LUT with a draft (test_ac1_default_without_a_live_lut); `finalize` files one.
    return await _invoice(client, ws, draft=True, lut=False, **kw)


async def _live_lut(client: httpx.AsyncClient, ws: Workspace) -> None:
    await post(
        client,
        f"{API}/registrations",
        {"type_code": "LUT", "number": LUT_NUMBER, "valid_to": "2027-03-31"},
        ws.headers(),
    )


async def _events(ws: Workspace, invoice_id: str) -> list[tuple[str, dict[str, Any]]]:
    found = await rows(
        ws,
        "SELECT type, payload FROM domain_events WHERE subject_id = :id ORDER BY id",
        id=invoice_id,
    )
    return [(str(r[0]), dict(r[1])) for r in found]


async def _audit(ws: Workspace, invoice_id: str) -> list[tuple[str, dict[str, Any] | None]]:
    found = await rows(
        ws,
        "SELECT summary, changes FROM audit_log WHERE subject_id = :id ORDER BY id",
        id=invoice_id,
    )
    return [(str(r[0]), r[1]) for r in found]


async def _de_workspace(make_workspace: WorkspaceFactory) -> Workspace:
    return await make_workspace(country="DE", currency="EUR", fiscal_year_start_month=1)


# ---------------------------------------------------------------- AC1: IN exporter under LUT


async def test_ac1_in_lut_default(client: httpx.AsyncClient, ws: Workspace) -> None:
    await _live_lut(client, ws)
    draft = await _draft(client, ws)
    assert draft["tax_treatment_code"] == "EXPORT_LUT"
    assert draft["tax_treatment"] is None
    assert draft["e_invoice_reference"] is None
    body = await get(client, treatments_url(draft["id"]), ws.headers())
    assert body["seller_pack"] == "IN"
    assert body["destination"] == "abroad"
    assert body["buyer_registered"] is False
    assert (body["pack_states_treatments"], body["treatment_required"]) == (True, True)
    assert body["default_code"] == "EXPORT_LUT"
    assert [o["code"] for o in body["options"]] == ["EXPORT_LUT", "EXPORT_IGST_PAID"]
    assert all(o["applicable"] and o["why_not"] is None for o in body["options"])
    lut = body["options"][0]
    assert lut["effect"] == "zero_rated"
    assert lut["legend"].startswith("SUPPLY MEANT FOR EXPORT")
    assert lut["required_registrations"] == ["LUT"]
    assert (lut["buyer_ids"], lut["e_invoice"], lut["status"]) == ([], "IRN", "verified")
    assert lut["evidence"]["documents"] == ["CUSTOMS_DEC"]
    assert lut["evidence"]["due"] == "P3M"
    assert body["options"][1]["effect"] == "taxed"
    stored = await get(client, f"{INVOICES}/{draft['id']}", ws.headers())
    assert stored["tax_treatment_code"] == "EXPORT_LUT"


async def test_ac1_default_without_a_live_lut(client: httpx.AsyncClient, ws: Workspace) -> None:
    """The LUT is checked at finalise (its own ticket), so the person sees why; the default
    stays the pack's first treatment for an export."""
    draft = await _draft(client, ws)
    assert draft["tax_treatment_code"] == "EXPORT_LUT"


async def test_ac1_issued_invoice_stores_the_default(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    issued = await _invoice(client, ws)
    assert issued["status"] == "open"
    assert issued["tax_treatment_code"] == "EXPORT_LUT"


async def test_ac1_create_with_a_chosen_code_or_none(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    chosen = await _draft(client, ws, tax_treatment_code="export_igst_paid")
    assert chosen["tax_treatment_code"] == "EXPORT_IGST_PAID"
    without = await _draft(client, ws, tax_treatment_code=None)
    assert without["tax_treatment_code"] is None


async def test_ac1_create_with_an_unknown_code_is_refused(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    r = await client.post(
        INVOICES,
        json={"sales_order_id": so["id"], "draft": True, "tax_treatment_code": "INTRA_EU_SUPPLY"},
        headers=ws.headers(),
    )
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "tax_treatment_unknown"
    listed = await get(client, f"{INVOICES}?status=draft", ws.headers())
    assert listed["items"] == []


async def test_domestic_buyer_gets_no_export_default(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    draft = await _draft(client, ws, country="IN", currency="INR")
    assert draft["tax_treatment_code"] is None
    body = await get(client, treatments_url(draft["id"]), ws.headers())
    assert body["destination"] == "domestic"
    assert body["default_code"] is None
    assert body["treatment_required"] is True
    assert {(o["applicable"], o["why_not"]) for o in body["options"]} == {(False, "destination")}


# ---------------------------------------------------------------- AC2: DE seller, FR buyer


async def test_ac2_de_seller_fr_registered_buyer_intra_eu(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    de = await _de_workspace(make_workspace)
    draft = await _draft(
        client, de, country="FR", currency="EUR", tax_ids=[{"type": "VAT", "value": FR_VAT}]
    )
    assert draft["tax_treatment_code"] == "INTRA_EU_SUPPLY"
    body = await get(client, treatments_url(draft["id"]), de.headers())
    assert body["seller_pack"] == "DE"
    assert (body["destination"], body["buyer_registered"]) == ("union", True)
    assert body["default_code"] == "INTRA_EU_SUPPLY"
    by_code = {o["code"]: o for o in body["options"]}
    assert by_code["INTRA_EU_SUPPLY"]["applicable"] is True
    assert by_code["INTRA_EU_SUPPLY"]["buyer_ids"] == ["VAT"]
    assert by_code["REVERSE_CHARGE"]["applicable"] is True
    assert (by_code["EXPORT_EXEMPT"]["applicable"], by_code["EXPORT_EXEMPT"]["why_not"]) == (
        False,
        "destination",
    )


async def test_ac2_fr_buyer_without_vat_is_not_registered(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    de = await _de_workspace(make_workspace)
    draft = await _draft(client, de, country="FR", currency="EUR")
    assert draft["tax_treatment_code"] is None
    body = await get(client, treatments_url(draft["id"]), de.headers())
    assert (body["destination"], body["buyer_registered"]) == ("union", False)
    assert body["default_code"] is None
    reasons = {o["code"]: o["why_not"] for o in body["options"]}
    assert reasons["INTRA_EU_SUPPLY"] == "buyer_registration"


async def test_ac2_de_seller_us_buyer_exports_exempt(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    de = await _de_workspace(make_workspace)
    draft = await _draft(client, de, country="US", currency="EUR")
    assert draft["tax_treatment_code"] == "EXPORT_EXEMPT"


async def test_ac2_fr_vat_failing_the_checksum_is_not_registered(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    """An id stored before its pack checked it (stale `status`) is re-assessed: one that fails
    the check digit never counts as registered, so nothing is zero-rated on it by default."""
    de = await _de_workspace(make_workspace)
    buyer = await post(
        client,
        f"{API}/parties",
        {
            "legal_name": f"Synthetic Acheteur {uuid.uuid4().hex[:6]}",
            "roles": ["customer"],
            "country": "FR",
            "payment_terms_days": 30,
            "tax_ids": [{"type": "VAT", "value": FR_VAT}],
        },
        de.headers(),
    )
    async with tenant_session(ctx(de), de.sessions) as s:
        await s.execute(
            text("UPDATE parties SET tax_ids = CAST(:ids AS jsonb) WHERE id = :id"),
            {
                "id": buyer["id"],
                "ids": f'[{{"type": "VAT", "value": "{FR_VAT_BAD_KEY}", "status": "valid"}}]',
            },
        )
    so = await sales_order(client, de, str(buyer["id"]), currency="EUR")
    draft = await invoice(client, de, so["id"], draft=True)
    assert draft["tax_treatment_code"] is None
    body = await get(client, treatments_url(draft["id"]), de.headers())
    assert (body["destination"], body["buyer_registered"]) == ("union", False)
    assert body["default_code"] is None
    reasons = {o["code"]: o["why_not"] for o in body["options"]}
    assert reasons["INTRA_EU_SUPPLY"] == "buyer_registration"


@pytest.mark.parametrize(
    ("country", "why_not"), [("FR", "buyer_registration"), ("US", "destination")]
)
async def test_a_chosen_treatment_need_not_be_applicable(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory, country: str, why_not: str
) -> None:
    """Pins the contract: create and PATCH accept any code in force for the direction, even one
    that isn't applicable (an unregistered or non-EU buyer); 422 is only for unknown codes. The
    wave-1 finalise checks re-check applicability (ADR 0281 §7)."""
    de = await _de_workspace(make_workspace)
    draft = await _draft(client, de, country=country, currency="EUR")
    assert draft["tax_treatment_code"] != "INTRA_EU_SUPPLY"
    patched = ok(
        await client.patch(
            f"{INVOICES}/{draft['id']}",
            json={"tax_treatment_code": "INTRA_EU_SUPPLY"},
            headers=if_match(de.headers(), draft["version"]),
        )
    )
    assert patched["tax_treatment_code"] == "INTRA_EU_SUPPLY"
    created = await _draft(
        client, de, country=country, currency="EUR", tax_treatment_code="INTRA_EU_SUPPLY"
    )
    assert created["tax_treatment_code"] == "INTRA_EU_SUPPLY"
    body = await get(client, treatments_url(draft["id"]), de.headers())
    intra = next(o for o in body["options"] if o["code"] == "INTRA_EU_SUPPLY")
    assert (intra["applicable"], intra["why_not"]) == (False, why_not)


# ---------------------------------------------------------------- the seller is the entity


async def _de_entity(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    return await dubai_entity(
        client,
        ws,
        code="DEU",
        legal_name=f"Synthetic Handel GmbH {uuid.uuid4().hex[:6]}",
        country="DE",
        base_currency="EUR",
        timezone="Europe/Berlin",
    )


async def test_the_seller_pack_is_the_invoice_entitys_not_the_workspaces(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """ADR 0130: an IN workspace with a DE entity. The DE entity's invoice to a registered FR
    buyer is an intra-EU supply; the same buyer invoiced by the IN entity is an IN export."""
    de = await _de_entity(client, ws)
    india = await default_entity(client, ws)
    assert india["country"] == "IN"
    buyer = await post(
        client,
        f"{API}/parties",
        {
            "legal_name": f"Synthetic Acheteur {uuid.uuid4().hex[:6]}",
            "roles": ["customer"],
            "country": "FR",
            "payment_terms_days": 30,
            "tax_ids": [{"type": "VAT", "value": FR_VAT}],
        },
        ws.headers(),
    )
    de_so = await sales_order(client, ws, str(buyer["id"]), currency="EUR", entity_id=de["id"])
    de_draft = await invoice(client, ws, de_so["id"], draft=True)
    [(entity_id,)] = await rows(
        ws, "SELECT entity_id FROM invoices WHERE id = :id", id=de_draft["id"]
    )
    assert str(entity_id) == de["id"]
    assert de_draft["tax_treatment_code"] == "INTRA_EU_SUPPLY"
    body = await get(client, treatments_url(de_draft["id"]), ws.headers())
    assert body["seller_pack"] == "DE"
    assert (body["destination"], body["buyer_registered"]) == ("union", True)
    assert body["default_code"] == "INTRA_EU_SUPPLY"

    in_so = await sales_order(client, ws, str(buyer["id"]), currency="EUR")
    in_draft = await invoice(client, ws, in_so["id"], draft=True)
    assert in_draft["tax_treatment_code"] == "EXPORT_LUT"
    body = await get(client, treatments_url(in_draft["id"]), ws.headers())
    assert (body["seller_pack"], body["destination"]) == ("IN", "abroad")


@pytest.mark.parametrize("entity_id", [None, uuid.uuid4()])
async def test_an_unresolved_entity_falls_back_to_the_default_entity(
    client: httpx.AsyncClient, ws: Workspace, entity_id: uuid.UUID | None
) -> None:
    """No resolvable `entity_id` → the workspace's default entity (as `next_ref` does), not the
    company profile: an IN workspace whose default entity is now the DE one sells as DE."""
    de = await _de_entity(client, ws)
    made_default = ok(
        await client.patch(
            f"{ENTITIES}/{de['id']}",
            json={"is_default": True},
            headers=with_etag(ws.headers(), de["version"]),
        )
    )
    assert made_default["is_default"] is True
    async with tenant_session(ctx(ws), ws.sessions) as s:
        seller = await InvoiceTaxService.on(ctx(ws), s).seller(Invoice(entity_id=entity_id))
    assert (seller.country, seller.pack.country) == ("DE", "DE")


# ---------------------------------------------------------------- AC3: pack states nothing


_NO_TREATMENTS = pack_without_treatments()  # a pack that states none, picked from the registry


@pytest.mark.parametrize(
    ("country", "currency", "seller_pack"),
    [(*_NO_TREATMENTS, _NO_TREATMENTS[0]), ("NZ", "NZD", "_global")],
)
async def test_ac3_pack_without_treatments(
    client: httpx.AsyncClient,
    make_workspace: WorkspaceFactory,
    country: str,
    currency: str,
    seller_pack: str,
) -> None:
    seller = await make_workspace(country=country, currency=currency, fiscal_year_start_month=1)
    draft = await _draft(client, seller)
    assert draft["tax_treatment_code"] is None
    body = await get(client, treatments_url(draft["id"]), seller.headers())
    assert body["seller_pack"] == seller_pack
    assert (body["pack_states_treatments"], body["treatment_required"]) == (False, False)
    assert (body["default_code"], body["options"]) == (None, [])


# ---------------------------------------------------------------- AC4: choosing on a draft


async def test_ac4_patch_unknown_code(client: httpx.AsyncClient, ws: Workspace) -> None:
    draft = await _draft(client, ws)
    r = await client.patch(
        f"{INVOICES}/{draft['id']}",
        json={"tax_treatment_code": "NOT_A_TREATMENT"},
        headers=if_match(ws.headers(), draft["version"]),
    )
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "tax_treatment_unknown"
    after = await get(client, f"{INVOICES}/{draft['id']}", ws.headers())
    assert (after["tax_treatment_code"], after["version"]) == ("EXPORT_LUT", draft["version"])


async def test_ac4_patch_valid_code_is_audited_with_an_event(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    draft = await _draft(client, ws)
    r = await client.patch(
        f"{INVOICES}/{draft['id']}",
        json={"tax_treatment_code": "EXPORT_IGST_PAID"},
        headers=if_match(ws.headers(), draft["version"]),
    )
    body = ok(r)
    assert body["tax_treatment_code"] == "EXPORT_IGST_PAID"
    assert body["version"] == draft["version"] + 1
    assert r.headers["ETag"] == f'W/"{body["version"]}"'
    audit = await _audit(ws, draft["id"])
    assert audit[-1][1] == {"tax_treatment_code": {"from": "EXPORT_LUT", "to": "EXPORT_IGST_PAID"}}
    events = await _events(ws, draft["id"])
    changed = [p for t, p in events if t == "invoice.tax_treatment_changed"]
    assert len(changed) == 1
    assert (changed[0]["from"], changed[0]["to"]) == ("EXPORT_LUT", "EXPORT_IGST_PAID")
    assert changed[0]["label"] == "Invoice tax treatment changed"

    cleared = ok(
        await client.patch(
            f"{INVOICES}/{draft['id']}",
            json={"tax_treatment_code": None},
            headers=if_match(ws.headers(), body["version"]),
        )
    )
    assert cleared["tax_treatment_code"] is None
    same = ok(
        await client.patch(
            f"{INVOICES}/{draft['id']}",
            json={"tax_treatment_code": None},
            headers=if_match(ws.headers(), cleared["version"]),
        )
    )
    assert same["version"] == cleared["version"]  # nothing changed: no new version or event
    events = await _events(ws, draft["id"])
    assert [t for t, _ in events].count("invoice.tax_treatment_changed") == 2


async def test_ac4_patch_open_invoice_stays_locked(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """Unchanged behaviour: an issued invoice answers 409 `invoice_locked` (the code the
    draft-edit endpoint has always used)."""
    issued = await finalize(client, ws, await _draft(client, ws))
    r = await client.patch(
        f"{INVOICES}/{issued['id']}",
        json={"tax_treatment_code": "EXPORT_IGST_PAID"},
        headers=if_match(ws.headers(), issued["version"]),
    )
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "invoice_locked"


# ---------------------------------------------------------------- AC5: e-invoice reference


async def test_ac5_record_irn_on_draft_and_open(client: httpx.AsyncClient, ws: Workspace) -> None:
    draft = await _draft(client, ws)
    r = await client.put(
        e_invoice_url(draft["id"]),
        json={"scheme": "irn", "reference": f"  {IRN} ", "qr": "eyJhbGciOi.synthetic.qr"},
        headers=if_match(ws.headers(), draft["version"]),
    )
    body = ok(r)
    assert (body["e_invoice_scheme"], body["e_invoice_reference"]) == ("IRN", IRN)
    assert body["e_invoice_qr"] == "eyJhbGciOi.synthetic.qr"
    assert body["e_invoice_recorded_at"] is not None
    assert body["version"] == draft["version"] + 1
    assert r.headers["ETag"] == f'W/"{body["version"]}"'
    assert [t for t, _ in await _events(ws, draft["id"])][-1] == "invoice.e_invoice_recorded"
    summary, changes = (await _audit(ws, draft["id"]))[-1]
    assert summary == "IRN recorded"
    assert changes is not None
    assert changes["e_invoice_reference"] == {"from": None, "to": IRN}

    issued = await finalize(client, ws, body)
    assert issued["status"] == "open"
    again = ok(
        await client.put(
            e_invoice_url(issued["id"]),
            json={"scheme": "IRN", "reference": IRN.upper().replace("A", "F")},
            headers=if_match(ws.headers(), issued["version"]),
        )
    )
    assert again["e_invoice_reference"] == IRN.upper().replace("A", "F")
    assert again["e_invoice_qr"] is None
    assert again["version"] == issued["version"] + 1


async def test_ac5_unknown_scheme(client: httpx.AsyncClient, ws: Workspace) -> None:
    draft = await _draft(client, ws)
    r = await client.put(
        e_invoice_url(draft["id"]),
        json={"scheme": "MYINVOIS", "reference": "ABC123"},
        headers=if_match(ws.headers(), draft["version"]),
    )
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "e_invoice_scheme_unknown"


@pytest.mark.parametrize("reference", ["   ", "x" * 129])
async def test_ac5_reference_invalid_without_a_pattern(
    client: httpx.AsyncClient, ws: Workspace, reference: str
) -> None:
    draft = await _draft(client, ws)
    r = await client.put(
        e_invoice_url(draft["id"]),
        json={"scheme": "IRN", "reference": reference},
        headers=if_match(ws.headers(), draft["version"]),
    )
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "e_invoice_reference_invalid"


async def test_ac5_reference_must_match_the_scheme_pattern(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    patterned = EInvoiceScheme(
        code="IRN",
        name="Synthetic patterned IRN",
        issued_through="Synthetic portal",
        destinations=(Destination.ABROAD,),
        reference_label="IRN",
        reference_pattern=re.compile(r"[0-9a-f]{64}"),
        provenance=verified("https://example.test/synthetic-scheme"),
    )

    def with_pattern(code: str | None) -> CountryPack:
        return dataclasses.replace(get_pack(code), e_invoice=(patterned,))

    monkeypatch.setattr("app.services.invoice_tax.service.get_pack", with_pattern)
    draft = await _draft(client, ws)
    bad = await client.put(
        e_invoice_url(draft["id"]),
        json={"scheme": "IRN", "reference": "NOT-AN-IRN"},
        headers=if_match(ws.headers(), draft["version"]),
    )
    assert bad.status_code == 422
    assert bad.json()["details"]["code"] == "e_invoice_reference_invalid"
    good = await client.put(
        e_invoice_url(draft["id"]),
        json={"scheme": "IRN", "reference": IRN},
        headers=if_match(ws.headers(), draft["version"]),
    )
    assert ok(good)["e_invoice_reference"] == IRN


async def test_ac5_stale_if_match(client: httpx.AsyncClient, ws: Workspace) -> None:
    draft = await _draft(client, ws)
    first = await client.put(
        e_invoice_url(draft["id"]),
        json={"scheme": "IRN", "reference": IRN},
        headers=if_match(ws.headers(), draft["version"]),
    )
    ok(first)
    stale = await client.put(
        e_invoice_url(draft["id"]),
        json={"scheme": "IRN", "reference": IRN.replace("a", "b")},
        headers=if_match(ws.headers(), draft["version"]),
    )
    assert stale.status_code == 412


async def test_ac5_cancelled_invoice_refused_before_version(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    draft = await _draft(client, ws)
    cancelled = ok(
        await client.post(
            f"{INVOICES}/{draft['id']}/transitions",
            json={"to": "cancelled", "reason": "Synthetic duplicate"},
            headers=if_match(ws.headers(), draft["version"]),
        )
    )
    assert cancelled["status"] == "cancelled"
    r = await client.put(
        e_invoice_url(draft["id"]),
        json={"scheme": "IRN", "reference": IRN},
        headers=if_match(ws.headers(), draft["version"]),  # the old ETag
    )
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "e_invoice_locked"


async def test_ac5_reference_needs_its_scheme_in_the_database(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    draft = await _draft(client, ws)
    with pytest.raises(IntegrityError, match="ck_invoices_e_invoice_scheme_with_reference"):
        async with tenant_session(ctx(ws), ws.sessions) as s:
            await s.execute(
                text("UPDATE invoices SET e_invoice_reference = 'X' WHERE id = :id"),
                {"id": draft["id"]},
            )


# ---------------------------------------------------------------- AC7: isolation, permissions


async def test_ac7_other_tenant_gets_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    draft = await _draft(client, ws)
    assert (
        await client.get(treatments_url(draft["id"]), headers=other_ws.headers())
    ).status_code == 404
    put = await client.put(
        e_invoice_url(draft["id"]),
        json={"scheme": "IRN", "reference": IRN},
        headers=if_match(other_ws.headers(), draft["version"]),
    )
    assert put.status_code == 404
    patch = await client.patch(
        f"{INVOICES}/{draft['id']}",
        json={"tax_treatment_code": "EXPORT_IGST_PAID"},
        headers=if_match(other_ws.headers(), draft["version"]),
    )
    assert patch.status_code == 404
    mine = await get(client, f"{INVOICES}/{draft['id']}", ws.headers())
    assert (mine["tax_treatment_code"], mine["e_invoice_reference"]) == ("EXPORT_LUT", None)


async def test_ac7_permissions(client: httpx.AsyncClient, ws: Workspace) -> None:
    draft = await _draft(client, ws)
    sales = await ws.add_member(Role.SALES)  # trade only: no finance:read
    admin = await ws.add_member(Role.ADMIN)  # finance:read without finance:write
    finance = await ws.add_member(Role.FINANCE)

    assert (await client.get(treatments_url(draft["id"]), headers=sales)).status_code == 403
    assert (await client.get(treatments_url(draft["id"]), headers=admin)).status_code == 200
    for headers in (sales, admin):
        put = await client.put(
            e_invoice_url(draft["id"]),
            json={"scheme": "IRN", "reference": IRN},
            headers=if_match(headers, draft["version"]),
        )
        assert put.status_code == 403
        patch = await client.patch(
            f"{INVOICES}/{draft['id']}",
            json={"tax_treatment_code": "EXPORT_IGST_PAID"},
            headers=if_match(headers, draft["version"]),
        )
        assert patch.status_code == 403

    changed = ok(
        await client.patch(
            f"{INVOICES}/{draft['id']}",
            json={"tax_treatment_code": "EXPORT_IGST_PAID"},
            headers=if_match(finance, draft["version"]),
        )
    )
    recorded = ok(
        await client.put(
            e_invoice_url(draft["id"]),
            json={"scheme": "IRN", "reference": IRN},
            headers=if_match(finance, changed["version"]),
        )
    )
    assert (recorded["tax_treatment_code"], recorded["e_invoice_scheme"]) == (
        "EXPORT_IGST_PAID",
        "IRN",
    )
    assert (await client.get(treatments_url(draft["id"]), headers=finance)).status_code == 200


async def test_unknown_invoice_404(client: httpx.AsyncClient, ws: Workspace) -> None:
    missing = "01900000-0000-7000-8000-000000000000"
    assert (await client.get(treatments_url(missing), headers=ws.headers())).status_code == 404
