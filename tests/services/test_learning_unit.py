"""Learning from feedback, pure parts: corrections from diffs, clustering, thresholds."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from app.core.edit_diff import edit_diff
from app.repositories.learning import ApprovalEdit, DiscrepancyFix, FieldFix
from app.services.learning_service import (
    cluster,
    cluster_discrepancies,
    corrections_from_edits,
    corrections_from_fields,
)

AT = datetime(2026, 11, 1, tzinfo=UTC)
PARTY = uuid.UUID("01937000-0000-7000-8000-0000000000b1")


def edit(before: str, after: str, party: uuid.UUID | None = PARTY) -> ApprovalEdit:
    return ApprovalEdit(
        feedback_id=uuid.uuid4(),
        approval_id=uuid.uuid4(),
        party_id=party,
        action_type="send_message",
        diff=edit_diff({"body": before}, {"body": after}),
        at=AT,
    )


def fix(after: str, party: uuid.UUID = PARTY, field: str = "notify.text") -> FieldFix:
    return FieldFix(
        correction_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        document_type="BL_DRAFT",
        party_id=party,
        field_key=field,
        before="Busan Textile Co",
        after=after,
        at=AT,
    )


def test_word_level_edits_become_corrections() -> None:
    cs = corrections_from_edits([edit("Dear Sir, ETD Friday.", "Dear Mr Kim, ETD Friday.")])
    assert [(c.before, c.after) for c in cs] == [("Sir,", "Mr Kim,")]
    assert cs[0].field_key == "body"
    assert not cs[0].keyed_on_after_only


def test_whitespace_only_edits_are_ignored() -> None:
    assert corrections_from_edits([edit("a  b", "a b")]) == []


@pytest.mark.parametrize(("n", "expected"), [(2, 0), (3, 1), (5, 1)])
def test_threshold_of_three_similar_corrections(n: int, expected: int) -> None:
    edits = [edit("Dear Sir, ETD Friday.", "Dear Mr Kim, ETD Friday.") for _ in range(n)]
    patterns = cluster(corrections_from_edits(edits))
    assert len(patterns) == expected
    if expected:
        assert patterns[0].count == n


def test_same_change_for_different_parties_does_not_cluster() -> None:
    edits = [edit("Sir", "Mr Kim", party=uuid.uuid4()) for _ in range(3)]
    assert cluster(corrections_from_edits(edits)) == []


def test_case_and_spacing_differences_still_cluster() -> None:
    edits = [
        edit("Dear Sir", "Dear Mr Kim"),
        edit("Dear SIR", "Dear mr  kim"),
        edit("Dear Sir", "Dear Mr Kim"),
    ]
    assert len(cluster(corrections_from_edits(edits))) == 1


def test_dedupe_key_is_stable_across_runs() -> None:
    def keys() -> set[str]:
        return {p.dedupe_key for p in cluster(corrections_from_fields([fix("Shah & Co. CHA")] * 3))}

    assert keys() == keys()


def test_field_corrections_key_on_the_wanted_value() -> None:
    fixes = [fix("Shah & Co. CHA"), fix("shah & co. cha"), fix("Shah & Co. CHA")]
    patterns = cluster(corrections_from_fields(fixes))
    assert len(patterns) == 1
    assert patterns[0].keyed_on_after_only
    assert patterns[0].field_key == "notify.text"


def test_blank_field_corrections_are_skipped() -> None:
    assert corrections_from_fields([fix("  ")]) == []


def test_structured_diffs_without_ops_key_on_the_new_value() -> None:
    e = ApprovalEdit(
        uuid.uuid4(),
        uuid.uuid4(),
        PARTY,
        "send_document",
        {"attachments": {"from": [], "to": ["a"]}},
        AT,
    )
    cs = corrections_from_edits([e])
    assert cs[0].keyed_on_after_only
    assert cs[0].after == "['a']"


def dfix(shipment: uuid.UUID, source: str | None = "bl_draft") -> DiscrepancyFix:
    return DiscrepancyFix(
        discrepancy_id=uuid.uuid4(),
        shipment_id=shipment,
        destination_country="AE",
        rule_key="consignee.match",
        rule_name="Consignee matches the LC",
        field_key="consignee.name",
        subject_source=source,
        at=AT,
    )


def test_discrepancies_cluster_per_distinct_shipment() -> None:
    same = uuid.uuid4()
    assert cluster_discrepancies([dfix(same), dfix(same), dfix(same)]) == []
    found = cluster_discrepancies([dfix(uuid.uuid4()) for _ in range(3)])
    assert len(found) == 1
    assert found[0].document_type == "BL_DRAFT"
    assert found[0].suggested_rule_key == "learned.consignee.match.ae"


def test_discrepancies_without_a_document_source_are_skipped() -> None:
    assert cluster_discrepancies([dfix(uuid.uuid4(), source=None) for _ in range(3)]) == []
