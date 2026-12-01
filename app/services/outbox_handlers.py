"""Handlers for approved actions that are not messages (`approval.<action_type>` outbox items).

The dispatcher claims such an item, runs the handler registered for its kind in the claim
transaction (inside a savepoint), and records it as done. These are internal effects (mark a
document issued, select a freight quote and draft its booking request), so nothing crosses the
network. A handler raising a
`ConflictError` refuses the action (the item fails visibly with `refused`); any other error leaves
the item pending for a retry. Handlers must be idempotent: an item can be dispatched twice after a
crash.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from app.core.approval_constants import ActionType, action_spec
from app.core.tenancy import TenantContext
from app.models.outbox import OutboxItem
from app.repositories.approval import ApprovalRepositories
from app.services.compose.finalize import handle_finalize
from app.services.freight.selection import handle_select_freight_quote

ActionHandler = Callable[[TenantContext, ApprovalRepositories, OutboxItem], Awaitable[None]]


class ActionHandlerRegistry:
    def __init__(self) -> None:
        self._handlers: dict[str, ActionHandler] = {}

    def register(self, kind: str, handler: ActionHandler) -> None:
        if kind in self._handlers:
            raise ValueError(f"a handler for {kind!r} is already registered")
        self._handlers[kind] = handler

    def get(self, kind: str) -> ActionHandler | None:
        return self._handlers.get(kind)

    def kinds(self) -> frozenset[str]:
        return frozenset(self._handlers)


def default_action_registry() -> ActionHandlerRegistry:
    registry = ActionHandlerRegistry()
    registry.register(action_spec(ActionType.FINALIZE_DOCUMENT).outbox_kind, handle_finalize)
    registry.register(
        action_spec(ActionType.SELECT_FREIGHT_QUOTE).outbox_kind, handle_select_freight_quote
    )
    return registry


action_registry = default_action_registry()
