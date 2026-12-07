"""The Arabic catalogs for the timer texts (#583, ADR 0419): they validate against English, carry
the review header, render in Arabic only inside the recipient's `copy_language`, and leave the
stored-record keys in English."""

from __future__ import annotations

from importlib import resources
from typing import Any

import pytest

from app.core import copy, localization
from app.core.localization import overlay, placeholders

HEADER = "# review: pending-native-speaker\n"
NEW_GROUPS = {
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
# (group, key) pairs rendered inside a recipient's copy_language (AC3).
TIMER_KEYS = [(group, key) for group, keys in NEW_GROUPS.items() for key in sorted(keys)]
# Stored in shared records (audit summaries, tasks): stay English whatever the recipient reads.
STORED_KEYS = [
    ("BANK_GUARANTEES", "expired"),
    ("BANK_FACILITIES", "drawdown_overdue"),
    ("SCRIPS", "expired"),
    ("SCRIPS", "expiring_task"),
]


def _ar_catalog_text(group: str) -> str:
    return (resources.files("app.core.copy_catalogs") / "ar" / f"{group}.yaml").read_text(
        encoding="utf-8"
    )


def _english_value(group: str, key: str) -> Any:
    return dict.__getitem__(getattr(copy, group), key)


@pytest.fixture(scope="module", autouse=True)
def installed() -> None:
    localization.install()


def test_ac1_new_ar_catalogs_validate_against_english() -> None:
    for group, keys in NEW_GROUPS.items():
        english = localization.registered_groups()[group]
        catalog = localization.catalogs()["ar"][group]
        assert set(catalog) == keys, group
        overlay(group, english, catalog)  # raises CatalogError on any mismatch
        for key in keys:
            assert placeholders(catalog[key]) == placeholders(english[key]), f"ar/{group}.{key}"
            assert catalog[key].strip(), f"ar/{group}.{key} is empty"
    notification = localization.catalogs()["ar"]["NOTIFICATION_TEXT"]["expiry_reminder"]
    assert set(notification) == {"title"}
    english = localization.registered_groups()["NOTIFICATION_TEXT"]
    overlay("NOTIFICATION_TEXT", english, localization.catalogs()["ar"]["NOTIFICATION_TEXT"])
    assert placeholders(notification["title"]) == placeholders(
        _english_value("NOTIFICATION_TEXT", "expiry_reminder")["title"]
    )


def test_ac2_header() -> None:
    for group in NEW_GROUPS:
        assert _ar_catalog_text(group).startswith(HEADER), group


@pytest.mark.parametrize(("group", "key"), TIMER_KEYS)
def test_ac3_timer_keys_render_spanish_in_es_and_english_otherwise(group: str, key: str) -> None:
    english = _english_value(group, key)
    arabic_text = localization.catalogs()["ar"][group][key]
    with localization.copy_language("ar"):
        rendered = getattr(copy, group)[key]
    assert rendered == arabic_text
    assert rendered != english
    dummy = {name: "1" for name in placeholders(english)}
    rendered.format(**dummy)  # the English placeholders, all present
    # Outside the scope, in English, and for an unknown or missing language: unchanged English.
    assert getattr(copy, group)[key] == english
    with localization.copy_language("en"):
        assert getattr(copy, group)[key] == english
    with localization.copy_language(None):
        assert getattr(copy, group)[key] == english


@pytest.mark.parametrize(("group", "key"), STORED_KEYS)
def test_ac4_stored_keys_stay_english(group: str, key: str) -> None:
    english = _english_value(group, key)
    with localization.copy_language("ar"):
        assert getattr(copy, group)[key] == english
