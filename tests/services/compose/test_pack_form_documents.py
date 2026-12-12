"""Pack documents in compose: the EVD built-in, the view key, the resolvers and the data editor
path (#679, ADR 0710). Hermetic."""

from __future__ import annotations

import html as html_lib
from datetime import date
from pathlib import Path

import pytest

from app.core.compose_constants import ComposeDocType
from app.core.numbering import DEFAULT_SERIES
from app.packs.compose_forms import FORM_VALUE_KEYS, pack_document, pack_only_types
from app.services.compose import labels as catalog
from app.services.compose import overrides
from app.services.compose.context import (
    ComposeContext,
    PackFormRowSnap,
    PackFormSnap,
    TaxIdSnap,
    build_view,
)
from app.services.compose.loader import form_values
from app.services.compose.rendering import _NAMES, builtin, render
from app.services.compose.sample import sample_context
from app.services.compose_service import SERIES
from app.services.document_template_service import DocumentTemplateService

TEMPLATE = Path("app/services/compose/builtin/evd.html.j2")


def _india_form(ctx: ComposeContext, values: dict[str, str | None]) -> ComposeContext:
    evd = pack_document("IN", "EVD")
    assert evd is not None
    form = PackFormSnap(
        doc_type=evd.doc_type,
        title=evd.title,
        rows=[
            PackFormRowSnap(key=r.key, label=r.label, value=values.get(r.key) if r.key else None)
            for r in evd.rows
        ],
        declaration=evd.declaration,
        verified=evd.verified,
    )
    return ctx.model_copy(update={"master": ctx.master.model_copy(update={"pack_form": form})})


def _render(ctx: ComposeContext) -> str:
    return html_lib.unescape(render(builtin(ComposeDocType.EVD).source, build_view(ctx)))


def test_evd_has_a_builtin_series_and_name() -> None:
    template = builtin(ComposeDocType.EVD)
    assert template.name == _NAMES[ComposeDocType.EVD] == "Export value declaration"
    assert SERIES[ComposeDocType.EVD] == "export_value_declaration"
    assert DEFAULT_SERIES["export_value_declaration"][0] == "EVD/{fy}/{seq:4}"
    assert catalog.labels("en")["document_types"]["EVD"] == "Export value declaration"
    assert set(catalog.labels("en")["pack_form"]) >= {
        "particulars",
        "value",
        "declaration",
        "signature",
    }


def test_the_template_has_no_jurisdiction_wording() -> None:
    source = TEMPLATE.read_text()
    for word in ("India", "Shipping Bill", "Rule 7", "IEC", "GSTIN", "Customs Valuation"):
        assert word not in source


@pytest.mark.parametrize(
    "doc_type",
    # --- #680 the pack-only letters carry a synthetic sample form too (orchestrator, #680)
    [t for t in ComposeDocType if t.value not in {"EVD", "CB_AUTH", "AD_LETTER"}],
)
def test_other_types_have_no_pack_form(doc_type: ComposeDocType) -> None:
    ctx = sample_context(doc_type)
    assert ctx.master.pack_form is None
    assert build_view(ctx)["pack_form"] is None


def test_evd_is_the_only_pack_only_compose_type_here() -> None:
    assert "EVD" in pack_only_types()
    assert ComposeDocType.CI.value not in pack_only_types()


def test_every_form_key_has_a_resolver() -> None:
    master = sample_context(ComposeDocType.CI).master
    values = form_values(
        master,
        invoice_number=None,
        invoice_date=None,
        bill_number=None,
        bill_date=None,
        bill_port=None,
    )
    assert set(values) == set(FORM_VALUE_KEYS)


def test_resolvers_fill_from_master_data() -> None:
    master = sample_context(ComposeDocType.CI).master
    master = master.model_copy(
        update={
            "seller": master.seller.model_copy(
                update={
                    "tax_ids": [
                        TaxIdSnap(type="IEC", value="ABCDE1234F"),
                        TaxIdSnap(type="GSTIN", value="24ABCDE1234F1Z5"),
                    ]
                }
            ),
            "incoterm": "FOB",
            "incoterm_place": "Nhava Sheva",
            "payment_terms": "100% advance",
        }
    )
    values = form_values(
        master,
        invoice_number="INV/26-27/0001",
        invoice_date=date(2026, 12, 1),
        bill_number="1234567",
        bill_date=date(2026, 12, 3),
        bill_port="INNSA1",
    )
    assert values["exporter.iec"] == "ABCDE1234F"
    assert values["exporter.gstin"] == "24ABCDE1234F1Z5"
    assert values["exporter.pan"] is None
    assert values["exporter.name_address"]
    assert master.seller.name in values["exporter.name_address"]
    assert values["invoice.number_and_date"] == "INV/26-27/0001, 2026-12-01"
    assert values["invoice.date"] == "2026-12-01"
    assert values["shipping_bill.number_and_date"] == "1234567, 2026-12-03"
    assert values["shipping_bill.port"] == "INNSA1"
    assert values["incoterm"] == "FOB Nhava Sheva"
    assert values["payment_terms"] == "100% advance"
    assert values["invoice.currency"] == master.currency
    assert values["invoice.total"]


def test_no_shipping_bill_leaves_the_rows_blank() -> None:
    values = form_values(
        sample_context(ComposeDocType.CI).master,
        invoice_number=None,
        invoice_date=None,
        bill_number=None,
        bill_date=None,
        bill_port=None,
    )
    assert values["shipping_bill.number_and_date"] is None
    assert values["shipping_bill.number"] is None
    assert values["invoice.number_and_date"] is None


def test_the_india_form_prints_every_row_in_order_and_the_declaration() -> None:
    evd = pack_document("IN", "EVD")
    assert evd is not None
    assert evd.declaration
    ctx = _india_form(
        sample_context(ComposeDocType.EVD),
        {"invoice.number_and_date": "INV/26-27/0001, 2026-12-01", "payment_terms": "Advance"},
    )
    out = _render(ctx)
    assert evd.title in out
    positions = [out.index(row.label) for row in evd.rows]
    assert positions == sorted(positions)
    for line in evd.declaration.splitlines():
        assert line in out
    assert "INV/26-27/0001, 2026-12-01" in out
    assert "{{" not in out


def test_blank_rows_take_the_persons_value() -> None:
    ctx = _india_form(sample_context(ComposeDocType.EVD), {})
    assert ctx.master.pack_form is not None
    blank = next(i for i, r in enumerate(ctx.master.pack_form.rows) if r.key is None)
    path = f"master.pack_form.rows.{blank}.value"
    assert overrides.allowed(path)
    data = overrides.apply(ctx.model_dump(mode="json"), {path: "Sale"})
    edited = overrides.validated(data)
    assert edited.master.pack_form is not None
    assert edited.master.pack_form.rows[blank].value == "Sale"
    assert "Sale" in _render(edited)


def test_builtins_list_where_each_type_is_offered() -> None:
    rows = {b.document_type_code.value: b for b in DocumentTemplateService.builtins()}
    assert rows["EVD"].countries == ["IN"]
    for code, row in rows.items():
        if code not in pack_only_types():
            assert row.countries is None, code
