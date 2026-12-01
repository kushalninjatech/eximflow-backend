"""What the follow-ups workflow may learn from party memory (BUILD_PROMPT §11).

Memory is built by another module in parallel; this is the port it plugs into. Only CONFIRMED
facts may influence a draft (§11.2: proposed memories are never used), and the policy filters on
`confirmed` again, so an adapter that returns a proposed fact by mistake changes nothing.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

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
    """Until the memory module is merged: no facts, decisions come from master data alone.
    TODO(verify): swap for the memory module's adapter when it lands."""

    async def confirmed_facts(self, party_id: uuid.UUID) -> Sequence[MemoryFact]:
        return ()


class StaticMemoryFacts:
    """Facts given up front (tests and local runs)."""

    def __init__(self, facts: dict[uuid.UUID, Sequence[MemoryFact]]) -> None:
        self._facts = facts

    async def confirmed_facts(self, party_id: uuid.UUID) -> Sequence[MemoryFact]:
        return tuple(self._facts.get(party_id, ()))
