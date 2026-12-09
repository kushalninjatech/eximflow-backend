"""Pure diff of two `master` blocks (#649, ADR 0711)."""

from __future__ import annotations

from app.core.compose_constants import MAX_CHANGED_FIELDS, STALENESS_IGNORED
from app.services.compose.staleness import changed_paths


def test_scalar_nested_and_list_changes() -> None:
    before = {
        "payment_terms": "30 days",
        "consignee": {"name": "A", "city": "X"},
        "consignee_lines": ["A", "Street 1"],
        "lines": [{"quantity": "10", "unit": "KGM"}, {"quantity": "5", "unit": "KGM"}],
        "same": {"k": [1, 2]},
    }
    after = {
        "payment_terms": "60 days",
        "consignee": {"name": "A", "city": "Y"},
        "consignee_lines": ["A", "Street 2"],
        "lines": [{"quantity": "10", "unit": "KGM"}, {"quantity": "7", "unit": "KGM"}],
        "same": {"k": [1, 2]},
    }
    assert changed_paths(before, after, ignore=()) == [
        "master.consignee.city",
        "master.consignee_lines.1",
        "master.lines.1.quantity",
        "master.payment_terms",
    ]


def test_list_length_change_reports_the_list() -> None:
    before = {"lines": [{"q": 1}, {"q": 2}], "other": [1]}
    after = {"lines": [{"q": 9}], "other": [1]}
    assert changed_paths(before, after, ignore=()) == ["master.lines"]


def test_added_and_removed_keys_and_nulls() -> None:
    assert changed_paths({"a": None}, {"a": "x", "b": 1}, ignore=()) == ["master.a", "master.b"]
    assert changed_paths({"a": 1}, {"a": 1.0}, ignore=()) == []
    assert changed_paths({"a": True}, {"a": 1}, ignore=()) == ["master.a"]


def test_ignored_paths_and_cap() -> None:
    before = {"letterhead_lines": ["x"], "declarations": [{"a": 1}], "labels": {"k": "v"}, "n": 0}
    after = {"letterhead_lines": ["y"], "declarations": [], "labels": {"k": "w"}, "n": 0}
    assert changed_paths(before, after, ignore=STALENESS_IGNORED) == []
    # Ignoring applies to top-level keys only.
    assert changed_paths({"x": {"labels": 1}}, {"x": {"labels": 2}}, ignore=STALENESS_IGNORED) == [
        "master.x.labels"
    ]
    many_before = {f"f{i:03d}": 0 for i in range(80)}
    many_after = {f"f{i:03d}": 1 for i in range(80)}
    paths = changed_paths(many_before, many_after, ignore=())
    assert len(paths) == MAX_CHANGED_FIELDS
    assert paths == sorted(paths)
    assert paths[0] == "master.f000"
