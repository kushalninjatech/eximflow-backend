"""Changing the data behind a generated document (ADR 0095): pure rules."""

from __future__ import annotations

from typing import Any

import pytest

from app.core.compose_constants import ComposeDocType
from app.services.compose import overrides as ov
from app.services.compose.sample import sample_context


def base() -> dict[str, Any]:
    return sample_context(ComposeDocType.CI).model_dump(mode="json")


@pytest.mark.parametrize(
    "path",
    [
        "doc_number",
        "doc_type",
        "master.subject",
        "master.seller.name",
        "master.bank.iban",
        "master.lc.amount",
        "master.currency",
        "master.totals.total",
        "master.lines.0.amount",
        "master.lines.1.unit_price",
        "master.lines.0.discount",
        "master.buyer.id",
        "master.signatory.membership_id",
        "master.letterhead_lines",
        "master.pi_number",
        "Master.payment_terms",
        "master..x",
        "",
    ],
)
def test_paths_that_are_never_changed_here(path: str) -> None:
    assert not ov.allowed(path)
    with pytest.raises(ov.OverrideError) as exc:
        ov.apply(base(), {path: "x"})
    assert exc.value.code == "override_path"


@pytest.mark.parametrize(
    "path",
    [
        "doc_date",
        "goods_description",
        "master.payment_terms",
        "master.consignee_lines",
        "master.lines.0.marks",
        "master.lines.1.hs_code",
        "master.buyer.name",
        "master.booking.vessel_name",
    ],
)
def test_paths_a_person_may_change(path: str) -> None:
    assert ov.allowed(path)


def test_apply_sets_values_without_touching_the_base() -> None:
    data = base()
    out = ov.apply(data, {"master.lines.0.marks": "NEW", "master.payment_terms": "CAD"})
    assert out["master"]["lines"][0]["marks"] == "NEW"
    assert out["master"]["payment_terms"] == "CAD"
    assert data["master"]["lines"][0]["marks"] == "RSC/HAM/1-100"


def test_a_null_field_counts_as_existing_but_a_missing_index_does_not() -> None:
    data = base()
    assert data["master"]["lines"][1]["marks"] is None
    assert ov.apply(data, {"master.lines.1.marks": "X"})["master"]["lines"][1]["marks"] == "X"
    with pytest.raises(ov.OverrideError) as exc:
        ov.apply(data, {"master.lines.9.marks": "X", "master.nope": 1})
    assert exc.value.code == "override_unknown"
    assert exc.value.paths == ["master.lines.9.marks", "master.nope"]


def test_validated_names_the_bad_paths() -> None:
    bad = ov.apply(base(), {"master.lines.0.quantity": "lots"})
    with pytest.raises(ov.OverrideError) as exc:
        ov.validated(bad)
    assert exc.value.code == "override_invalid"
    assert exc.value.paths == ["master.lines.0.quantity"]
    ok = ov.validated(ov.apply(base(), {"doc_date": "2026-12-24"}))
    assert ok.doc_date.isoformat() == "2026-12-24"


def test_carried_keeps_what_still_applies() -> None:
    data = base()
    kept, dropped = ov.carried(
        data, {"master.lines.0.marks": "A", "master.lines.5.marks": "B", "master.bank.iban": "C"}
    )
    assert kept == {"master.lines.0.marks": "A"}
    assert dropped == ["master.bank.iban", "master.lines.5.marks"]


def test_changes_and_diff() -> None:
    before = base()
    after = ov.apply(before, {"master.lines.0.marks": "NEW"})
    changes = ov.changes(before, after, {"master.lines.0.marks", "master.payment_terms"})
    assert [(c.path, c.old, c.new) for c in changes] == [
        ("master.lines.0.marks", "RSC/HAM/1-100", "NEW")
    ]
    assert [c.path for c in ov.diff(before, after)] == ["master.lines.0.marks"]
    # Lists of plain values are one leaf.
    flat = ov.flatten(before)
    assert isinstance(flat["master.consignee_lines"], list)
    assert "master.lines.0.description" in flat
