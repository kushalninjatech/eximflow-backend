"""`adopt_rule` approvals (ADR 0058): approving one accepts the rule suggestion it points at,
rejecting rejects it. Accepting a rule changes required documents, so it needs the same
permission as the Rule packs screen (`settings:manage`), not just `approvals:decide`."""

from __future__ import annotations

from app.core import copy
from app.core.approval_constants import ActionType
from app.core.exceptions import ConflictError, PermissionDeniedError
from app.core.permissions import Permission
from app.core.rules_constants import RuleSuggestionStatus
from app.schemas.auth import CurrentUser
from app.schemas.rule_pack import RuleSuggestionAccept, RuleSuggestionReject
from app.services.approval_service import InternalDecision
from app.services.rule_pack_service import RulePackService


class RuleSuggestionApplier:
    def __init__(self, rules: RulePackService) -> None:
        self._rules = rules

    async def apply(self, decision: InternalDecision, actor: CurrentUser) -> None:
        if decision.action_type is not ActionType.ADOPT_RULE or decision.subject_id is None:
            raise ConflictError(copy.APPROVAL_ERRORS["no_applier"])
        if Permission.SETTINGS_MANAGE not in actor.permissions:
            raise PermissionDeniedError("You don't have permission to do that.")
        suggestion = await self._rules.get_suggestion(decision.subject_id)
        if suggestion.status is not RuleSuggestionStatus.PROPOSED:
            return  # already decided on the Rule packs screen
        if decision.approved:
            await self._rules.accept_suggestion(
                suggestion.id, RuleSuggestionAccept(note="Approved in Approvals")
            )
        else:
            await self._rules.reject_suggestion(
                suggestion.id, RuleSuggestionReject(reason="Rejected in Approvals")
            )
