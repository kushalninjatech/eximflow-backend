"""Sign-up approval behind a platform switch (#713, ADR 0705, `/ops/v1`).

The switch `signup_approval_required` (`platform_settings`, default off) decides, when a
workspace is claimed by `POST /workspaces`, whether it starts on hold `pending_approval`
(`WorkspaceCreationService._claim`). This service is the operator side:

- the switch (read, set with an `ops_audit` row); flipping it never touches existing workspaces;
- the list of self-service sign-ups (`tenants.creation_key` set, never the platform workspace or a
  staff-provisioned one) with their state from the hold;
- approve: release the hold and, in that same transaction (`in_txn`, #796), the first
  early-access grant (`EarlyAccessService.ensure_cycle`: the month it runs in), the welcome email
  to the creator through the workspace's outbox, tenant audit + event and `ops_audit`. A failure
  in any of them rolls the release back; the sign-up stays pending and the decision is made again;
- decline: switch the hold to `declined` (its own transaction), queue the decline email to the
  creator through the platform workspace's outbox (the declined workspace's own outbox is held; a
  different tenant, so another transaction; idempotent), then in one transaction schedule the
  deletion through the data-rights machinery (the purge timer still fires while held), tenant audit
  + event and `ops_audit`. A failure after the hold changed leaves the sign-up `declined`; the same
  decline is retried and finishes the remaining steps (ADR 0705).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Literal

from app.core import clock, copy
from app.core.config import Settings
from app.core.constants import ActorType, AuditAction
from app.core.exceptions import ConflictError, NotFoundError
from app.core.platform_ops_constants import (
    OPERATOR_EMAIL_KIND,
    PLATFORM_TENANT_ID,
    SIGNUP_APPROVAL_REQUIRED,
    SIGNUP_APPROVED_EVENT,
    SIGNUP_DECLINED_EVENT,
    SIGNUP_NOT_PENDING_CODE,
    SIGNUP_SETTING_TARGET,
    WORKSPACE_NOT_FOUND_CODE,
    OpsAuditTarget,
    PlatformHold,
    SignupFilter,
    SignupOpsAction,
)
from app.core.record_constants import DIGEST_EMAIL_SUBJECT, NOTIFICATION_EMAIL_KIND
from app.core.tenancy import TenantContext
from app.db.session import DbSession, SessionMaker, system_session, tenant_session
from app.models.tenant import Tenant
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.platform_ops import PlatformOpsRepository
from app.repositories.platform_settings import PlatformSettingsRepository
from app.repositories.reliability import OutboxRepository
from app.repositories.signup_approval import SignupDecision, SignupRepository
from app.schemas.ops_signups import OpsSignupRead, SignupApprovalSettingRead
from app.schemas.platform_ops import Operator
from app.services.data_rights_service import DataRightsService
from app.services.early_access_service import EarlyAccessService
from app.services.platform_ops_service import PlatformOpsService
from app.services.workspace_hold_service import WorkspaceHoldService

SUBJECT = "tenant"
OPERATOR_LABEL = "operator"
DataRightsFactory = Callable[[TenantContext, DbSession], DataRightsService]

_FILTER_HOLDS: dict[SignupFilter, tuple[PlatformHold | None, ...]] = {
    SignupFilter.PENDING: (PlatformHold.PENDING_APPROVAL,),
    SignupFilter.ACTIVE: (None,),
    SignupFilter.DECLINED: (PlatformHold.DECLINED,),
    SignupFilter.ALL: (PlatformHold.PENDING_APPROVAL, None, PlatformHold.DECLINED),
}


def workspace_not_found() -> NotFoundError:
    return NotFoundError(
        copy.SIGNUP_APPROVAL["not_found"], details={"code": WORKSPACE_NOT_FOUND_CODE}
    )


def not_pending() -> ConflictError:
    return ConflictError(
        copy.SIGNUP_APPROVAL["not_pending"], details={"code": SIGNUP_NOT_PENDING_CODE}
    )


def _status(tenant: Tenant) -> Literal["pending", "active", "declined"]:
    match tenant.platform_hold:
        case PlatformHold.PENDING_APPROVAL.value:
            return "pending"
        case PlatformHold.DECLINED.value:
            return "declined"
        case _:
            return "active"


def _when(value: object) -> datetime | None:
    return datetime.fromisoformat(value) if isinstance(value, str) else None


def _read(tenant: Tenant, email: str | None, decision: SignupDecision | None) -> OpsSignupRead:
    status = _status(tenant)
    details = decision.details if decision is not None else {}
    declined = status == "declined"
    note = details.get("reason") if declined else details.get("note")
    return OpsSignupRead(
        tenant_id=tenant.id,
        name=tenant.name,
        country=tenant.country,
        base_currency=tenant.base_currency,
        trade_roles=list(tenant.trade_roles),
        created_at=tenant.created_at,
        creator_email=email,
        status=status,
        decided_at=decision.at if decision is not None else None,
        decision_note=note if isinstance(note, str) else None,
        deletion_scheduled_for=(_when(details.get("deletion_scheduled_for")) if declined else None),
    )


def _system(tenant_id: uuid.UUID, operator: Operator | None = None) -> TenantContext:
    return TenantContext(
        tenant_id=tenant_id,
        actor_type=ActorType.SYSTEM,
        request_id=operator.request_id if operator else None,
    )


class SignupApprovalService:
    def __init__(
        self,
        sessions: SessionMaker,
        settings: Settings,
        data_rights: DataRightsFactory,
    ) -> None:
        self._sessions = sessions
        self._settings = settings
        self._data_rights = data_rights
        self._holds = WorkspaceHoldService(sessions)

    # ------------------------------------------------------------ the switch

    async def get_setting(self) -> SignupApprovalSettingRead:
        async with system_session(self._sessions) as s:
            repo = PlatformSettingsRepository(s)
            row = await repo.get(SIGNUP_APPROVAL_REQUIRED)
            if row is None:
                return SignupApprovalSettingRead(required=False)
            return SignupApprovalSettingRead(
                required=await repo.get_bool(SIGNUP_APPROVAL_REQUIRED, False),
                updated_at=row.updated_at,
                updated_by_email=await SignupRepository(s).email_of(row.updated_by),
            )

    async def set_setting(self, operator: Operator, required: bool) -> SignupApprovalSettingRead:
        async with system_session(self._sessions) as s:
            repo = PlatformSettingsRepository(s)
            before = await repo.get_bool(SIGNUP_APPROVAL_REQUIRED, False)
            row = await repo.set(SIGNUP_APPROVAL_REQUIRED, {"value": required}, operator.user_id)
            await PlatformOpsService.audit(
                PlatformOpsRepository(s),
                actor=operator,
                action=SignupOpsAction.SETTING_CHANGED,
                target_type=SIGNUP_SETTING_TARGET,
                target_id=SIGNUP_APPROVAL_REQUIRED,
                details={"required": required, "previous": before},
            )
            return SignupApprovalSettingRead(
                required=required, updated_at=row.updated_at, updated_by_email=operator.email
            )

    # ------------------------------------------------------------ the list

    async def list(self, status: SignupFilter, *, limit: int) -> list[OpsSignupRead]:
        """Sign-ups newest first with the latest decision on each."""
        async with system_session(self._sessions) as s:
            repo = SignupRepository(s)
            rows = await repo.signups(_FILTER_HOLDS[status], limit=limit)
            decisions = await repo.decisions([t.id for t, _ in rows])
            return [_read(t, email, decisions.get(t.id)) for t, email in rows]

    async def _one(self, tenant_id: uuid.UUID) -> OpsSignupRead:
        async with system_session(self._sessions) as s:
            repo = SignupRepository(s)
            found = await repo.signup(tenant_id)
            if found is None:
                raise workspace_not_found()
            decisions = await repo.decisions([tenant_id])
            return _read(found[0], found[1], decisions.get(tenant_id))

    async def _target(self, tenant_id: uuid.UUID) -> tuple[Tenant, str | None]:
        """A self-service sign-up an operator may decide on; 404 for anything else (an unknown
        or deleted workspace, the platform's, a staff-provisioned one)."""
        async with system_session(self._sessions) as s:
            found = await SignupRepository(s).signup(tenant_id)
        if found is None or found[0].id == PLATFORM_TENANT_ID:
            raise workspace_not_found()
        return found

    # ------------------------------------------------------------ decisions

    async def approve(
        self, operator: Operator, tenant_id: uuid.UUID, note: str | None
    ) -> OpsSignupRead:
        tenant, email = await self._target(tenant_id)
        ctx = _system(tenant_id, operator)

        async def decide(s: DbSession) -> None:
            """Everything the approval writes, in the hold's own transaction: a failure in any
            step (the `ops_audit` row included) rolls the release back, and the decision can be
            made again."""
            # The first grant: the hold is gone (flushed), so this starts the plan and posts the
            # month it runs in (a pending workspace never got a subscription row).
            await EarlyAccessService.on(ctx, s).ensure_cycle()
            if email is not None and tenant.created_by_user_id is not None:
                await OutboxRepository(s).enqueue(
                    tenant_id=tenant_id,
                    kind=NOTIFICATION_EMAIL_KIND,
                    payload={
                        "to": email,
                        "subject": copy.SIGNUP_APPROVAL["welcome_subject"],
                        "body_text": copy.SIGNUP_APPROVAL["welcome_body"].format(
                            workspace=tenant.name, url=self._settings.web_app_url
                        ),
                        "summary": copy.SIGNUP_APPROVAL["welcome_summary"].format(
                            workspace=tenant.name
                        ),
                    },
                    idempotency_key=f"signup-approved:{tenant_id}",
                    now=clock.now(),
                    subject_type=DIGEST_EMAIL_SUBJECT,
                    subject_id=tenant.created_by_user_id,
                )
            await self._record(
                s, ctx, SIGNUP_APPROVED_EVENT, copy.SIGNUP_APPROVAL["approved_line"], tenant_id
            )
            await PlatformOpsService.audit(
                PlatformOpsRepository(s),
                actor=operator,
                action=SignupOpsAction.APPROVED,
                target_type=OpsAuditTarget.WORKSPACE,
                target_id=str(tenant_id),
                details={"note": note},
            )

        try:
            await self._holds.release(
                tenant_id,
                expected=PlatformHold.PENDING_APPROVAL,
                note=note,
                actor_label=operator.email,
                in_txn=decide,
            )
        except ConflictError as exc:
            raise _translate(exc) from exc
        except NotFoundError as exc:
            raise workspace_not_found() from exc
        return await self._one(tenant_id)

    async def decline(self, operator: Operator, tenant_id: uuid.UUID, reason: str) -> OpsSignupRead:
        tenant, email = await self._target(tenant_id)
        # A decline that stopped after the hold changed (the deletion not scheduled) is retried:
        # the hold stays as it is and the remaining steps run.
        resume = tenant.platform_hold == PlatformHold.DECLINED.value
        if not resume:
            try:
                await self._holds.switch(
                    tenant_id,
                    expected=PlatformHold.PENDING_APPROVAL,
                    new=PlatformHold.DECLINED,
                    reason=reason,
                    actor_label=operator.email,
                )
            except ConflictError as exc:
                raise _translate(exc) from exc
            except NotFoundError as exc:
                raise workspace_not_found() from exc
        # The email goes first: it is idempotent (one key), so a retry after a later failure
        # queues nothing twice, and a failure here leaves the decline retryable.
        if email is not None:
            platform = _system(PLATFORM_TENANT_ID, operator)
            async with tenant_session(platform, self._sessions) as s:
                await OutboxRepository(s).enqueue(
                    tenant_id=PLATFORM_TENANT_ID,
                    kind=OPERATOR_EMAIL_KIND,
                    payload={
                        "to": email,
                        "subject": copy.SIGNUP_APPROVAL["decline_subject"],
                        "body_text": copy.SIGNUP_APPROVAL["decline_body"].format(
                            workspace=tenant.name,
                            reason=reason,
                            days=self._settings.workspace_delete_grace_days,
                            support=self._settings.support_inbox_address,
                        ),
                        "summary": copy.SIGNUP_APPROVAL["decline_summary"].format(
                            workspace=tenant.name
                        ),
                    },
                    idempotency_key=f"signup-declined:{tenant_id}",
                    now=clock.now(),
                    subject_type=SUBJECT,
                    subject_id=tenant_id,
                )
        ctx = _system(tenant_id, operator)
        async with tenant_session(ctx, self._sessions) as s:
            rights = self._data_rights(ctx, s)
            if resume:
                try:
                    await rights.current_delete()
                except NotFoundError:
                    pass
                else:
                    raise not_pending()  # declined and the deletion is scheduled: done already
            try:
                scheduled = await rights.schedule_delete_by_platform(reason)
            except ConflictError as exc:
                # `delete_already_scheduled`: a parallel retry finished the decline. Leave this
                # transaction without a second audit, event or `ops_audit` row.
                raise not_pending() from exc
            await self._record(
                s, ctx, SIGNUP_DECLINED_EVENT, copy.SIGNUP_APPROVAL["declined_line"], tenant_id
            )
            await PlatformOpsService.audit(
                PlatformOpsRepository(s),
                actor=operator,
                action=SignupOpsAction.DECLINED,
                target_type=OpsAuditTarget.WORKSPACE,
                target_id=str(tenant_id),
                details={
                    "reason": reason,
                    "deletion_scheduled_for": (
                        scheduled.scheduled_for.isoformat() if scheduled.scheduled_for else None
                    ),
                },
            )
        return await self._one(tenant_id)

    @staticmethod
    async def _record(
        s: DbSession, ctx: TenantContext, event: str, line: str, tenant_id: uuid.UUID
    ) -> None:
        """The tenant's audit row and domain event; the operator and the reason stay in
        `ops_audit`."""
        await AuditRepository(s).record(
            ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=tenant_id,
            summary=line,
            changes={"by": copy.WORKSPACE_HOLD_ACTOR},
        )
        await EventRepository(s).append(
            ctx, type=event, subject_type=SUBJECT, subject_id=tenant_id, payload={}
        )


def _translate(exc: ConflictError) -> ConflictError:
    """The hold service's 409 `workspace_not_held` is `signup_not_pending` here."""
    del exc
    return not_pending()
