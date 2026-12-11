"""Designer layouts become template source (#333): allow-list, escaping, one test per block kind."""

from __future__ import annotations

from typing import Any

import pytest

from app.core.compose_constants import ComposeDocType
from app.core.exceptions import UnprocessableError
from app.schemas.template_layout import BlockKind, TemplateLayout
from app.services.compose import labels as catalog
from app.services.compose.agreement import check_agreement
from app.services.compose.context import build_view, shared_fields
from app.services.compose.layout_renderer import BLOCKS, layout_schema, normalise, render_source
from app.services.compose.rendering import render
from app.services.compose.sample import sample_context
from app.services.document_template_service import resolve_source, validate_source


def layout(*blocks: dict[str, Any], **page: Any) -> TemplateLayout:
    return TemplateLayout.model_validate({"version": 1, "page": page, "blocks": list(blocks)})


def block(kind: str, i: int = 1, **kw: Any) -> dict[str, Any]:
    return {"id": f"b{i}", "kind": kind, **kw}


def items(*keys: str) -> list[dict[str, Any]]:
    return [{"key": k, "label": k.upper(), "on": True} for k in keys]


def all_items(kind: BlockKind) -> list[dict[str, Any]]:
    return items(*(i.key for i in BLOCKS[kind].items))


def page_for(doc_type: ComposeDocType, lay: TemplateLayout) -> str:
    ctx = sample_context(doc_type)
    return render(render_source(normalise(lay)), build_view(ctx))


def render_one(kind: str, **kw: Any) -> str:
    return page_for(ComposeDocType.CI, layout(block(kind, **kw)))


def test_letterhead_title_meta() -> None:
    html = render_one("letterhead")
    assert 'class="letterhead"' in html
    html = render_one("title", options={"text": "TAX INVOICE"}, align="center")
    assert '<h1 class="title a-center" data-block="b1">TAX INVOICE</h1>' in html
    assert ">CI</h1>" in render_one("title")
    html = render_one("meta", items=[{"key": "doc.number", "label": "No.", "on": True}])
    assert "<b>No.</b>" in html
    assert 'data-field="doc.number"' in html


def test_parties_references_route_terms() -> None:
    html = render_one("parties", items=all_items(BlockKind.PARTIES), options={"columns": 4})
    assert "parties c4" in html
    assert 'data-field="buyer.name"' in html
    html = render_one("references", items=all_items(BlockKind.REFERENCES))
    assert 'class="references row"' in html
    html = render_one("route", items=all_items(BlockKind.ROUTE))
    assert 'data-field="transport.pol"' in html
    html = render_one("terms", items=all_items(BlockKind.TERMS))
    assert 'data-field="incoterm"' in html


def test_goods_lines_totals_packing() -> None:
    html = render_one("goods", options={"heading": "Goods"})
    assert "<h3>Goods</h3>" in html
    html = render_one("lines", items=all_items(BlockKind.LINES))
    assert 'data-field="lines.0.description"' in html
    assert '<th class="n">' in html
    html = render_one("totals", items=all_items(BlockKind.TOTALS))
    assert 'data-field="invoice.amount"' in html
    assert 'class="grand"' in html
    html = page_for(ComposeDocType.PL, layout(block("packing", items=all_items(BlockKind.PACKING))))
    assert 'data-field="totals.packages"' in html


def test_declaration_note_signature_footer() -> None:
    html = render_one("declaration", options={"heading": "Declaration", "text": "A\n\nB"})
    assert "<p>A</p><p>B</p>" in html
    # No wording of its own: the document type's declarations, in its language.
    assert 'class="decl"' in render_one("declaration")
    html = render_one("note", options={"text": "line1\nline2"})
    assert "line1<br>line2" in html
    html = render_one("signature", options={"stamp": True})
    assert 'class="stamp"' in html
    assert 'class="sign a-end"' in html
    html = render_one("footer", options={"text": "Thanks"})
    assert 'class="foot a-center"' in html
    assert "Thanks" in html


def test_every_allowed_key_renders_for_every_document_type() -> None:
    blocks = [
        block(k.value, i, **({"items": all_items(k)} if BLOCKS[k].items else {}))
        for i, k in enumerate(BLOCKS, 1)
    ]
    source = render_source(normalise(layout(*blocks)))
    for doc_type in ComposeDocType:
        render(source, build_view(sample_context(doc_type)))


def test_page_size_and_margins() -> None:
    source = render_source(normalise(layout(block("title"), size="Letter", margins_mm=20)))
    assert "@page{size:Letter;margin:20mm}" in source


@pytest.mark.parametrize("doc_type", [ComposeDocType.CI, ComposeDocType.PI, ComposeDocType.PL])
def test_a_full_layout_passes_the_agreement_check(doc_type: ComposeDocType) -> None:
    lines = [i.key for i in BLOCKS[BlockKind.LINES].items]
    lay = layout(
        block("letterhead", 1),
        block("title", 2),
        block("meta", 3, items=all_items(BlockKind.META)),
        block("parties", 4, items=all_items(BlockKind.PARTIES)),
        block("references", 5, items=all_items(BlockKind.REFERENCES)),
        block("route", 6, items=all_items(BlockKind.ROUTE)),
        block("goods", 7),
        block("lines", 8, items=items(*lines)),
        block("totals", 9, items=all_items(BlockKind.TOTALS)),
        block("packing", 10, items=all_items(BlockKind.PACKING)),
        block("terms", 11, items=all_items(BlockKind.TERMS)),
        block("signature", 12),
    )
    source, stored = resolve_source(None, lay)
    assert stored is not None
    html = validate_source(doc_type, source, ["Synthetic Exports"])
    ctx = sample_context(doc_type)
    assert check_agreement(shared_fields(ctx, build_view(ctx)), html) == []


def test_labels_are_escaped_for_the_page_and_the_template_language() -> None:
    evil = "<script>alert(1)</script> {{ seller.name }} {% if x %}"
    lay = layout(
        block("meta", items=[{"key": "doc.number", "label": evil, "on": True}]),
        block("note", 2, options={"heading": evil, "text": evil}),
    )
    source = render_source(normalise(lay))
    assert "<script>" not in source
    assert "{{ seller.name }} {%" not in source
    html = render(source, build_view(sample_context(ComposeDocType.CI)))
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "{{ seller.name }}" not in html
    assert "&#123;&#123; seller.name" in html


def test_unknown_key_names_the_key() -> None:
    with pytest.raises(UnprocessableError) as exc:
        normalise(layout(block("meta", items=items("doc.secret"))))
    assert exc.value.details["code"] == "layout_key_unknown"
    assert exc.value.details["key"] == "doc.secret"
    # A key of another block is unknown here.
    with pytest.raises(UnprocessableError):
        normalise(layout(block("meta", items=items("line.amount"))))


def test_short_keys_of_the_first_designer_are_stored_in_full() -> None:
    out = normalise(layout(block("lines", items=items("description", "origin_country"))))
    assert [i.key for i in out.blocks[0].items] == ["line.description", "line.origin"]


@pytest.mark.parametrize(
    "blocks",
    [
        [block("title", 1), block("title", 1)],
        [block("title", 1), block("title", 2)],
        [block("meta", 1, items=items("doc.number", "doc.number"))],
        [block("title", 1, items=items("doc.number"))],
        [block("title", 1, options={"stamp": True})],
        [block("meta", 1, align="center")],
    ],
)
def test_structure_errors_are_layout_invalid(blocks: list[dict[str, Any]]) -> None:
    with pytest.raises(UnprocessableError) as exc:
        normalise(layout(*blocks))
    assert exc.value.details["code"] == "layout_invalid"


def test_notes_may_repeat() -> None:
    normalise(layout(block("note", 1), block("note", 2)))


def test_layout_and_source_together_is_refused() -> None:
    with pytest.raises(UnprocessableError) as exc:
        resolve_source("<p>x</p>", layout(block("title")))
    assert exc.value.details["code"] == "layout_and_source"
    with pytest.raises(UnprocessableError):
        resolve_source(None, None)


def test_the_schema_lists_every_kind_and_a_label_per_language() -> None:
    schema = layout_schema()
    assert {b.kind for b in schema.blocks} == set(BlockKind)
    assert schema.languages == list(catalog.available_languages())
    lines = next(b for b in schema.blocks if b.kind is BlockKind.LINES)
    description = next(i for i in lines.items if i.key == "line.description")
    assert set(description.default_labels) == set(schema.languages)
    assert description.default_labels["en"] == "Description"
