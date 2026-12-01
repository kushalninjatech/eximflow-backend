"""What the follow-ups workflow may learn from party memory (BUILD_PROMPT §11).

`ConfirmedMemoryFacts` reads the memory module (ADR 0060): party-scoped items that are CONFIRMED
and valid now, whose structured form names one of the fields below. Only confirmed facts may
influence a draft (§11.2: proposed memories are never used); the repository query filters on
status, the adapter re-checks it, and the policy filters on `confirmed` once more (ADR 0063).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol, cast

from app.core import clock
from app.core.purser_constants import MemoryScope, MemoryStatus
from app.repositories.memory import MemoryItemRepository

FactKind = Literal["preferred_channel", "preferred_contact", "language"]


@dataclass(frozen=True, slots=True)
class MemoryFact:
    kind: FactKind
    # channel code, contact id, or language code
    value: str
    # Shown to the person as the reason ("Ravi answers faster on WhatsApp").
    text: str
    confirmed: bool
    # The fact is about one contact; None means about the party as a whole.
    contact_id: uuid.UUID | None = None


class MemoryFactsSource(Protocol):
    async def confirmed_facts(self, party_id: uuid.UUID) -> Sequence[MemoryFact]: ...


class NoMemoryFacts:
    """No facts: decisions come from master data alone (tests, or a tenant without memory)."""

    async def confirmed_facts(self, party_id: uuid.UUID) -> Sequence[MemoryFact]:
        return ()


class StaticMemoryFacts:
    """Facts given up front (tests and local runs)."""

    def __init__(self, facts: dict[uuid.UUID, Sequence[MemoryFact]]) -> None:
        self._facts = facts

    async def confirmed_facts(self, party_id: uuid.UUID) -> Sequence[MemoryFact]:
        return tuple(self._facts.get(party_id, ()))


FACT_KINDS: frozenset[str] = frozenset({"preferred_channel", "preferred_contact", "language"})
MAX_FACTS = 50


def fact_from_item(*, status: str, text: str, structured: dict[str, Any]) -> MemoryFact | None:
    """A memory item's structured form -> a follow-up fact; None when it isn't one we use.

    `{"field": "preferred_channel", "value": "whatsapp", "contact_id": "<uuid>"?}`."""
    if status != MemoryStatus.CONFIRMED.value:
        return None
    field_name = structured.get("field")
    value = structured.get("value")
    if field_name not in FACT_KINDS or not isinstance(value, str) or not value.strip():
        return None
    contact: uuid.UUID | None = None
    raw_contact = structured.get("contact_id")
    if field_name == "preferred_contact":
        raw_contact = raw_contact or value
    if raw_contact is not None:
        try:
            contact = uuid.UUID(str(raw_contact))
        except ValueError:
            return None
    return MemoryFact(
        kind=cast(FactKind, field_name),
        value=value.strip()[:64],
        text=text[:300],
        confirmed=True,
        contact_id=contact,
    )


class ConfirmedMemoryFacts:
    """The memory module's adapter: confirmed, currently valid, party-scoped items only."""

    def __init__(self, items: MemoryItemRepository) -> None:
        self._items = items

    async def confirmed_facts(self, party_id: uuid.UUID) -> Sequence[MemoryFact]:
        rows = await self._items.confirmed_in_scopes(
            [(MemoryScope.PARTY.value, party_id, None)], now=clock.now(), limit=MAX_FACTS
        )
        facts: list[MemoryFact] = []
        for row in rows:
            fact = fact_from_item(status=row.status, text=row.text, structured=row.structured)
            if fact is not None:
                facts.append(fact)
        return tuple(facts)
