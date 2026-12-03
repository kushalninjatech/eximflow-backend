"""Document label catalogs and translatable templates (ADR 0124)."""

from __future__ import annotations

import re
from collections.abc import Iterator

import pytest

from app.core.compose_constants import ComposeDocType
from app.services.compose import labels as catalog
from app.services.compose import rendering
from app.services.compose.context import build_view
from app.services.compose.rendering import (
    PARTIALS,
    TemplateRenderError,
    builtin,
    fill,
    partials,
    render,
)
from app.services.compose.sample import sample_context

GERMAN = """
ci:
  heading: "HANDELSRECHNUNG"
common:
  date: "Datum"
  page: "Seite"
  page_of: "von"
"""


@pytest.fixture
def with_german(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A (partial) German catalog next to the shipped ones, for the duration of a test."""
    shipped = catalog._sources()
    monkeypatch.setattr(catalog, "_sources", lambda: {**shipped, "de": GERMAN})
    catalog.clear_cache()
    rendering._environment.cache_clear()
    yield
    monkeypatch.undo()
    catalog.clear_cache()
    rendering._environment.cache_clear()


# ---------------------------------------------------------------- the shipped catalog


def test_english_is_the_first_language() -> None:
    assert catalog.available_languages()[0] == "en"


def test_english_catalog_has_no_reserved_or_empty_values() -> None:
    keys = catalog.keys()
    assert len(keys) > 150
    for key in keys:
        assert not set(key.split(".")) & catalog.RESERVED_KEYS, key
        assert catalog.text("en", key).strip(), key


def test_labels_printed_inside_css_are_css_safe() -> None:
    for key in ("common.page", "common.page_of"):
        assert not re.search(r"[\"'\\<>{}]", catalog.text("en", key)), key


@pytest.mark.parametrize(
    ("code", "expected"),
    [("en", "en"), ("en-GB", "en"), ("EN", "en"), ("xx", None), ("", None), (None, None)],
)
def test_supported_maps_locales_to_catalogs(code: str | None, expected: str | None) -> None:
    assert catalog.supported(code) == expected


def test_text_fills_placeholders_for_data_building_code() -> None:
    assert catalog.text("en", "bill.to_order_of", bank="SYNTHETIC BANK") == (
        "THE ORDER OF SYNTHETIC BANK"
    )
    with pytest.raises(KeyError):
        catalog.text("en", "common")  # a section, not a label


def test_unknown_language_falls_back_to_english() -> None:
    assert catalog.labels("xx") is catalog.labels("en")


def test_labels_are_read_only() -> None:
    with pytest.raises(TypeError):
        catalog.labels("en")["common"]["date"] = "x"  # type: ignore[index]


# ---------------------------------------------------------------- another language


def test_a_partial_catalog_falls_back_key_by_key(with_german: None) -> None:
    assert catalog.available_languages() == ("en", "ar", "de")
    de = catalog.labels("de")
    assert de["ci"]["heading"] == "HANDELSRECHNUNG"
    assert de["ci"]["number"] == "Invoice no."  # not translated yet: English
    assert catalog.supported("de-AT") == "de"


def test_documents_render_in_the_catalog_language(with_german: None) -> None:
    ctx = sample_context(ComposeDocType.CI)
    html = render(builtin(ComposeDocType.CI).source, build_view(ctx), language="de")
    assert '<html lang="de">' in html
    assert "<h1>HANDELSRECHNUNG</h1>" in html
    assert "<th>Datum</th>" in html
    assert '"Seite " counter(page) " von " counter(pages)' in html
    english = render(builtin(ComposeDocType.CI).source, build_view(ctx))
    assert "<h1>COMMERCIAL INVOICE</h1>" in english
    assert '<html lang="en">' in english


@pytest.mark.parametrize(
    ("source", "problem"),
    [
        ("common:\n  nonsense: 'x'\n", "not in the English catalog"),
        ("common: 'flat'\n", "shape differs"),
        ("common:\n  items: 'x'\n", "reserved"),
        ("common:\n  date: 3\n", "values are strings"),
        ("Bad Key: 'x'\n", "keys are lower_snake"),
    ],
)
def test_malformed_catalogs_are_refused(
    monkeypatch: pytest.MonkeyPatch, source: str, problem: str
) -> None:
    shipped = catalog._sources()
    monkeypatch.setattr(catalog, "_sources", lambda: {**shipped, "fr": source})
    catalog.clear_cache()
    try:
        with pytest.raises(catalog.CatalogError, match=problem):
            catalog.labels("fr")
    finally:
        monkeypatch.undo()
        catalog.clear_cache()


# ---------------------------------------------------------------- templates hold no language

_JINJA = re.compile(r"\{#.*?#\}|\{%.*?%\}|\{\{.*?\}\}", re.S)
_STYLE = re.compile(r"<style>.*?</style>", re.S)
_TAG = re.compile(r"<[^>]*>")
_ENTITY = re.compile(r"&[a-z]+;|&#\d+;")
# Not language: a trademark, and the prefix of a UN number (UN1090).
_ALLOWED = {"Incoterms", "UN"}


def _words(source: str) -> set[str]:
    text = _ENTITY.sub(" ", _TAG.sub(" ", _STYLE.sub(" ", _JINJA.sub(" ", source))))
    return set(re.findall(r"[A-Za-z]{2,}", text)) - _ALLOWED


@pytest.mark.parametrize("doc_type", list(ComposeDocType))
def test_builtin_templates_print_no_words_outside_the_catalog(doc_type: ComposeDocType) -> None:
    assert _words(builtin(doc_type).source) == set()


@pytest.mark.parametrize("name", PARTIALS)
def test_partials_print_no_words_outside_the_catalog(name: str) -> None:
    assert _words(partials()[name]) == set()


# ---------------------------------------------------------------- the fill filter


def test_fill_replaces_every_placeholder_in_one_pass() -> None:
    assert fill("{a} and {b}", a="{b}", b="x") == "{b} and x"


def test_fill_refuses_a_placeholder_without_a_value() -> None:
    with pytest.raises(TemplateRenderError) as err:
        fill("Total {currency}")
    assert err.value.kind == "label"


def test_a_template_label_without_its_value_fails_cleanly() -> None:
    view = build_view(sample_context(ComposeDocType.PI))
    with pytest.raises(TemplateRenderError):
        render("{{ t.totals.total_currency | fill(other=1) }}", view)


def test_an_unknown_label_is_an_error_not_a_blank() -> None:
    view = build_view(sample_context(ComposeDocType.PI))
    with pytest.raises(TemplateRenderError) as err:
        render("{{ t.ci.no_such_label }}", view)
    assert err.value.kind == "undefined"


def test_tenant_templates_without_context_imports_still_see_labels() -> None:
    """Macros imported without context read `t` as a global (tenant templates keep working)."""
    view = build_view(sample_context(ComposeDocType.PI))
    html = render(
        '{% import "_macros.html" as m %}{{ m.signature(seller, None) }}{{ m.buyer_block(buyer) }}',
        view,
    )
    assert "Authorised signatory" in html
    assert "<h3>Buyer</h3>" in html
