"""How desk cases and turns read on screen (AI-10, AI-11): labels for every status, trigger,
outcome, provenance and reason; never the word "agent" (CLAUDE.md rule 7)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from app.core import copy
from app.core.desk_constants import (
    CandidateOutcome,
    DeskCaseStatus,
    DeskKey,
    Provenance,
    TurnStatus,
    TurnTrigger,
)
from app.models.desk import DeskTurn
from app.services.desk_case_service import _reason_label, item_read, turn_read

NOW = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)


def test_every_value_has_a_label_and_none_says_agent() -> None:
    tables = {
        "desk": (DeskKey, copy.DESK_NAMES),
        "status": (DeskCaseStatus, copy.DESK_CASE_STATUS_LABELS),
        "turn": (TurnStatus, copy.DESK_TURN_STATUS_LABELS),
        "trigger": (TurnTrigger, copy.DESK_TRIGGER_LABELS),
        "outcome": (CandidateOutcome, copy.DESK_OUTCOME_LABELS),
        "provenance": (Provenance, copy.DESK_PROVENANCE_LABELS),
    }
    for name, (values, labels) in tables.items():
        assert set(labels) == {v.value for v in values}, name
    texts = [
        *(t for _, labels in tables.values() for t in labels.values()),
        *copy.DESK_REASONS.values(),
        *copy.DESK_ERRORS.values(),
        *copy.DESK_ACTIVITY.values(),
    ]
    assert all("agent" not in t.lower() for t in texts)


@pytest.mark.parametrize("reason", sorted(copy.DESK_REASONS))
def test_reasons_format(reason: str) -> None:
    label = _reason_label(reason)
    assert label
    assert "{" not in label


def test_unknown_reasons_have_no_label() -> None:
    assert _reason_label(None) is None
    assert _reason_label("something_else") is None


def test_a_turn_reads_with_its_labels() -> None:
    case_id, run_id = uuid.uuid4(), uuid.uuid4()
    turn = DeskTurn(
        id=uuid.uuid4(),
        created_at=NOW,
        tenant_id=uuid.uuid4(),
        case_id=case_id,
        desk="logistics",
        seq=3,
        trigger="event",
        trigger_ref={"event_id": "e"},
        status="completed",
        status_reason="over_budget",
        snapshot_hash="a" * 64,
        record_versions=[{"subject_type": "shipment", "subject_id": str(case_id), "version": 4}],
        items=[{"key": "bl", "title": "BL draft", "provenance": "ai_untrusted_input"}],
        candidates=[
            {
                "id": "bl:wait:000000000000",
                "item_key": "bl",
                "kind": "wait",
                "label": "Wait",
                "priority": 100,
                "trigger_provenance": "ai_untrusted_input",
                "until": None,
                "reason": "waiting_on_forwarder",
            }
        ],
        selection={
            "selected": [
                {
                    "candidate_id": "bl:wait:000000000000",
                    "defer_until": None,
                    "reason_code": "other",
                }
            ],
            "note": "Waiting for the forwarder.",
        },
        selection_source="model",
        results=[
            {
                "candidate_id": "bl:wait:000000000000",
                "item_key": "bl",
                "kind": "wait",
                "outcome": "waiting",
                "detail": "waiting_on_forwarder",
                "ref": None,
            }
        ],
        ai_run_id=run_id,
        cost_usd=Decimal("0.00120000"),
        started_at=NOW,
        finished_at=NOW,
    )
    read = turn_read(turn)
    assert (read.trigger_label, read.status_label) == ("Something changed on the record", "Done")
    assert read.reason_label == copy.DESK_REASONS["over_budget"]
    assert read.selection is not None
    assert read.selection.note_label == "Suggested by AI"
    assert read.candidates[0].data == {"until": None, "reason": "waiting_on_forwarder"}
    assert read.results[0].outcome_label == "Waiting"
    assert read.items[0].provenance_label == copy.DESK_PROVENANCE_LABELS["ai_untrusted_input"]


def test_items_default_their_optional_fields() -> None:
    item = item_read({"key": "k", "title": "T"})
    assert (item.priority, item.depends_on, item.provenance) == (
        100,
        [],
        Provenance.DETERMINISTIC,
    )
