"""Spanish catalogs for the timer reminder texts (#580, ADR 0419): the six timer groups and the
`expiry_reminder` title, rendered inside `copy_language("es")`, validate against English and
render Spanish; the stored-record keys stay English."""

from __future__ import annotations

from typing import Any

import pytest

from app.core import copy, exceptions, localization
from app.core.localization import CatalogError, catalogs, copy_language, overlay, placeholders

HEADER = "# review: pending-native-speaker\n"

# The exact key sets the catalogs must hold (section 2 of #580).
NEW_GROUPS: dict[str, set[str]] = {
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

# Timer texts rendered inside `copy_language` (the group, key pairs of the six groups).
TIMER_KEYS: list[tuple[str, str]] = [
    (group, key) for group, keys in NEW_GROUPS.items() for key in sorted(keys)
]

# Stored-record keys: written to shared records (audit, tasks) outside the recipient's scope.
STORED_KEYS: list[tuple[str, str]] = [
    ("BANK_GUARANTEES", "expired"),
    ("BANK_FACILITIES", "drawdown_overdue"),
    ("SCRIPS", "expired"),
    ("SCRIPS", "expiring_task"),
]


def _english_group(name: str) -> Any:
    assert exceptions.PROBLEM_TITLES is not None  # imported: registers the problem titles
    group = localization.registered_groups().get(name)
    assert group is not None, f"no English group {name}"
    return group


def _es_catalog(name: str) -> dict[str, Any]:
    return dict(catalogs()["es"][name])


@pytest.fixture(autouse=True)
def installed() -> None:
    localization.install()


def test_ac1_new_es_catalogs_validate_against_english() -> None:
    for name, expected in NEW_GROUPS.items():
        catalog = _es_catalog(name)
        assert set(catalog) == expected, name
        overlay(name, _english_group(name), catalog)  # raises CatalogError on any mismatch
        for key in expected:
            english = dict.__getitem__(copy.__dict__[name], key)
            assert placeholders(catalog[key]) == placeholders(english), f"{name}.{key}"

    notification = _es_catalog("NOTIFICATION_TEXT")
    assert "expiry_reminder" in notification
    english_title = dict.__getitem__(copy.NOTIFICATION_TEXT, "expiry_reminder")["title"]
    assert placeholders(notification["expiry_reminder"]["title"]) == placeholders(english_title)


def test_ac1_no_key_outside_the_english_group() -> None:
    for name in NEW_GROUPS:
        english = _english_group(name)
        for key in _es_catalog(name):
            assert key in english, f"{name}.{key} is not an English key"


def test_ac1_a_catalog_that_renames_a_key_is_refused() -> None:
    with pytest.raises(CatalogError):
        overlay("EXPIRY_WHEN", _english_group("EXPIRY_WHEN"), {"expiring_typo": "x"})


def test_ac2_header() -> None:
    from importlib import resources

    root = resources.files("app.core.copy_catalogs") / "es"
    for name in [*NEW_GROUPS, "NOTIFICATION_TEXT"]:
        text = (root / f"{name}.yaml").read_text("utf-8")
        assert text.startswith(HEADER), name


# Spanish texts the ticket keeps identical to English on purpose ("scrip" is an Indian programme
# term with no Spanish trade equivalent, and the expiry title template is the same in Spanish).
IDENTICAL_BY_DESIGN: set[tuple[str, str]] = {("SCRIPS", "expiring_notification_what")}


@pytest.mark.parametrize(("group", "key"), TIMER_KEYS)
def test_ac3_timer_keys_render_spanish_in_es_and_english_otherwise(group: str, key: str) -> None:
    english = dict.__getitem__(copy.__dict__[group], key)
    values = {field: "1" for field in placeholders(english)}
    with copy_language("es"):
        spanish = copy.__dict__[group][key]
    if (group, key) not in IDENTICAL_BY_DESIGN:
        assert spanish != english
    assert spanish.format(**values)
    with copy_language("en"):
        assert copy.__dict__[group][key] == english
    with copy_language(None):
        assert copy.__dict__[group][key] == english


@pytest.mark.parametrize(("group", "key"), STORED_KEYS)
def test_ac4_stored_keys_stay_english(group: str, key: str) -> None:
    english = dict.__getitem__(copy.__dict__[group], key)
    with copy_language("es"):
        assert copy.__dict__[group][key] == english


def test_ac2_catalog_text_has_no_forbidden_word() -> None:
    for name in NEW_GROUPS:
        for text in _es_catalog(name).values():
            assert not localization.FORBIDDEN_WORDS.search(text), name
