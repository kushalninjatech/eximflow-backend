"""The memory module's adapter for Follow-ups (ADR 0063): confirmed, structured facts only."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, cast

import pytest

from app.core.purser_constants import MemoryStatus
from app.repositories.memory import MemoryItemRepository, ScopeKey
from app.services.followups.memory import ConfirmedMemoryFacts, fact_from_item


def test_confirmed_channel_fact_is_used() -> None:
    fact = fact_from_item(
        status=MemoryStatus.CONFIRMED.value,
        text="Kiran answers faster on WhatsApp",
        structured={"field": "preferred_channel", "value": "whatsapp"},
    )
    assert fact is not None
    assert (fact.kind, fact.value, fact.confirmed, fact.contact_id) == (
        "preferred_channel",
        "whatsapp",
        True,
        None,
    )


@pytest.mark.parametrize(
    "status", [MemoryStatus.PROPOSED, MemoryStatus.REJECTED, MemoryStatus.EXPIRED]
)
def test_unconfirmed_items_never_become_facts(status: MemoryStatus) -> None:
    assert (
        fact_from_item(
            status=status.value,
            text="x",
            structured={"field": "preferred_channel", "value": "whatsapp"},
        )
        is None
    )


@pytest.mark.parametrize(
    "structured",
    [
        {},
        {"field": "notify_party", "value": "x"},
        {"field": "language", "value": ""},
        {"field": "language", "value": 3},
        {"field": "preferred_contact", "value": "not-a-uuid"},
    ],
)
def test_items_that_are_not_follow_up_facts_are_ignored(structured: dict[str, Any]) -> None:
    assert fact_from_item(status="confirmed", text="x", structured=structured) is None


def test_preferred_contact_value_is_the_contact_id() -> None:
    contact = uuid.uuid4()
    fact = fact_from_item(
        status="confirmed",
        text="Write to Kiran",
        structured={"field": "preferred_contact", "value": str(contact)},
    )
    assert fact is not None
    assert fact.contact_id == contact


def test_language_fact_for_one_contact() -> None:
    contact = uuid.uuid4()
    fact = fact_from_item(
        status="confirmed",
        text="Anna prefers German",
        structured={"field": "language", "value": " de ", "contact_id": str(contact)},
    )
    assert fact is not None
    assert (fact.value, fact.contact_id) == ("de", contact)


@dataclass
class _Row:
    status: str
    text: str
    structured: dict[str, Any]


@dataclass
class _Repo:
    rows: list[_Row]
    calls: list[Sequence[ScopeKey] | None] = field(default_factory=list)

    async def confirmed_in_scopes(
        self, scopes: Sequence[ScopeKey] | None, *, now: datetime, limit: int
    ) -> list[_Row]:
        self.calls.append(scopes)
        return self.rows


async def test_adapter_asks_for_the_party_scope_and_rechecks_status() -> None:
    party = uuid.uuid4()
    repo = _Repo(
        [
            _Row("confirmed", "WhatsApp", {"field": "preferred_channel", "value": "whatsapp"}),
            # A proposed row slipping through the query still changes nothing.
            _Row("proposed", "German", {"field": "language", "value": "de"}),
        ]
    )
    facts = await ConfirmedMemoryFacts(cast(MemoryItemRepository, repo)).confirmed_facts(party)
    assert [f.value for f in facts] == ["whatsapp"]
    assert repo.calls == [[("party", party, None)]]
