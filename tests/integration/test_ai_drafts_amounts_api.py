# ruff: noqa: F811
"""Draft with AI for the kinds whose amounts are read from the source (#697, ADR 0456 points 17+):
a price sheet drafted as a price list, an email agreeing a credit note drafted for its invoice.
Real database, fake model: each amount equals a number its quote writes, in the form's currency,
capped at 0.7 and marked `from_source`; nothing is written to the record; AI off, tenant
isolation and permissions (`finance:write` for a note, `master:write` for a list)."""

from __future__ import annotations

from decimal import Decimal

import httpx

from app.ai.drafts.kinds import PriceListDraftForm
from app.clients.llm.fake import FakeLLMProvider
from app.clients.storage.fake import FakeStorage
from app.core.constants import Role
from app.models.payments import InvoiceNote
from app.models.price_list import PriceList, PriceListLine
from app.schemas.payments import InvoiceNoteCreate
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.payments.money_support import allocate  # --- #878
from tests.integration.payments.support import payment, receivable
from tests.integration.products.support import product
from tests.integration.sales.support import ok, problem
from tests.integration.test_ai_drafts_api import (  # noqa: F401 - fixtures
    API,
    URL,
    app,
    by_path,
    count,
    deployment,
    document,
    draft,
    drafts_of,
    fake_llm,
    fld,
    missing_of,
    output,
    storage,
    validates,
)

TASK = "form_draft_text"
SHEET = (
    "Export price list 2027 - FOB Nhava Sheva, prices in USD, valid 1 January 2027 to "
    "30 June 2027. 1) Sorbitol 70% (SKU SOR-70) - USD 1,450.50 per KGM, MOQ 20. "
    "2) Glycerine IP - USD 980 per KGM, MOQ 10. Remit to IBAN DE89 3704 0044 0532 0130 00."
)
EMAIL = (
    "Dear team, following your claim we agree a credit note of USD 1,250.00 for the 12 damaged "
    "drums. Note date: 14 March 2027."
)


def sheet_output(ref: str = "text", page: int | None = None) -> dict[str, object]:
    return output(
        fld("name", "Export price list 2027", "Export price list 2027", ref, page=page),
        fld("currency", "USD", "prices in USD", ref, page=page),
        fld("incoterm", "FOB", "FOB Nhava Sheva", ref, page=page),
        fld("valid_from", "1 January 2027", "valid 1 January 2027", ref, page=page),
        fld("valid_to", "30 June 2027", "to 30 June 2027", ref, page=page),
        fld("lines.0.product", "Sorbitol 70% (SKU SOR-70)", "Sorbitol 70% (SKU SOR-70)", ref),
        fld("lines.0.unit", "KGM", "USD 1,450.50 per KGM", ref, page=page),
        fld("lines.0.moq", "20", "MOQ 20", ref, page=page),
        fld("lines.0.unit_price", "1,450.50", "USD 1,450.50 per KGM", ref, page=page, conf=0.99),
        fld("lines.1.product", "Glycerine IP", "Glycerine IP", ref, page=page),
        fld("lines.1.unit_price", "980", "USD 980 per KGM", ref, page=page),
    )


def note_output(quote: str = "credit note of USD 1,250.00") -> dict[str, object]:
    return output(
        fld("kind", "credit", quote, "text"),
        fld("amount", "1,250.00", quote, "text", conf=0.99),
        fld("reason", "the 12 damaged drums", "for the 12 damaged drums", "text"),
        fld("note_date", "14 March 2027", "Note date: 14 March 2027", "text"),
    )


def list_body(text: str = SHEET) -> dict[str, object]:
    return {"kind": "price_list", "source": {"text": text}, "current": {"currency": None}}


def note_body(invoice_id: object, text: str = EMAIL) -> dict[str, object]:
    return {
        "kind": "credit_note",
        "subject": {"type": "invoice", "id": str(invoice_id)},
        "source": {"text": text},
    }


async def catalogue(client: httpx.AsyncClient, ws: Workspace) -> tuple[str, str]:
    sor = await product(client, ws, sku="SOR-70", name="Sorbitol 70%")
    gly = await product(client, ws, sku="GLY-IP", name="Glycerine IP")
    return str(sor["id"]), str(gly["id"])


# ---------------------------------------------------------------- AC1


async def test_ac1_price_list_draft_writes_nothing(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    sor, gly = await catalogue(client, ws)
    fake_llm.push(TASK, sheet_output())
    body = await ok(await draft(client, ws, list_body()))
    f = by_path(body)
    assert f["lines.0.product_id"]["value"] == sor
    assert f["lines.1.product_id"]["value"] == gly
    assert f["lines.0.description"]["value"] == "Sorbitol 70%"
    assert Decimal(f["lines.0.unit_price"]["value"]) == Decimal("1450.50")
    assert Decimal(f["lines.1.unit_price"]["value"]) == Decimal("980")
    assert f["currency"]["value"] == "USD"
    assert f["valid_to"]["value"] == "2027-06-30"
    for path, x in f.items():
        amount = path.endswith("unit_price")
        assert x["from_source"] is amount, path
        if amount:
            assert x["confidence"] <= 0.7
            assert x["evidence"][0]["quote"] in SHEET
    validates(PriceListDraftForm, {"currency": None}, body)
    # Nothing is written: the person saves the list.
    assert await count(ws, PriceList) == 0
    assert await count(ws, PriceListLine) == 0
    assert len(await drafts_of(ws)) == 1


async def test_a_price_sheet_document_is_a_source(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage, fake_llm: FakeLLMProvider
) -> None:
    await catalogue(client, ws)
    doc = await document(client, ws, storage, SHEET.split(". "))
    fake_llm.push(
        TASK,
        output(fld("lines.0.unit_price", "1,450.50", "USD 1,450.50 per KGM", f"doc:{doc}", page=1)),
    )
    body = {
        "kind": "price_list",
        "subject": {"type": "document", "id": doc},
        "source": {"document_id": doc},
    }
    f = by_path(await ok(await draft(client, ws, body)))
    assert f["lines.0.unit_price"]["from_source"] is True
    assert f["lines.0.unit_price"]["evidence"][0]["kind"] == "document"


# ---------------------------------------------------------------- AC2


async def test_ac2_credit_note_for_an_invoice(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    rec = await receivable(client, ws)  # a USD invoice
    fake_llm.push(TASK, note_output())
    body = await ok(await draft(client, ws, note_body(rec.invoice["id"])))
    f = by_path(body)
    assert f["kind"]["value"] == "credit"
    assert Decimal(f["amount"]["value"]) == Decimal("1250.00")
    assert f["amount"]["from_source"] is True
    assert f["amount"]["confidence"] == 0.7
    assert f["reason"]["from_source"] is False
    assert f["note_date"]["value"] == "2027-03-14"
    validates(InvoiceNoteCreate, {}, body)
    assert await count(ws, InvoiceNote) == 0
    # The same email in EUR: the amount is in another currency than the invoice.
    text = EMAIL.replace("USD 1,250.00", "EUR 1,250.00")
    fake_llm.push(TASK, note_output("credit note of EUR 1,250.00"))
    body = await ok(await draft(client, ws, note_body(rec.invoice["id"], text)))
    assert "amount" not in by_path(body)
    assert missing_of(body)["amount"] == "currency_mismatch"
    assert by_path(body)["reason"]["value"] == "the 12 damaged drums"
    # The drafted values save through the manual route as they are.
    payload = {x["path"]: x["value"] for x in body["fields"]} | {"amount": "1250.00"}
    r = await client.post(
        f"{API}/invoices/{rec.invoice['id']}/notes", json=payload, headers=ws.headers()
    )
    assert r.status_code == 201, r.text


# ---------------------------------------------------------------- AC5


async def test_ac5_amount_kinds_listed(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.get(f"{URL}/kinds", headers=ws.headers())
    assert r.status_code == 200, r.text
    by_kind = {k["kind"]: [f["path"] for f in k["fields"]] for k in r.json()}
    assert by_kind["credit_note"] == ["kind", "amount", "tax_amount", "reason", "note_date"]
    assert by_kind["price_list"] == [
        "name",
        "currency",
        "incoterm",
        "incoterm_place",
        "valid_from",
        "valid_to",
        "lines.*.product_id",
        "lines.*.description",
        "lines.*.unit",
        "lines.*.moq",
        "lines.*.unit_price",
    ]
    labels = {k["kind"]: k["label"] for k in r.json()}
    assert labels["credit_note"] == "Credit or debit note"
    assert labels["price_list"] == "Price list"


# ---------------------------------------------------------------- AC6


async def test_ac6_ai_off(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    rec = await receivable(client, ws)
    await catalogue(client, ws)
    feature = f"{API}/ai/features/form_drafts"
    await ok(await client.put(feature, json={"enabled": False}, headers=ws.headers()))
    problem(await draft(client, ws, list_body()), 409, "ai_feature_disabled")
    problem(await draft(client, ws, note_body(rec.invoice["id"])), 409, "ai_feature_disabled")
    assert fake_llm.calls == []
    assert await drafts_of(ws) == []
    # The manual twins still work.
    r = await client.post(
        f"{API}/invoices/{rec.invoice['id']}/notes",
        json={"kind": "credit", "amount": "100.00", "reason": "Damaged drums"},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    r = await client.post(
        f"{API}/price-lists", json={"name": "Manual 2027", "currency": "USD"}, headers=ws.headers()
    )
    assert r.status_code == 201, r.text


# ---------------------------------------------------------------- AC7


async def test_ac7_other_tenant_404(
    client: httpx.AsyncClient,
    ws: Workspace,
    make_workspace: WorkspaceFactory,
    storage: FakeStorage,
    fake_llm: FakeLLMProvider,
) -> None:
    other = await make_workspace()
    theirs = await receivable(client, other)
    their_doc = await document(client, other, storage, SHEET.split(". "))
    bodies = [
        note_body(theirs.invoice["id"]),
        {"kind": "price_list", "source": {"document_id": their_doc}},
        {"kind": "credit_note", "source": {"document_id": their_doc}},
    ]
    for body in bodies:
        r = await draft(client, ws, body)
        assert r.status_code == 404, r.text
    assert fake_llm.calls == []
    assert await drafts_of(ws) == []
    assert await drafts_of(other) == []


# ---------------------------------------------------------------- AC8


async def test_ac8_permissions(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    rec = await receivable(client, ws)
    await catalogue(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    for body in (list_body(), note_body(rec.invoice["id"])):
        r = await client.post(URL, json=body, headers=viewer)
        assert r.status_code == 403, r.text
    # Sales holds trade:write and master:write, not finance:write.
    sales = await ws.add_member(Role.SALES)
    r = await client.post(URL, json=note_body(rec.invoice["id"]), headers=sales)
    assert r.status_code == 403, r.text
    no_subject = {"kind": "credit_note", "source": {"text": EMAIL}}
    r = await client.post(URL, json=no_subject, headers=sales)
    assert r.status_code == 403, r.text
    assert fake_llm.calls == []
    assert await drafts_of(ws) == []
    # --- #879: a kind needs the permission that saves its form; Finance holds finance:write.
    finance = await ws.add_member(Role.FINANCE)
    fake_llm.push(TASK, note_output())
    r = await client.post(URL, json=note_body(rec.invoice["id"]), headers=finance)
    assert r.status_code == 200, r.text
    assert len(fake_llm.calls) == 1
    assert len(await drafts_of(ws)) == 1
    # --- end #879
    # Sales may draft a price list (master:write).
    fake_llm.push(TASK, sheet_output())
    r = await client.post(URL, json=list_body(), headers=sales)
    assert r.status_code == 200, r.text


async def test_ac8_payment_subject_refused(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    rec = await receivable(client, ws)
    # --- #878: a receipt is a subject now; one allocated to two invoices is refused.
    rec2 = await receivable(client, ws)
    p = await payment(client, ws, "12450.00")
    await allocate(client, ws, p["id"], rec.invoice["id"], "6000.00")
    await allocate(client, ws, p["id"], rec2.invoice["id"], "6000.00")
    body = {
        "kind": "credit_note",
        "subject": {"type": "payment", "id": str(p["id"])},
        "source": {"text": EMAIL},
    }
    problem(await draft(client, ws, body), 422, "receipt_needs_one_invoice")
    # --- end #878
    shipment_like = {
        "kind": "price_list",
        "subject": {"type": "invoice", "id": str(rec.invoice["id"])},
        "source": {"text": SHEET},
    }
    problem(await draft(client, ws, shipment_like), 422, "draft_subject_unsupported")
    assert fake_llm.calls == []
    assert await drafts_of(ws) == []
