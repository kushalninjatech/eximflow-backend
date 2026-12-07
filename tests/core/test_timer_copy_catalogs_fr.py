"""French catalogs for the timer copy (#582, ADR 0419): the six new fr files validate against
their English groups, carry the review header, render French inside `copy_language("fr")` and
stay English everywhere else, and the stored-record keys stay English."""

from __future__ import annotations

from importlib import resources
from typing import Any

import pytest

from app.core import copy, exceptions, localization
from app.core.localization import (
    catalogs,
    copy_language,
    install,
    overlay,
    placeholders,
)

HEADER = "# review: pending-native-speaker"
NEW_GROUPS = ("EXPIRY_WHEN", "SCRIPS", "BANK_GUARANTEES", "BANK_FACILITIES", "JOB_WORK", "CASES")

EXPECTED_KEYS: dict[str, set[str]] = {
    "EXPIRY_WHEN": {"expiring", "expired"},
    "SCRIPS": {"expiring_notification_what", "expiring_detail"},
    "BANK_GUARANTEES": {
        "what",
        "when_claim_end",
        "when_expiry",
        "detail_claim_end",
        "detail_expiry",
    },
    "BANK_FACILITIES": {"overdue_what", "overdue_when", "overdue_detail"},
    "JOB_WORK": {
        "return_overdue_when",
        "return_due_today",
        "return_due_when",
        "return_due_what",
        "return_due_detail",
    },
    "CASES": {"overdue_what", "overdue_when", "overdue_detail"},
}

# Every timer-rendered key that is translated (the stored-record keys are excluded below).
TIMER_KEYS: list[tuple[str, str]] = [
    (group, key) for group, keys in EXPECTED_KEYS.items() for key in sorted(keys)
]

# Stored in shared records (audit, tasks): English under every language (`localization.english`).
STORED_KEYS: list[tuple[str, str]] = [
    ("BANK_GUARANTEES", "expired"),
    ("BANK_FACILITIES", "drawdown_overdue"),
    ("SCRIPS", "expired"),
    ("SCRIPS", "expiring_task"),
]


def _group(name: str) -> Any:
    assert exceptions.PROBLEM_TITLES is not None  # imported: registers the problem titles
    group = localization.registered_groups().get(name)
    assert group is not None, f"no English group {name}"
    return group


def _fr_catalog(name: str) -> dict[str, Any]:
    return dict(catalogs()["fr"][name])


def _dummy_values(text: str) -> dict[str, str]:
    return {name: f"<{name}>" for name in placeholders(text)}


def test_ac1_new_fr_catalogs_validate_against_english() -> None:
    install()
    for name in NEW_GROUPS:
        english = _group(name)
        catalog = _fr_catalog(name)
        assert set(catalog) == EXPECTED_KEYS[name], name
        merged = overlay(name, english, catalog)
        assert set(merged) == EXPECTED_KEYS[name], name
    assert "expiry_reminder" in catalogs()["fr"]["NOTIFICATION_TEXT"]
    assert "expiry_reminder" in _fr_catalog("NOTIFICATION_TEXT")


def test_ac1_new_fr_values_are_non_empty_and_never_say_agent() -> None:
    for name in NEW_GROUPS:
        for key, value in _fr_catalog(name).items():
            assert isinstance(value, str), f"fr/{name}.{key}"
            assert value.strip(), f"fr/{name}.{key} is empty"
            assert not localization.FORBIDDEN_WORDS.search(value), f"fr/{name}.{key}"
            assert "{{" not in value, f"fr/{name}.{key} has a literal brace"
            assert "}}" not in value, f"fr/{name}.{key} has a literal brace"


def test_ac2_header() -> None:
    package = resources.files("app.core.copy_catalogs") / "fr"
    for name in NEW_GROUPS:
        text = (package / f"{name}.yaml").read_text("utf-8")
        assert text.startswith(HEADER + "\n"), name
        assert text.splitlines()[1].startswith("# French (fr)."), name


@pytest.mark.parametrize(("group", "key"), TIMER_KEYS)
def test_ac3_timer_keys_render_french_in_fr_and_english_otherwise(group: str, key: str) -> None:
    install()
    english_text = localization.english(_group(group), key)
    dummies = _dummy_values(english_text)
    with copy_language("fr"):
        french_text = _group(group)[key]
        assert french_text != english_text
        assert french_text.format(**dummies)
    assert localization.placeholders(french_text) == localization.placeholders(english_text)
    for language in ("en", None):
        with copy_language(language):
            assert _group(group)[key] == english_text
    assert _group(group)[key] == english_text


@pytest.mark.parametrize(("group", "key"), STORED_KEYS)
def test_ac4_stored_keys_stay_english(group: str, key: str) -> None:
    install()
    english_text = localization.english(_group(group), key)
    with copy_language("fr"):
        assert _group(group)[key] == english_text
        assert localization.english(_group(group), key) == english_text


def test_ac4_stored_keys_are_not_in_the_fr_catalogs() -> None:
    for group, key in STORED_KEYS:
        assert key not in _fr_catalog(group), f"{group}.{key}"


def test_fr_scrip_reminder_wording_is_the_french_template() -> None:
    install()
    with copy_language("fr"):
        assert (
            copy.EXPIRY_WHEN["expiring"]
            .format(days=60, date="2028-09-21")
            .startswith("expire dans 60 jours")
        )
