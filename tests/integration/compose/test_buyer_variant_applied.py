"""A buyer's template variant applied when a document is generated (ticket #311, ADR 0358), on the
real database: selection order, layout, wording, language, metadata and agreement."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from app.core.compose_constants import ComposeDocType
from app.services.compose import labels as catalog
from app.services.compose import rendering
from app.services.compose.agreement import extract_fields
from tests.integration.compose.support import GEN, GENERATED, generate, world
from tests.integration.conftest import Workspace

SPANISH = 'ci:\n  heading: "FACTURA COMERCIAL"\n'
EVIL = '<img src=x onerror="alert(1)"> & Co'


@pytest.fixture(autouse=True)
def with_spanish(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Only English and Arabic ship: a partial Spanish catalog for the duration of a test."""
    shipped = catalog._sources()
    monkeypatch.setattr(catalog, "_sources", lambda: {**shipped, "es": SPANISH})
    catalog.clear_cache()
    rendering._environment.cache_clear()
    yield
    monkeypatch.undo()
    catalog.clear_cache()
    rendering._environment.cache_clear()


async def variant(
    client: httpx.AsyncClient, ws: Workspace, doc_type: str, party_id: str, **body: Any
) -> dict[str, Any]:
    r = await client.post(
        f"/api/v1/templates/{doc_type}/variants",
        json={"party_id": party_id, **body},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    created: dict[str, Any] = r.json()
    return created


async def html(client: httpx.AsyncClient, ws: Workspace, gen: dict[str, Any]) -> str:
    r = await client.get(f"{GENERATED}/{gen['id']}/html", headers=ws.headers())
    assert r.status_code == 200
    return r.text


async def test_ac1_no_variant_byte_identical(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    gen = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    assert gen["meta"] == {"buyer_variant_id": None, "buyer_variant_version": None, "notes": []}
    page = await html(client, ws, gen)
    assert "HS code" in page
    assert "TOTAL: " not in page
    assert "buyer-wording" not in page
    # The document check on the generated invoice is unchanged by the new context fields.
    assert gen["blocking_count"] == 0


async def test_ac2_options_and_words(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    v = await variant(
        client,
        ws,
        "CI",
        w.customer,
        locale="en",
        options={"show_hs_codes": False, "amount_in_words": True},
        wording={"payment_note": "Pay to account as per contract."},
    )
    gen = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    assert gen["meta"] == {
        "buyer_variant_id": v["id"],
        "buyer_variant_version": v["version"],
        "notes": [],
    }
    page = await html(client, ws, gen)
    assert "HS code" not in page
    assert 'data-field="lines.0.hs_code"' not in page
    assert "TOTAL: US DOLLARS TWENTY THOUSAND AND CENTS ZERO ONLY" in page
    assert "Pay to account as per contract." in page
    # The stored record carries it too, for a later revision.
    again = await client.get(f"{GENERATED}/{gen['id']}", headers=ws.headers())
    assert again.json()["meta"]["buyer_variant_id"] == v["id"]


async def test_ac2_another_type_and_another_buyer_are_unaffected(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    other = await world(client, ws)
    await variant(client, ws, "PL", w.customer, options={"show_hs_codes": False})
    ci = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    assert ci["meta"]["buyer_variant_id"] is None
    assert "HS code" in await html(client, ws, ci)
    pl_other = await generate(client, ws, "PL", shipment_id=other.shipment["id"])
    assert pl_other["meta"]["buyer_variant_id"] is None
    pl = await generate(client, ws, "PL", shipment_id=w.shipment["id"])
    assert pl["meta"]["buyer_variant_id"] is not None
    assert "HS code" not in await html(client, ws, pl)


async def test_ac3_locale_precedence(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    await variant(client, ws, "CI", w.customer, locale="es")
    spanish = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    assert spanish["locale"] == "es"
    assert "FACTURA COMERCIAL" in await html(client, ws, spanish)
    # An explicit language in the request wins over the buyer's variant.
    english = await generate(client, ws, "CI", shipment_id=w.shipment["id"], language="en")
    assert english["locale"] == "en"
    assert "COMMERCIAL INVOICE" in await html(client, ws, english)
    assert english["meta"]["buyer_variant_id"] is not None  # its switches still apply


async def test_ac3_amount_in_words_outside_english_is_a_note(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    await variant(client, ws, "CI", w.customer, locale="es", options={"amount_in_words": True})
    gen = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    assert gen["meta"]["notes"] == ["amount_in_words_unavailable"]
    assert "TOTAL: " not in await html(client, ws, gen)


async def test_the_variants_template_is_used_unless_the_request_names_one(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    made = await client.post(
        "/api/v1/document-templates",
        json={
            "document_type_code": "CI",
            "variant": "buyer",
            "name": "Buyer's own CI",
            "source": rendering.builtin(ComposeDocType.CI).source,
        },
        headers=ws.headers(),
    )
    assert made.status_code == 201, made.text
    await variant(client, ws, "CI", w.customer, template_id=made.json()["id"])
    gen = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    assert gen["template_id"] == made.json()["id"]


async def test_ac4_unit_prices_on_the_packing_list(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    await variant(client, ws, "PL", w.customer, options={"show_unit_prices": True})
    pl = await generate(client, ws, "PL", shipment_id=w.shipment["id"])
    assert "Unit price" in await html(client, ws, pl)


async def test_ac5_wording_escaped_after_pack_text(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    await variant(
        client,
        ws,
        "CI",
        w.customer,
        wording={"declaration": EVIL, "footer": "Thank you <b>very</b> much"},
    )
    gen = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    page = await html(client, ws, gen)
    assert "<img" not in page
    assert "&lt;img src=x onerror=&#34;alert(1)&#34;&gt; &amp; Co" in page
    assert "<b>very</b>" not in page
    assert "Thank you &lt;b&gt;very&lt;/b&gt; much" in page
    first_declaration = page.index('<p class="declaration">')
    assert first_declaration < page.index("buyer-wording")


async def test_ac7_agreement_unchanged(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    for doc_type, body in (
        ("CI", {"show_hs_codes": False, "amount_in_words": True, "show_buyer_po": False}),
        ("PL", {"show_net_weight": False, "show_hs_codes": False}),
        ("PI", {"show_hs_codes": False, "show_origin_per_line": True}),
    ):
        await variant(client, ws, doc_type, w.customer, options=body)
    ci = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    pl = await generate(client, ws, "PL", shipment_id=w.shipment["id"])
    pi = await generate(client, ws, "PI", sales_order_id=w.sales_order["id"])
    # Generating already refuses a document that disagrees with master data; the findings of the
    # document check are the same as without a variant (none blocking on synthetic data).
    for gen in (ci, pl, pi):
        assert gen["blocking_count"] == 0, gen["findings"]
        assert gen["meta"]["buyer_variant_id"] is not None
    printed = extract_fields(await html(client, ws, ci))
    assert "lines.0.hs_code" not in printed
    assert printed["invoice.amount"] == ["20,000.00"]


async def test_an_archived_variant_is_ignored(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    v = await variant(client, ws, "CI", w.customer, options={"show_hs_codes": False})
    r = await client.delete(
        f"/api/v1/templates/CI/variants/{v['id']}",
        headers=ws.headers() | {"If-Match": f'W/"{v["version"]}"'},
    )
    assert r.status_code == 204, r.text
    gen = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    assert gen["meta"]["buyer_variant_id"] is None
    assert "HS code" in await html(client, ws, gen)


async def test_preview_applies_the_variant(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    await variant(client, ws, "CI", w.customer, options={"show_hs_codes": False})
    r = await client.post(
        f"{GEN}/preview",
        json={"type": "CI", "shipment_id": w.shipment["id"]},
        headers=ws.headers(),
    )
    assert r.status_code == 200
    assert "HS code" not in r.text


async def test_a_revision_keeps_the_variant_it_was_issued_under(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    v = await variant(
        client,
        ws,
        "CI",
        w.customer,
        options={"show_hs_codes": False, "amount_in_words": True},
        wording={"footer": "Thank you"},
    )
    gen = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    doc = gen["document_id"]
    docs = "/api/v1/documents"
    assert (await client.post(f"{docs}/{doc}/finalize", headers=ws.headers())).status_code == 200
    # The live variant changes afterwards; the revision still prints what the document was issued under.
    r = await client.delete(
        f"/api/v1/templates/CI/variants/{v['id']}",
        headers=ws.headers() | {"If-Match": f'W/"{v["version"]}"'},
    )
    assert r.status_code == 204, r.text
    rev = await client.post(f"{docs}/{doc}/revise", json={"reason": "x"}, headers=ws.headers())
    assert rev.status_code == 201, rev.text
    new = rev.json()["generated_document"]
    assert new["meta"]["buyer_variant_id"] == v["id"]
    page = await html(client, ws, new)
    assert "HS code" not in page
    assert "Thank you" in page
    assert "TOTAL: US DOLLARS" in page


async def test_layout_and_wording_are_not_editable_per_document(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    await variant(client, ws, "PL", w.customer)
    gen = await generate(client, ws, "PL", shipment_id=w.shipment["id"])
    got = await client.get(f"/api/v1/documents/{gen['document_id']}/data", headers=ws.headers())
    etag = got.headers["ETag"]
    for path in ("layout.show_unit_prices", "buyer_wording.footer", "buyer_variant.version"):
        r = await client.put(
            f"/api/v1/documents/{gen['document_id']}/data",
            json={"overrides": {path: "x"}},
            headers=ws.headers() | {"If-Match": etag},
        )
        assert r.status_code == 422, (path, r.text)
        assert r.json()["details"]["code"] == "override_path"
