"""Legalisation rules without a database (ADR 0361): default chains from the buyer's rules, the
derived job status, fee totals, the reminder date and the step moves. Synthetic data."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.core import copy
from app.core.execution_constants import Legalisation
from app.core.legalisation_constants import (
    DEFAULT_CHAINS,
    STEP_TRANSITIONS,
    JobStatus,
    LegalisationStep,
    StepStatus,
    timer_key,
)
from app.models.legalisation import LegalisationStepRow
from app.services.legalisation_service import (
    default_chain,
    fees_total,
    job_status,
    reminder_due,
)

K = LegalisationStep


def row(
    status: str = "pending", fee: str | None = None, currency: str | None = None
) -> LegalisationStepRow:
    return LegalisationStepRow(
        position=1,
        kind="notary",
        status=status,
        fee_amount=None if fee is None else Decimal(fee),
        fee_currency=currency,
    )


# ---------------------------------------------------------------- default chains


def test_ac1_default_chain_from_buyer_rule() -> None:
    assert default_chain(["CI"], {"CI": "embassy"}) == [
        K.CHAMBER_OF_COMMERCE,
        K.MINISTRY_OF_FOREIGN_AFFAIRS,
        K.EMBASSY,
    ]
    assert default_chain(["CI"], {"CI": "consulate"}) == [
        K.CHAMBER_OF_COMMERCE,
        K.MINISTRY_OF_FOREIGN_AFFAIRS,
        K.CONSULATE,
    ]
    assert default_chain(["COO"], {"COO": "chamber_of_commerce"}) == [K.CHAMBER_OF_COMMERCE]
    assert default_chain(["CI"], {"CI": "apostille"}) == [K.NOTARY, K.APOSTILLE]
    assert default_chain(["CI"], {"CI": "notary"}) == [K.NOTARY]


def test_default_chain_merges_documents_in_order_without_repeats() -> None:
    rules = {"CI": "embassy", "COO": "chamber_of_commerce", "PL": "apostille"}
    assert default_chain(["COO", "CI", "PL"], rules) == [
        K.CHAMBER_OF_COMMERCE,
        K.MINISTRY_OF_FOREIGN_AFFAIRS,
        K.EMBASSY,
        K.NOTARY,
        K.APOSTILLE,
    ]


@pytest.mark.parametrize("rule", [None, "none", "", "unheard_of"])
def test_no_rule_that_asks_for_legalisation_gives_no_chain(rule: str | None) -> None:
    assert default_chain(["CI"], {"CI": rule}) == []
    assert default_chain(["CI"], {}) == []
    assert default_chain([], {"CI": "embassy"}) == []


def test_every_buyer_rule_value_but_none_has_a_chain_of_known_steps() -> None:
    asked = {v.value for v in Legalisation} - {"none"}
    assert set(DEFAULT_CHAINS) == asked
    assert all(DEFAULT_CHAINS[v] for v in asked)
    # The rule's own enum is untouched; the step enum adds the two kinds.
    assert {s.value for s in LegalisationStep} == asked | {"ministry_of_foreign_affairs", "other"}


# ---------------------------------------------------------------- status and fees


def test_ac2_step_order_and_status() -> None:
    s = StepStatus
    assert job_status([s.PENDING, s.PENDING]) is JobStatus.PENDING
    assert job_status([s.SUBMITTED, s.PENDING]) is JobStatus.IN_PROGRESS
    assert job_status([s.DONE, s.PENDING]) is JobStatus.IN_PROGRESS
    assert job_status([s.DONE, s.REJECTED, s.PENDING]) is JobStatus.BLOCKED
    assert job_status([s.DONE, s.DONE]) is JobStatus.DONE
    assert job_status([s.DONE]) is JobStatus.DONE
    assert job_status([s.PENDING.value, s.DONE.value]) is JobStatus.IN_PROGRESS


def test_pack_chain_wins_over_the_buyer_rule() -> None:
    pack = [K.NOTARY, K.EMBASSY, K.NOTARY]
    assert default_chain(["CI"], {"CI": "embassy"}, pack) == [K.NOTARY, K.EMBASSY]
    assert default_chain(["CI"], {}, pack) == [K.NOTARY, K.EMBASSY]
    assert default_chain(["CI"], {"CI": "notary"}, []) == [K.NOTARY]


def test_rejection_only_follows_a_submission() -> None:
    s = StepStatus
    assert s.REJECTED not in STEP_TRANSITIONS[s.PENDING]
    assert s.REJECTED in STEP_TRANSITIONS[s.SUBMITTED]


def test_step_moves() -> None:
    s = StepStatus
    assert STEP_TRANSITIONS[s.PENDING] == {s.SUBMITTED}
    assert s.DONE not in STEP_TRANSITIONS[s.PENDING]
    assert s.DONE in STEP_TRANSITIONS[s.SUBMITTED]
    assert s.SUBMITTED in STEP_TRANSITIONS[s.REJECTED]
    assert STEP_TRANSITIONS[s.DONE] == {s.SUBMITTED}


def test_ac3_fees_total() -> None:
    assert fees_total([]) is None
    assert fees_total([row(), row()]) is None
    assert fees_total([row(fee="1500.00", currency="INR")]) == (Decimal("1500.00"), "INR")
    assert fees_total(
        [row(fee="1500.00", currency="INR"), row(), row(fee="250.50", currency="INR")]
    ) == (Decimal("1750.50"), "INR")
    assert fees_total([row(fee="1500", currency="INR"), row(fee="40", currency="USD")]) is None
    assert fees_total([row(fee="0", currency="INR")]) == (Decimal(0), "INR")


# ---------------------------------------------------------------- the reminder


NOW = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


def test_ac4_needed_by_timer_task() -> None:
    today = NOW.date()
    # 10 days away: three days before, at the start of the day.
    assert reminder_due(date(2026, 12, 11), today, NOW) == datetime(2026, 12, 8, tzinfo=UTC)
    # Inside the three days: now.
    assert reminder_due(date(2026, 12, 3), today, NOW) == NOW
    assert reminder_due(date(2026, 12, 1), today, NOW) == NOW
    # Already late: nothing to remind about.
    assert reminder_due(date(2026, 11, 30), today, NOW) is None


def test_the_timer_key_names_job_and_date() -> None:
    job = uuid.UUID("01936f1e-0000-7000-8000-000000000001")
    assert timer_key(job, "2026-12-11") == f"legalisation:{job}:needed_by:2026-12-11"
    assert timer_key(job, "2026-12-12") != timer_key(job, "2026-12-11")


# ---------------------------------------------------------------- copy


def test_copy_never_says_agent_and_labels_every_kind() -> None:
    texts = [*copy.LEGALISATION.values(), *copy.LEGALISATION_EVENTS.values()]
    assert not [t for t in texts if "agent" in t.lower()]
    assert set(copy.LEGALISATION_STEP_LABELS) == {s.value for s in LegalisationStep}
    assert "legalisation.needed_by" in copy.TIMER_KIND_LABELS
