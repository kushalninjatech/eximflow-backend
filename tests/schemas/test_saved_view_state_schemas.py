"""Saved view state fields: sort, columns, display (#603; no database)."""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from app.core import clock
from app.schemas.view import MAX_VIEW_COLUMNS, SavedViewCreate, SavedViewRead, SavedViewUpdate

BASE = {"page": "report:order-book", "name": "x"}


def test_create_defaults_and_valid_state() -> None:
    v = SavedViewCreate.model_validate(BASE)
    assert (v.sort, v.columns, v.display) == (None, None, {})
    v = SavedViewCreate.model_validate(
        {**BASE, "sort": "-days_late", "columns": ["a", "b"], "display": {"show": "both"}}
    )
    assert (v.sort, v.columns) == ("-days_late", ["a", "b"])


@pytest.mark.parametrize(
    "extra",
    [
        {"columns": []},
        {"columns": ["a", "a"]},
        {"columns": [f"c{i}" for i in range(MAX_VIEW_COLUMNS + 1)]},
        {"columns": ["Bad"]},
        {"sort": "-Bad"},
        {"display": {"k": "x" * 2_100}},
    ],
)
def test_create_rejects_bad_state(extra: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        SavedViewCreate.model_validate({**BASE, **extra})


def test_update_state() -> None:
    u = SavedViewUpdate.model_validate({"sort": None, "columns": None})
    assert u.model_dump(exclude_unset=True) == {"sort": None, "columns": None}
    assert SavedViewUpdate.model_validate({"display": {}}).display == {}
    for bad in ({"display": None}, {"columns": ["a", "a"]}, {"columns": []}, {"sort": "-Bad"}):
        with pytest.raises(ValidationError):
            SavedViewUpdate.model_validate(bad)
    with pytest.raises(ValidationError):
        SavedViewUpdate.model_validate({"display": {"k": "x" * 2_100}})


def test_read_validates_without_the_new_fields() -> None:
    now = clock.now()
    r = SavedViewRead.model_validate(
        {
            "id": uuid.uuid4(),
            "page": "shipments",
            "name": "x",
            "scope": "team",
            "owner_user_id": None,
            "layout": "list",
            "group_by": None,
            "filters": {},
            "show_empty": False,
            "version": 1,
            "created_at": now,
            "updated_at": now,
        }
    )
    assert (r.sort, r.columns, r.display) == (None, None, {})
