"""The getting-started checklist as a pure function of facts (#37)."""

from __future__ import annotations

import pytest

from app.repositories.onboarding import GettingStartedFacts, OnboardingFacts
from app.services.onboarding_service import checklist


def facts(*, members: int = 1, invitations: int = 0) -> OnboardingFacts:
    return OnboardingFacts(
        registrations=0,
        bank_accounts=0,
        members=members,
        invitations=invitations,
        imports_completed=False,
        has_parties=False,
        has_products=False,
        connections=0,
        rule_packs=0,
    )


NONE = GettingStartedFacts(False, False, False, 0)


def test_empty_workspace_has_four_open_items_in_order() -> None:
    c = checklist(facts(), NONE, dismissed=False)
    assert [i.key for i in c.items] == [
        "first_quote",
        "first_shipment",
        "first_document",
        "invite_team",
    ]
    assert [i.screen for i in c.items] == ["QUO-02", "SHP-01", "DOC-01", "SET-06"]
    assert [i.label for i in c.items] == [
        "Send your first quotation",
        "Create your first shipment",
        "Generate your first document",
        "Invite your team",
    ]
    assert (c.done, c.total, c.dismissed) == (0, 4, False)
    assert not any(i.done for i in c.items)


@pytest.mark.parametrize(
    ("key", "extra", "base"),
    [
        ("first_quote", GettingStartedFacts(True, False, False, 0), facts()),
        ("first_shipment", GettingStartedFacts(False, True, False, 0), facts()),
        ("first_document", GettingStartedFacts(False, False, True, 0), facts()),
        ("invite_team", NONE, facts(members=2)),
        ("invite_team", GettingStartedFacts(False, False, False, 1), facts()),
    ],
)
def test_each_fact_marks_only_its_item(
    key: str, extra: GettingStartedFacts, base: OnboardingFacts
) -> None:
    c = checklist(base, extra, dismissed=False)
    assert {i.key for i in c.items if i.done} == {key}
    assert c.done == 1


def test_all_done_and_dismissed_flag_is_passed_through() -> None:
    c = checklist(facts(members=3), GettingStartedFacts(True, True, True, 0), dismissed=True)
    assert (c.done, c.total, c.dismissed) == (4, 4, True)
