"""Onboarding steps computed from the workspace's data (ADR 0119 §2): pure evaluation."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest

from app.core.setup_constants import OnboardingMark, OnboardingState, OnboardingStep
from app.models.onboarding import OnboardingStepMark
from app.repositories.onboarding import OnboardingFacts
from app.services.onboarding_service import CompanyFacts, evaluate, step_data

NOTHING = OnboardingFacts(
    registrations=0,
    bank_accounts=0,
    members=1,
    invitations=0,
    imports_completed=False,
    has_parties=False,
    has_products=False,
    connections=0,
    rule_packs=0,
)
EVERYTHING = OnboardingFacts(
    registrations=2,
    bank_accounts=1,
    members=3,
    invitations=1,
    imports_completed=True,
    has_parties=True,
    has_products=True,
    connections=1,
    rule_packs=4,
)
NEW = CompanyFacts(legal_name=None, registered_address=None, country="ZZ", base_currency="XXX")
SET_UP = CompanyFacts(
    legal_name="Synthetic Exports Pvt Ltd",
    registered_address={"line1": "1 Synthetic Road", "city": "Mumbai", "country": "IN"},
    country="IN",
    base_currency="INR",
)


def mark(step: OnboardingStep, kind: OnboardingMark) -> OnboardingStepMark:
    return OnboardingStepMark(
        tenant_id=uuid.uuid4(),
        step=step.value,
        mark=kind.value,
        marked_by=uuid.uuid4(),
        marked_at=datetime(2026, 12, 2, tzinfo=UTC),
    )


def test_a_new_workspace_has_every_step_pending() -> None:
    out = evaluate(NEW, NOTHING, {})
    assert [s.key for s in out.steps] == list(OnboardingStep)
    assert {s.state for s in out.steps} == {OnboardingState.PENDING}
    assert out.next_step is OnboardingStep.COMPANY
    assert (out.done, out.skipped, out.total, out.finished) == (0, 0, 7, False)
    company = out.steps[0]
    assert company.required
    assert [m.code for m in company.missing] == [
        "company.legal_name",
        "company.address",
        "company.country",
        "company.currency",
    ]
    assert all(m.message for s in out.steps for m in s.missing)
    assert [s.screen for s in out.steps] == [
        "ONB-01", "ONB-01", "ONB-02", "ONB-03", "ONB-04", "ONB-05", "ONB-06"
    ]  # fmt: skip


def test_a_fully_set_up_workspace_is_finished_from_data_alone() -> None:
    out = evaluate(SET_UP, EVERYTHING, {})
    assert {s.state for s in out.steps} == {OnboardingState.DONE}
    assert out.finished
    assert out.next_step is None
    assert out.steps[1].counts == {"registrations": 2}
    assert out.steps[3].counts == {"members": 3, "invitations": 1}


def test_data_wins_over_a_skip_and_a_skip_counts_as_finished() -> None:
    facts = replace(EVERYTHING, connections=0)
    marks = {
        "channels": mark(OnboardingStep.CHANNELS, OnboardingMark.SKIPPED),
        "bank": mark(OnboardingStep.BANK, OnboardingMark.SKIPPED),
    }
    out = evaluate(SET_UP, facts, marks)
    by = {s.key: s for s in out.steps}
    assert by[OnboardingStep.CHANNELS].state is OnboardingState.SKIPPED
    assert by[OnboardingStep.CHANNELS].mark is OnboardingMark.SKIPPED
    assert by[OnboardingStep.BANK].state is OnboardingState.DONE  # an account exists after all
    assert out.finished
    assert (out.done, out.skipped) == (6, 1)


def test_a_completed_mark_without_data_stays_pending() -> None:
    facts = replace(EVERYTHING, bank_accounts=0)  # the account was archived later
    marks = {"bank": mark(OnboardingStep.BANK, OnboardingMark.COMPLETED)}
    out = evaluate(SET_UP, facts, marks)
    bank = next(s for s in out.steps if s.key is OnboardingStep.BANK)
    assert bank.state is OnboardingState.PENDING
    assert out.next_step is OnboardingStep.BANK


@pytest.mark.parametrize(
    ("changes", "ready"),
    [
        ({"members": 2}, True),
        ({"invitations": 1}, True),
        ({}, False),
    ],
)
def test_team_needs_a_colleague_or_an_invitation(changes: dict[str, Any], ready: bool) -> None:
    assert step_data(OnboardingStep.TEAM, SET_UP, replace(NOTHING, **changes)).ready is ready


@pytest.mark.parametrize(
    ("changes", "ready"),
    [
        ({"imports_completed": True}, True),
        ({"has_parties": True, "has_products": True}, True),
        ({"has_parties": True}, False),
        ({"has_products": True}, False),
    ],
)
def test_data_import_needs_an_import_or_parties_and_products(
    changes: dict[str, Any], ready: bool
) -> None:
    assert step_data(OnboardingStep.DATA_IMPORT, SET_UP, replace(NOTHING, **changes)).ready is ready


def test_company_address_needs_a_street_and_city() -> None:
    partial = replace(SET_UP, registered_address={"country": "IN", "city": "Mumbai"})
    assert step_data(OnboardingStep.COMPANY, partial, NOTHING).missing == ("company.address",)
