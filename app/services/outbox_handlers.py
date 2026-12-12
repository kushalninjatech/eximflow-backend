"""Handlers for approved actions that are not messages (`approval.<action_type>` outbox items).

The dispatcher claims such an item, runs the handler registered for its kind in the claim
transaction (inside a savepoint), and records it as done. These are internal effects (mark a
document issued, select a freight quote and draft its booking request), so nothing crosses the
network. A handler raising a
`ConflictError` refuses the action (the item fails visibly with `refused`); any other error leaves
the item pending for a retry. Handlers must be idempotent: an item can be dispatched twice after a
crash.

Post-send hooks (ADR 0750) are the message-side counterpart: a feature registers a hook for its
approval `subject_type`, and the dispatcher calls it after the approved message is delivered, in
the `mark_sent` transaction (inside a savepoint). A hook failure never un-sends the message: it is
logged and recorded as an `outbox.sent_hook_failed` event. Hooks must be idempotent and must not
call the network.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from app.core.approval_constants import ActionType, action_spec
from app.core.tenancy import TenantContext
from app.models.approval import Approval
from app.models.outbox import OutboxItem
from app.repositories.approval import ApprovalRepositories
from app.services.compose.finalize import handle_finalize
from app.services.freight.selection import handle_select_freight_quote
from app.services.purser.quotation_handler import handle_purser_quotation  # --- #632
from app.services.realisation_request_sent import mark_request_sent  # --- #291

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
    registry.register(  # --- #632 Purser's drafted quotation
        action_spec(ActionType.CHANGE_BUYER_COMMITMENT).outbox_kind, handle_purser_quotation
    )
    return registry


action_registry = default_action_registry()


SentHook = Callable[[TenantContext, ApprovalRepositories, Approval, OutboxItem], Awaitable[None]]


class SentHookRegistry:
    """Post-send hooks keyed by approval `subject_type` (ADR 0750)."""

    def __init__(self) -> None:
        self._hooks: dict[str, SentHook] = {}

    def register(self, subject_type: str, hook: SentHook) -> None:
        if subject_type in self._hooks:
            raise ValueError(f"a sent hook for {subject_type!r} is already registered")
        self._hooks[subject_type] = hook

    def get(self, subject_type: str) -> SentHook | None:
        return self._hooks.get(subject_type)

    def subject_types(self) -> frozenset[str]:
        return frozenset(self._hooks)


def default_sent_hooks() -> SentHookRegistry:
    registry = SentHookRegistry()
    # Features register their hooks below, each in its own append-only `# --- #<issue>` block.
    # --- #291 rrq letter: the request becomes `sent` when its approved letter is delivered
    registry.register("realisation_request", mark_request_sent)
    # --- end #291 rrq letter
    return registry


sent_hooks = default_sent_hooks()
