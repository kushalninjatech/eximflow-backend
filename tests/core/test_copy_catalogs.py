"""The shipped API copy catalogs (ADR 0419) match their English groups: no key English doesn't
have, the same placeholders, the same shape, never the word "agent", a review-state header."""

from __future__ import annotations

import re
from importlib import resources
from typing import Any

import pytest

from app.core import copy, exceptions, localization
from app.core.localization import (
    CatalogError,
    LocalizedGroup,
    catalog_strings,
    catalogs,
    overlay,
    parse_catalog,
    placeholders,
)

# The groups the ticket ships first, in every language (#338).
SHIPPED = {
    "ORDERS",
    "PAYMENTS",
    "SHIPMENT",
    "VALIDATION_MESSAGES",
    "RECORDS",
    "ARCHIVE",
    "NOTIFICATIONS",
    "NOTIFICATION_TEXT",
    "PROBLEM_TITLES",
    "LANGUAGE_NAMES",
}
HEADER = "# review: pending-native-speaker\n"


def _english(name: str) -> LocalizedGroup[Any]:
    assert exceptions.PROBLEM_TITLES is not None  # imported: registers the problem titles
    group = localization.registered_groups().get(name)
    assert group is not None, f"no English group {name}"
    return group


def test_api_speaks_en_ar_es_fr() -> None:
    assert localization.api_languages() == ("en", "ar", "es", "fr")


def test_every_language_ships_the_first_groups() -> None:
    for language in ("ar", "es", "fr"):
        assert set(catalogs()[language]) >= SHIPPED, language


def test_ac3_every_shipped_catalog_matches_english() -> None:
    """Keys exist in English, shapes and placeholders match (`overlay` raises otherwise)."""
    for language, groups in catalogs().items():
        for name, catalog in groups.items():
            english = _english(name)
            merged = overlay(name, english, catalog)
            assert set(merged) <= set(english)
            for key, value in catalog.items():
                if isinstance(value, str):
                    assert placeholders(value) == placeholders(english[key]), (
                        f"{language}/{name}.{key}"
                    )
                    assert value.strip(), f"{language}/{name}.{key} is empty"


def test_ac3_a_catalog_key_english_does_not_have_fails() -> None:
    with pytest.raises(CatalogError, match="not in the English group"):
        overlay("ORDERS", copy.ORDERS, {"no_such_key": "Texto"})


def test_ac3_different_placeholders_fail() -> None:
    with pytest.raises(CatalogError, match="placeholders"):
        overlay("ORDERS", copy.ORDERS, {"not_a_customer": "{nombre} no es un cliente."})
    with pytest.raises(CatalogError, match="placeholders"):
        overlay("ORDERS", copy.ORDERS, {"not_a_customer": "No es un cliente."})


def test_ac3_a_different_shape_fails() -> None:
    with pytest.raises(CatalogError, match="shape"):
        overlay("NOTIFICATION_TEXT", copy.NOTIFICATION_TEXT, {"mention": "texto"})
    with pytest.raises(CatalogError, match="shape"):
        overlay("ORDERS", copy.ORDERS, {"needs_lines": {"title": "x"}})
    with pytest.raises(CatalogError, match="not in the English group"):
        overlay("NOTIFICATION_TEXT", copy.NOTIFICATION_TEXT, {"mention": {"subtitle": "x"}})


def test_ac3_a_missing_catalog_key_is_english() -> None:
    merged = overlay("ORDERS", copy.ORDERS, {"needs_lines": "Agregue al menos una línea primero."})
    assert merged == {"needs_lines": "Agregue al menos una línea primero."}
    # A shipped catalog without a key: `digest_line` isn't in es/NOTIFICATIONS.
    assert "digest_line" not in catalogs()["es"]["NOTIFICATIONS"]
    with localization.copy_language("es"):
        assert copy.NOTIFICATIONS["digest_line"] == "- {title}"
        assert copy.NOTIFICATIONS["not_found"] == "No encontramos esa notificación."


@pytest.mark.parametrize(
    "text",
    [
        "Su agente de aduanas lo revisará.",
        "Votre agent a répondu.",
        "Ask the AGENTS.",
        "تواصل مع الوكيل",
    ],
)
def test_ac5_the_wording_check_fails_on_agent_in_any_language(text: str) -> None:
    source = f'{HEADER}greeting: "{text}"\n'
    with pytest.raises(CatalogError, match="agent"):
        parse_catalog(source, "xx/TEST")


def test_ac5_no_shipped_catalog_says_agent() -> None:
    strings = catalog_strings()
    assert strings
    offenders = [s for s in strings if localization.FORBIDDEN_WORDS.search(s)]
    assert offenders == []
    # English source and catalogs together, as the wording check sees them.
    together = [*copy.all_strings(), *strings]
    assert not [s for s in together if re.search(r"\bagents?\b", s, re.IGNORECASE)]


def test_catalog_files_carry_a_review_header_and_name_a_real_group() -> None:
    root = resources.files("app.core.copy_catalogs")
    files = [f for folder in root.iterdir() if folder.is_dir() for f in folder.iterdir()]
    yaml_files = [f for f in files if f.name.endswith(".yaml")]
    assert len(yaml_files) >= 3 * len(SHIPPED)
    for f in yaml_files:
        text = f.read_text("utf-8")
        assert text.startswith(HEADER), f.name
        _english(f.name.removesuffix(".yaml"))


def test_a_catalog_without_a_review_header_or_with_bad_values_fails() -> None:
    with pytest.raises(CatalogError, match="review"):
        parse_catalog('greeting: "Hola"\n', "es/TEST")
    with pytest.raises(CatalogError, match="strings"):
        parse_catalog(f"{HEADER}count: 3\n", "es/TEST")
    with pytest.raises(CatalogError, match="mapping"):
        parse_catalog(f"{HEADER}- a\n- b\n", "es/TEST")


def test_install_validates_every_catalog_and_wraps_late_groups() -> None:
    copy.ZZ_LATE_GROUP = {"x": "X"}  # type: ignore[attr-defined]
    try:
        localization.install()
        assert isinstance(copy.ZZ_LATE_GROUP, LocalizedGroup)  # type: ignore[attr-defined]
    finally:
        del copy.ZZ_LATE_GROUP  # type: ignore[attr-defined]
        localization._GROUPS.pop("ZZ_LATE_GROUP", None)
    assert "ZZ_LATE_GROUP" not in localization.registered_groups()
