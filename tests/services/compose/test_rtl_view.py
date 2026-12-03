"""Right-to-left documents at the HTML level (ticket #141, ADR 0124): the view's direction and
language, the `bi` / `ltr` macros, English output untouched, the vendored fonts and the Arabic
catalog. No PDF is made here (see tests/integration/compose/test_arabic_render.py)."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

import pytest

from app.core.compose_constants import ComposeDocType
from app.services.compose import labels as catalog
from app.services.compose.context import RTL_LANGUAGES, build_view, text_direction
from app.services.compose.rendering import builtin, render
from app.services.compose.sample import sample_context

COMPOSE = Path(__file__).parents[3] / "app" / "services" / "compose"
FONTS = COMPOSE / "fonts"
FONT_FILES = (
    "NotoNaskhArabic-Regular.ttf",
    "NotoNaskhArabic-Bold.ttf",
    "NotoSans-Regular.ttf",
    "NotoSans-Bold.ttf",
)


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _html(doc_type: ComposeDocType, language: str) -> str:
    return render(
        builtin(doc_type).source,
        build_view(sample_context(doc_type), language=language),
        language=language,
    )


# ------------------------------------------------------------------- the view


def test_the_view_carries_direction_and_language() -> None:
    ar = build_view(sample_context(ComposeDocType.CI), language="ar")["doc"]
    assert (ar["lang"], ar["dir"]) == ("ar", "rtl")
    assert [f["family"] for f in ar["font_faces"]] == [
        "Noto Naskh Arabic",
        "Noto Naskh Arabic",
        "Noto Sans",
        "Noto Sans",
    ]
    assert all(f["uri"].startswith("data:font/ttf;base64,") for f in ar["font_faces"])
    en = build_view(sample_context(ComposeDocType.CI))["doc"]
    assert (en["lang"], en["dir"], en["font_faces"]) == ("en", "ltr", [])


def test_a_language_without_a_catalog_is_english_ltr() -> None:
    doc = build_view(sample_context(ComposeDocType.CI), language="xx")["doc"]
    assert (doc["lang"], doc["dir"], doc["font_faces"]) == ("en", "ltr", [])


def test_text_direction() -> None:
    assert {"ar", "he", "fa", "ur"} <= RTL_LANGUAGES
    assert text_direction("ar") == "rtl"
    assert text_direction("ar-SA") == "rtl"
    assert text_direction("en") == "ltr"
    assert text_direction("de") == "ltr"


def test_the_arabic_html_is_rtl_with_fonts_and_the_arabic_labels() -> None:
    html = _html(ComposeDocType.CI, "ar")
    assert '<html lang="ar" dir="rtl">' in html
    assert html.count("@font-face") == 4
    assert 'font-family: "Noto Naskh Arabic"; font-weight: bold;' in html
    heading = catalog.labels("ar")["ci"]["heading"]
    assert f"<h1>{heading}</h1>" in _nfc(html)
    assert _nfc(heading) == heading
    assert "COMMERCIAL INVOICE" not in html


# ------------------------------------------------------------- AC3: bi() and ltr()


def _macro(call: str) -> str:
    return render('{% import "_macros.html" as m %}' + call, {}, language="ar")


def test_bi_prints_both_languages_each_with_its_direction() -> None:
    html = _macro('{{ m.bi("Commercial invoice", "فاتورة تجارية") }}')
    assert html == (
        '<div class="bi"><div lang="en" dir="ltr">Commercial invoice</div>'
        '<div lang="ar" dir="rtl">فاتورة تجارية</div></div>'
    )


def test_bi_escapes_its_arguments() -> None:
    html = _macro('{{ m.bi("<b>", "&") }}')
    assert "&lt;b&gt;" in html
    assert "&amp;" in html
    assert "<b>" not in html


def test_ltr_isolates_a_number_inside_right_to_left_text() -> None:
    html = _macro('{{ m.ltr("INV-26-0042") }}')
    assert html == '<bdi dir="ltr">INV-26-0042</bdi>'


# --------------------------------------------------- AC4: English is untouched


@pytest.mark.parametrize("doc_type", list(ComposeDocType))
def test_english_html_has_no_direction_or_fonts(doc_type: ComposeDocType) -> None:
    html = _html(doc_type, "en")
    assert re.search(r'<html lang="en">', html)
    for marker in ("dir=", "@font-face", "data:font", "unicode-bidi", "direction:", "Noto"):
        assert marker not in html, (doc_type, marker)
    assert html == render(
        builtin(doc_type).source, build_view(sample_context(doc_type))
    )  # the default language is the same bytes
    assert len(html) < 100_000


# ------------------------------------------- AC5: fonts, licences, the AR catalog


def test_the_fonts_are_vendored_with_licences_and_sources() -> None:
    readme = (FONTS / "README.md").read_text("utf-8")
    for name in FONT_FILES:
        assert (FONTS / name).stat().st_size > 50_000
        assert name in readme
    for licence in ("OFL-NotoNaskhArabic.txt", "OFL-NotoSans.txt"):
        text = (FONTS / licence).read_text("utf-8")
        assert "SIL Open Font License, Version 1.1" in text
        assert licence in readme
    assert "SIL Open Font License 1.1" in readme
    assert "https://github.com/notofonts/" in readme
    assert re.search(r"\b2\.021\b", readme)
    assert re.search(r"\b2\.015\b", readme)


def test_every_font_is_a_truetype_the_fetcher_accepts() -> None:
    for name in FONT_FILES:
        assert (FONTS / name).read_bytes()[:4] in (b"\x00\x01\x00\x00", b"true")


def test_the_arabic_catalog_covers_the_ci_pi_and_pl_labels() -> None:
    assert "ar" in catalog.available_languages()
    ar = catalog.raw_catalog("ar")
    en = catalog.labels("en")
    for section in ("ci", "pi", "pl"):
        assert set(ar[section]) == set(en[section]), section


def test_the_arabic_catalog_is_registered_for_review() -> None:
    header = (COMPOSE / "catalogs" / "ar.yaml").read_text("utf-8").splitlines()[:6]
    assert any("TODO(verify)" in line and "native speaker" in line for line in header)
    register = Path(__file__).parents[3] / "docs" / "reference" / "verify_register.yaml"
    assert "id: COMPOSE-AR-LABELS" in register.read_text("utf-8")


@pytest.mark.parametrize("doc_type", [ComposeDocType.CI, ComposeDocType.PI, ComposeDocType.PL])
def test_ci_pi_and_pl_print_no_english_label_in_arabic(doc_type: ComposeDocType) -> None:
    html = _html(doc_type, "ar")
    heading = catalog.labels("ar")[doc_type.value.lower()]["heading"]
    assert f"<h1>{heading}</h1>" in html
    en_heading = catalog.labels("en")[doc_type.value.lower()]["heading"]
    assert en_heading not in html
