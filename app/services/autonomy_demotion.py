"""Automatic demotion of an autonomy policy (ADR 0210 §5.3, ADR 0459).

A critical error, or an outbound-scanner block on an item a policy would have sent on its own,
lowers that exact policy (automation x action type x recipient class) to `always_ask` at once.
Lowering is safe to automate; raising stays a person's act, so nothing here ever raises a level
or touches another policy.

`demote` locks the policy row and re-reads it (`populate_existing`): `propose` may have loaded the
same row earlier without a lock, and the identity map would hand that copy back unlocked. A policy
already at `always_ask` is left alone (no write, no event), which makes demotion idempotent and
safe when two reports race.
"""

from __future__ import annotations

import uuid

from app.core import clock, copy
from app.core.approval_constants import AutonomyLevel, DemotionReason, RejectReasonCode
from app.core.constants import AuditAction
from app.core.tenancy import TenantContext
from app.models.approval import AutonomyPolicy
from app.repositories.approval import ApprovalRepositories

POLICY_SUBJECT = "autonomy_policy"
DEMOTED_EVENT = "automation.demoted"


class AutonomyDemotion:
    def __init__(self, ctx: TenantContext, repos: ApprovalRepositories) -> None:
        self._ctx = ctx
        self._r = repos

    async def demote(
        self,
        policy_id: uuid.UUID,
        *,
        reason: DemotionReason,
        reason_code: RejectReasonCode | None,
        approval_id: uuid.UUID | None,
    ) -> bool:
        """Lower the policy to `always_ask`; True only when this call lowered it."""
        # SELECT ... FOR UPDATE that overwrites any identity-map copy with the locked row (the
        # same as `select(...).with_for_update().execution_options(populate_existing=True)`;
        # services may not build SQL themselves).
        policy = await self._r.session.get(
            AutonomyPolicy, policy_id, with_for_update=True, populate_existing=True
        )
        if policy is None or policy.level == AutonomyLevel.ALWAYS_ASK.value:
            return False
        before = policy.level
        policy.level = AutonomyLevel.ALWAYS_ASK.value
        policy.demoted_at = clock.now()
        policy.demoted_reason = reason.value
        policy.version += 1
        policy.updated_by = self._ctx.actor_id
        await self._r.policies.flush()

        line = copy.ACTIVITY["automation_demoted"].format(
            automation=copy.AUTOMATION_NAMES.get(policy.automation, policy.automation),
            action=copy.ACTION_LABELS.get(policy.action_type, policy.action_type).lower(),
            why=copy.DEMOTION_REASON_LABELS[reason.value],
        )
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=POLICY_SUBJECT,
            subject_id=policy.id,
            summary=line[:500],
            changes={
                "level": {"from": before, "to": policy.level},
                "demoted_reason": {"from": None, "to": reason.value},
                **({"reason_code": {"to": reason_code.value}} if reason_code else {}),
            },
        )
        await self._r.events.append(
            self._ctx,
            type=DEMOTED_EVENT,
            subject_type=POLICY_SUBJECT,
            subject_id=policy.id,
            payload={
                "policy_id": str(policy.id),
                "automation": policy.automation,
                "action_type": policy.action_type,
                "recipient_class": policy.recipient_class,
                "reason": reason.value,
                "reason_code": reason_code.value if reason_code else None,
                "approval_id": str(approval_id) if approval_id else None,
                "line": line,
            },
        )
        return True
