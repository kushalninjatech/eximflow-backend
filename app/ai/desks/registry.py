"""Which desks this deployment runs (ADR 0211).

AG1 ships the runtime with no desk registered: no case opens anywhere until a desk module
(AG2: documentation, logistics, collections, sales) registers here. Tests register a test-only
desk with `override`.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from app.ai.desks.base import Desk
from app.core.desk_constants import HANDOFF_EVENT, DeskKey


class DeskRegistry:
    def __init__(self, desks: tuple[Desk, ...] = ()) -> None:
        self._desks: dict[DeskKey, Desk] = {}
        for desk in desks:
            self.register(desk)

    def register(self, desk: Desk) -> None:
        if desk.key in self._desks:
            raise ValueError(f"the {desk.key.value} desk is already registered")
        self._desks[desk.key] = desk

    def get(self, key: DeskKey | str) -> Desk | None:
        try:
            return self._desks.get(DeskKey(key))
        except ValueError:
            return None

    def all(self) -> tuple[Desk, ...]:
        return tuple(self._desks.values())

    def opening(self, subject_type: str, event_type: str) -> tuple[Desk, ...]:
        """Desks that open a case on this record when this event happens."""
        return tuple(
            d
            for d in self._desks.values()
            if d.subject_type.value == subject_type and event_type in d.opens_on
        )

    def waking(self, event_type: str) -> tuple[Desk, ...]:
        return tuple(d for d in self._desks.values() if event_type in d.wakes_on)

    def event_types(self) -> frozenset[str]:
        """Every event type some desk opens or wakes on, and handoffs between desks (the event
        hook's subscription; empty with no desk registered)."""
        types: set[str] = set()
        for d in self._desks.values():
            types |= d.opens_on | d.wakes_on
        if self._desks:
            types.add(HANDOFF_EVENT)
        return frozenset(types)

    @contextmanager
    def override(self, *desks: Desk) -> Iterator[DeskRegistry]:
        """Replace the registered desks for the duration (tests)."""
        saved = dict(self._desks)
        self._desks = {}
        try:
            for desk in desks:
                self.register(desk)
            yield self
        finally:
            self._desks = saved


def default_registry() -> DeskRegistry:
    """The desks of this build. AG2 adds its four desks here."""
    registered: list[Desk] = []
    # --- #80 documentation desk
    from app.ai.desks.documentation import DocumentationDesk

    registered.append(DocumentationDesk())
    # --- end #80
    # --- #81 logistics desk
    from app.ai.desks.logistics.desk import LogisticsDesk

    registered.append(LogisticsDesk())
    # --- end #81
    # --- #83 sales desk
    from app.ai.desks.sales import SalesDesk

    registered.append(SalesDesk())
    # --- end #83

    # --- #82 collections desk
    from app.ai.desks.collections import CollectionsDesk

    registered.append(CollectionsDesk())
    # --- end #82
    return DeskRegistry(tuple(registered))


desks = default_registry()
