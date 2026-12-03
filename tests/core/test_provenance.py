"""Provenance scales (ADR 0210 §4.2 and §5.2, ADR 0213). Pure."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core import desk_constants
from app.core.approval_constants import ActionType, RiskFlag
from app.core.autonomy import automatic_content, provenance_flags, untrusted_trigger
from app.core.provenance import (
    AUTOMATIC_CONTENT,
    PROVENANCE_ORDER,
    ContentProvenance,
    Provenance,
    least_trusted,
)


def test_order_is_most_trusted_first() -> None:
    assert PROVENANCE_ORDER[0] is Provenance.PERSON
    assert PROVENANCE_ORDER[-1] is Provenance.AI_UNTRUSTED_INPUT
    assert set(PROVENANCE_ORDER) == set(Provenance)


def test_desk_constants_reexport_the_same_enum() -> None:
    assert desk_constants.Provenance is Provenance
    assert desk_constants.PROVENANCE_ORDER == PROVENANCE_ORDER


@pytest.mark.parametrize(
    ("given_", "expected"),
    [
        ([Provenance.PERSON], Provenance.PERSON),
        ([Provenance.PERSON, Provenance.DETERMINISTIC], Provenance.DETERMINISTIC),
        ([Provenance.EXTERNAL_SYSTEM, Provenance.MASTER_DATA], Provenance.EXTERNAL_SYSTEM),
        (
            [Provenance.AI_TRUSTED_INPUT, Provenance.AI_UNTRUSTED_INPUT, Provenance.PERSON],
            Provenance.AI_UNTRUSTED_INPUT,
        ),
    ],
)
def test_least_trusted_picks_the_latest_in_order(
    given_: list[Provenance], expected: Provenance
) -> None:
    assert least_trusted(given_) is expected


def test_nothing_known_is_untrusted() -> None:
    assert least_trusted([]) is Provenance.AI_UNTRUSTED_INPUT
    assert least_trusted(iter(())) is Provenance.AI_UNTRUSTED_INPUT


@given(st.lists(st.sampled_from(sorted(Provenance)), min_size=1, max_size=8))
def test_property_least_trusted_is_one_of_them_and_no_more_trusted_than_any(
    found: list[Provenance],
) -> None:
    worst = least_trusted(found)
    assert worst in found
    assert all(PROVENANCE_ORDER.index(worst) >= PROVENANCE_ORDER.index(p) for p in found)


def test_only_templates_go_out_on_their_own_in_v1() -> None:
    assert frozenset({ContentProvenance.TEMPLATE}) == AUTOMATIC_CONTENT
    assert automatic_content(ContentProvenance.TEMPLATE)
    for other in (*(c for c in ContentProvenance if c is not ContentProvenance.TEMPLATE), None):
        assert not automatic_content(other)


def test_untrusted_trigger_rules() -> None:
    assert untrusted_trigger(ActionType.SEND_MESSAGE, Provenance.AI_UNTRUSTED_INPUT)
    assert untrusted_trigger(ActionType.SEND_MESSAGE, None)
    assert not untrusted_trigger(ActionType.SEND_MESSAGE, Provenance.DETERMINISTIC)
    # Template reminders may follow an outside trigger (ADR 0210 §5.2).
    assert not untrusted_trigger(ActionType.SEND_REMINDER, Provenance.AI_UNTRUSTED_INPUT)
    # ...but an unstated trigger fails closed for every action, reminders included.
    for action in ActionType:
        assert untrusted_trigger(action, None)


def test_provenance_flags_only_for_stated_provenance() -> None:
    assert provenance_flags(
        ActionType.SEND_MESSAGE, Provenance.AI_UNTRUSTED_INPUT, ContentProvenance.AI_TEXT
    ) == [RiskFlag.UNTRUSTED_TRIGGER.value, RiskFlag.AI_FREE_TEXT.value]
    assert provenance_flags(ActionType.SEND_MESSAGE, None, None) == []
    assert (
        provenance_flags(
            ActionType.SEND_REMINDER, Provenance.AI_UNTRUSTED_INPUT, ContentProvenance.TEMPLATE
        )
        == []
    )
    assert (
        provenance_flags(ActionType.SEND_MESSAGE, Provenance.PERSON, ContentProvenance.PERSON) == []
    )
