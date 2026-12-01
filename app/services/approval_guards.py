"""Approval guards: module-specific conditions checked when a person approves an action.

`ApprovalService.approve` runs the guard registered for the approval's action type, inside the
same transaction, before anything is written. A guard raises a `ConflictError` (409) to refuse,
with a message saying what must change first. Guards run on every approval of that action type,
whatever automation proposed it, so they must let through what isn't theirs.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from app.core.approval_constants import ActionType
from app.core.tenancy import TenantContext
from app.models.approval import Approval
from app.repositories.approval import ApprovalRepositories
from app.services.compose.finalize import finalize_guard
from app.services.payee_checks import payee_guard

ApprovalGuard = Callable[[TenantContext, ApprovalRepositories, Approval], Awaitable[None]]


class ApprovalGuards:
    def __init__(self) -> None:
        self._guards: dict[ActionType, list[ApprovalGuard]] = {}

    def register(self, action: ActionType, guard: ApprovalGuard) -> None:
        self._guards.setdefault(action, []).append(guard)

    async def check(
        self, ctx: TenantContext, repos: ApprovalRepositories, approval: Approval
    ) -> None:
        for guard in self._guards.get(ActionType(approval.action_type), []):
            await guard(ctx, repos, approval)


def default_guards() -> ApprovalGuards:
    guards = ApprovalGuards()
    # A generated document can't be finalized over a blocking discrepancy (ADR 0053).
    guards.register(ActionType.FINALIZE_DOCUMENT, finalize_guard)
    # Money goes only to a verified, not recently changed account of the payee (ADR 0079).
    guards.register(ActionType.MOVE_MONEY, payee_guard)
    return guards


guards = default_guards()
