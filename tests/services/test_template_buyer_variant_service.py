"""Buyer variants: the rules that need no database (ADR 0358). The API tests cover the rest."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from pydantic import ValidationError

from app.core.exceptions import UnprocessableError
from app.schemas.template_buyer_variant import (
    OPTION_DEFAULTS,
    WORDING_MAX,
    TemplateVariantCreate,
    TemplateVariantUpdate,
)
from app.services.compose import labels as catalog
from app.services.compose import rendering
from app.services.template_buyer_variant_service import (
    _merged_options,
    check_locale,
    check_wording,
)

SPANISH = """
ci:
  heading: "FACTURA COMERCIAL"
"""


@pytest.fixture
def with_spanish(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    shipped = catalog._sources()
    monkeypatch.setattr(catalog, "_sources", lambda: {**shipped, "es": SPANISH})
    catalog.clear_cache()
    rendering._environment.cache_clear()
    yield
    monkeypatch.undo()
    catalog.clear_cache()
    rendering._environment.cache_clear()


def test_option_defaults_are_the_documented_ones() -> None:
    assert OPTION_DEFAULTS == {
        "show_hs_codes": True,
        "show_net_weight": True,
        "show_origin_per_line": False,
        "show_unit_prices": False,
        "show_buyer_po": True,
        "amount_in_words": False,
    }


def test_options_merge_keeps_what_was_not_sent() -> None:
    current = dict(OPTION_DEFAULTS) | {"show_hs_codes": False}
    merged = _merged_options(current, {"amount_in_words": True})
    assert merged["show_hs_codes"] is False
    assert merged["amount_in_words"] is True
    assert set(merged) == set(OPTION_DEFAULTS)


@pytest.mark.parametrize("text", ["{{ x }}", "a {% if %} b", "note {# hidden #}", "ok {{"])
def test_wording_with_template_syntax_is_refused(text: str) -> None:
    with pytest.raises(UnprocessableError) as caught:
        check_wording({"declaration": text})
    assert caught.value.details == {"code": "variant_wording_invalid", "slot": "declaration"}


def test_wording_limit_and_cleaning() -> None:
    assert check_wording({"footer": "x" * WORDING_MAX}) == {"footer": "x" * WORDING_MAX}
    with pytest.raises(UnprocessableError) as caught:
        check_wording({"footer": "x" * (WORDING_MAX + 1)})
    assert caught.value.details is not None
    assert caught.value.details["slot"] == "footer"
    assert check_wording({"payment_note": "  Net 30  ", "marks_note": "   ", "footer": None}) == {
        "payment_note": "Net 30"
    }
    # Braces that are not template syntax are plain text.
    assert check_wording({"declaration": "Weight {gross} kg; {1}"}) == {
        "declaration": "Weight {gross} kg; {1}"
    }


def test_locale_must_have_a_catalog(with_spanish: None) -> None:
    assert check_locale("es") == "es"
    assert check_locale("es-MX") == "es-MX"
    for bad in ("fr", "english", "ES", "e", "es_MX"):
        with pytest.raises(UnprocessableError) as caught:
            check_locale(bad)
        assert caught.value.details is not None
        assert caught.value.details["code"] == "language_unavailable"
        assert "es" in caught.value.details["available"]


def test_schemas_refuse_unknown_fields_and_bad_types() -> None:
    party = "0192e3a6-0000-7000-8000-000000000001"
    assert TemplateVariantCreate.model_validate({"party_id": party}).options is None
    with pytest.raises(ValidationError):
        TemplateVariantCreate.model_validate({"party_id": party, "colour": "red"})
    with pytest.raises(ValidationError):
        TemplateVariantCreate.model_validate({"party_id": party, "options": {"show_hs": True}})
    with pytest.raises(ValidationError):
        TemplateVariantUpdate.model_validate({"wording": {"title": "x"}})
    sent = TemplateVariantUpdate.model_validate({"template_id": None})
    assert "template_id" in sent.model_fields_set
