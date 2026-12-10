"""Approval guards, outbox action handlers and timer handlers drafting and follow-ups register."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.core.approval_constants import ActionType
from app.core.compose_constants import ComposeDocType, FollowUpTimer
from app.core.shipment_constants import TimerKind
from app.models.approval import Approval
from app.services.approval_guards import ApprovalGuards, default_guards
from app.services.compose.finalize import finalize_guard, handle_finalize
from app.services.compose.sample import sample_context
from app.services.compose_service import context_sha256, safe_name
from app.services.freight.selection import handle_select_freight_quote
from app.services.outbox_handlers import ActionHandlerRegistry, default_action_registry
from app.services.timer_handlers import default_registry


async def test_guards_run_only_for_their_action() -> None:
    seen: list[str] = []

    async def guard(ctx: Any, repos: Any, approval: Approval) -> None:
        seen.append(approval.action_type)

    guards = ApprovalGuards()
    guards.register(ActionType.FINALIZE_DOCUMENT, guard)
    await guards.check(None, None, Approval(action_type="send_message"))  # type: ignore[arg-type]
    await guards.check(None, None, Approval(action_type="finalize_document"))  # type: ignore[arg-type]
    assert seen == ["finalize_document"]


async def test_the_finalize_guard_ignores_other_actions() -> None:
    await finalize_guard(None, None, Approval(action_type="send_message", subject_id=uuid.uuid4()))  # type: ignore[arg-type]
    await finalize_guard(None, None, Approval(action_type="finalize_document", subject_id=None))  # type: ignore[arg-type]


async def test_finalize_handler_ignores_items_without_a_document() -> None:
    from app.models.outbox import OutboxItem

    await handle_finalize(None, None, OutboxItem(payload={"summary": "x"}))  # type: ignore[arg-type]


def test_default_registrations() -> None:
    assert default_guards()._guards[ActionType.FINALIZE_DOCUMENT] == [finalize_guard]
    actions = default_action_registry()
    assert actions.kinds() == frozenset(
        {
            "approval.finalize_document",
            "approval.select_freight_quote",
            "approval.change_buyer_commitment",  # Purser's drafted quotation (#632)
        }
    )
    assert actions.get("approval.finalize_document") is handle_finalize
    assert actions.get("approval.select_freight_quote") is handle_select_freight_quote
    assert actions.get("approval.move_money") is None
    timers = default_registry()
    assert timers.kinds() >= {
        TimerKind.CUTOFF_REMINDER.value,
        FollowUpTimer.STEP.value,
        FollowUpTimer.COMMITMENT_DUE.value,
        FollowUpTimer.MISSING_DOCUMENTS.value,
    }


def test_action_handlers_register_once() -> None:
    registry = ActionHandlerRegistry()
    registry.register("approval.x", handle_finalize)
    with pytest.raises(ValueError, match="already registered"):
        registry.register("approval.x", handle_finalize)


def test_context_hash_and_file_names() -> None:
    ctx = sample_context(ComposeDocType.CI)
    assert context_sha256(ctx) == context_sha256(ctx.model_copy())
    assert context_sha256(ctx) != context_sha256(ctx.model_copy(update={"doc_number": "other"}))
    assert safe_name(ComposeDocType.CI, "INV/26-27/0001", ".pdf") == "CI-INV-26-27-0001.pdf"
    assert safe_name(ComposeDocType.PL, "///", ".html") == "PL-document.html"
