"""A buyer's layout switches and wording in the built-in CI, PL and PI (ticket #311, ADR 0358).

Hermetic: the templates are rendered on the synthetic sample data. The selection of a variant at
generate time is in tests/integration/compose/test_buyer_variant_applied.py."""

from __future__ import annotations

import hashlib
import re

import pytest

from app.core.compose_constants import ComposeDocType
from app.services.compose.agreement import check_agreement
from app.services.compose.context import BuyerVariantRef, ComposeContext, build_view, shared_fields
from app.services.compose.layout import LayoutOptions
from app.services.compose.rendering import builtin, render
from app.services.compose.sample import sample_context
from tests.services.compose.test_rtl_view import ENGLISH_SNAPSHOT

TYPES = [ComposeDocType.CI, ComposeDocType.PI, ComposeDocType.PL]
EVIL = '<script>alert("x")</script> & "quotes"'


def html_of(ctx: ComposeContext, language: str = "en") -> str:
    view = build_view(ctx, language=language)
    return render(builtin(ctx.doc_type).source, view, language=language)


def with_variant(
    doc_type: ComposeDocType, wording: dict[str, str] | None = None, **options: bool
) -> ComposeContext:
    return sample_context(doc_type).model_copy(
        update={"layout": LayoutOptions(**options), "buyer_wording": wording or {}}
    )


@pytest.mark.parametrize("doc_type", TYPES)
def test_ac1_no_variant_byte_identical(doc_type: ComposeDocType) -> None:
    plain = html_of(sample_context(doc_type))
    assert hashlib.sha256(plain.encode()).hexdigest() == ENGLISH_SNAPSHOT[doc_type.value]
    # An explicit default layout and an empty wording change nothing either.
    assert html_of(with_variant(doc_type)) == plain


def test_ac2_options_and_words() -> None:
    ctx = with_variant(ComposeDocType.CI, show_hs_codes=False, amount_in_words=True)
    html = html_of(ctx)
    assert "HS code" not in html
    assert "291411" not in html
    assert 'data-field="lines.0.hs_code"' not in html
    assert "TOTAL: US DOLLARS TWENTY-TWO THOUSAND FOUR HUNDRED FIFTY AND CENTS ZERO ONLY" in html
    # Not asked for: no words and the HS column stays.
    default = html_of(sample_context(ComposeDocType.CI))
    assert "TOTAL: US DOLLARS" not in default
    assert "HS code" in default


def test_ac2_other_switches() -> None:
    ci = html_of(with_variant(ComposeDocType.CI, show_buyer_po=False, show_origin_per_line=True))
    assert "PO-778" not in ci
    base_ci = html_of(sample_context(ComposeDocType.CI))
    assert ci.count("<td>India</td>") == base_ci.count("<td>India</td>") + 2
    assert "Country of origin" in ci
    assert "PO-778" in html_of(sample_context(ComposeDocType.CI))
    pl = html_of(with_variant(ComposeDocType.PL, show_net_weight=False))
    base = html_of(sample_context(ComposeDocType.PL))
    assert 'data-field="lines.0.net_weight"' in base
    assert "net_weight" not in pl
    assert "Total net weight" not in pl


def test_ac3_language_labels_follow_the_requested_language() -> None:
    """A variant's locale reaches the renderer as the document language (selection itself is an
    integration test); wording and layout survive a language change."""
    ctx = with_variant(ComposeDocType.CI, {"footer": "Gracias"}, amount_in_words=True)
    html = html_of(ctx, "ar")
    assert "Gracias" in html
    # No words outside English: the line is left out (the note is recorded on the document).
    assert "TOTAL:" not in html
    assert "DOLLARS" not in html


def test_ac4_unit_prices_on_the_packing_list() -> None:
    off = html_of(sample_context(ComposeDocType.PL))
    on = html_of(with_variant(ComposeDocType.PL, show_unit_prices=True))
    assert "Unit price" not in off
    assert "Unit price" in on
    view = build_view(sample_context(ComposeDocType.PL))
    assert all(f'<td class="num">{line["unit_price"]}</td>' in on for line in view["lines"])


@pytest.mark.parametrize("doc_type", TYPES)
def test_ac5_wording_escaped_after_pack_text(doc_type: ComposeDocType) -> None:
    wording = {slot: f"{slot} {EVIL}" for slot in ("declaration", "payment_note", "footer")}
    wording["marks_note"] = f"marks {EVIL}"
    ctx = with_variant(doc_type, wording)
    html = html_of(ctx)
    assert "<script>" not in html
    for slot, text in wording.items():
        escaped = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        escaped = escaped.replace('"', "&#34;")
        if doc_type is ComposeDocType.PL and slot in ("declaration", "payment_note"):
            assert escaped not in html  # a packing list has no such slot
        else:
            assert escaped in html, (doc_type, slot)
    view = build_view(ctx)
    if view["declarations"] and doc_type is not ComposeDocType.PL:
        pack = max(html.index(d["text"]) for d in view["declarations"])
        assert pack < html.index("declaration &lt;script&gt;")


def test_ac5_wording_cannot_be_template_source() -> None:
    ctx = with_variant(ComposeDocType.CI, {"footer": "{{ 7 * 7 }} {% if 1 %}x{% endif %}"})
    html = html_of(ctx)
    assert "{{ 7 * 7 }}" in html
    assert "49" not in html


@pytest.mark.parametrize("doc_type", TYPES)
@pytest.mark.parametrize(
    "options",
    [
        {"show_hs_codes": False},
        {"show_net_weight": False},
        {"show_hs_codes": False, "show_net_weight": False, "show_buyer_po": False},
        {"show_origin_per_line": True, "show_unit_prices": True, "amount_in_words": True},
    ],
)
def test_ac7_agreement_unchanged(doc_type: ComposeDocType, options: dict[str, bool]) -> None:
    ctx = with_variant(doc_type, **options)
    view = build_view(ctx)
    assert check_agreement(shared_fields(ctx, view), html_of(ctx)) == []


def test_ac7_a_visible_column_is_still_expected() -> None:
    """The switches only relax what is hidden: a template that drops a shown HS code disagrees."""
    ctx = sample_context(ComposeDocType.CI)
    html = html_of(ctx)
    broken = re.sub(r'<span class="f" data-field="lines\.0\.hs_code">[^<]*</span>', "", html)
    keys = {m.key for m in check_agreement(shared_fields(ctx), broken)}
    assert keys == {"lines.0.hs_code"}


def test_the_variant_reference_is_part_of_the_context() -> None:
    import uuid

    ref = BuyerVariantRef(id=uuid.uuid4(), version=3, notes=["amount_in_words_unavailable"])
    ctx = sample_context(ComposeDocType.CI).model_copy(update={"buyer_variant": ref})
    dumped = ctx.model_dump(mode="json")
    assert ComposeContext.model_validate(dumped).buyer_variant == ref
    assert sample_context(ComposeDocType.CI).model_dump(mode="json")["buyer_variant"] is None
