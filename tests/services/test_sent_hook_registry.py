"""Post-send hook registry (#746, ADR 0750), hermetic: one hook per subject type, lookups."""

from __future__ import annotations

import pytest

from app.core.tenancy import TenantContext
from app.models.approval import Approval
from app.models.outbox import OutboxItem
from app.repositories.approval import ApprovalRepositories
from app.services.outbox_handlers import SentHookRegistry, default_sent_hooks, sent_hooks


async def _hook(
    ctx: TenantContext, repos: ApprovalRepositories, approval: Approval, item: OutboxItem
) -> None:  # pragma: no cover - never called here
    return None


async def _other(
    ctx: TenantContext, repos: ApprovalRepositories, approval: Approval, item: OutboxItem
) -> None:  # pragma: no cover - never called here
    return None


def test_ac5_register_and_get() -> None:
    registry = SentHookRegistry()
    registry.register("test_subject", _hook)
    assert registry.get("test_subject") is _hook
    assert registry.subject_types() == frozenset({"test_subject"})


def test_ac5_a_second_hook_for_the_same_subject_type_is_refused() -> None:
    registry = SentHookRegistry()
    registry.register("test_subject", _hook)
    with pytest.raises(ValueError, match="test_subject"):
        registry.register("test_subject", _other)
    # The first registration stays.
    assert registry.get("test_subject") is _hook


def test_ac5_unknown_subject_type_has_no_hook() -> None:
    registry = SentHookRegistry()
    assert registry.get("unknown") is None
    assert registry.subject_types() == frozenset()


def test_default_registry_is_a_fresh_registry_each_call() -> None:
    assert default_sent_hooks() is not default_sent_hooks()
    # The module-level registry holds what features registered; never the test subject.
    assert "test_subject" not in sent_hooks.subject_types()
