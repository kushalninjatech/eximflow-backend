"""Operator-side AI credits (#711, ADR 0702, `/ops/v1`): the top-up request queue across
workspaces, direct top-ups and adjustments, a workspace's account and ledger, the rate card.

Every balance change goes through `CreditLedger.credit` in the target workspace's own tenant
transaction (as the system, label "operator"); the operator is recorded in `ops_audit` in that
same transaction. The platform workspace and deleted workspaces are never targets.

Listing requests fans out over the active workspaces with one short tenant read each (the
pattern of `ai_cost_report`), capped at `MAX_TENANTS` (5000): fine at early-access scale, to be
replaced by a global queue table beyond that. Responses carry ids, amounts and the reason the
member typed; never business records.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from app.core import clock, copy
from app.core.ai_credits import (
    CreditEntryKind,
    CreditRequestStatus,
    CreditState,
    credit_state,
)
from app.core.constants import ActorType, AuditAction, TenantStatus
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.core.http import ensure_version
from app.core.platform_ops_constants import (
    PLATFORM_TENANT_ID,
    OpsAuditAction,
    OpsAuditTarget,
)
from app.core.tenancy import TenantContext
from app.db.session import DbSession, SessionMaker, system_session, tenant_session
from app.models.ai_credits import AICreditEntry, AICreditRequest
from app.models.tenant import Tenant
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.ai_credit_ops import AICreditOpsRepository
from app.repositories.ai_credits import AICreditRepository
from app.repositories.identity import TenantRepository
from app.repositories.maintenance import MaintenanceRepository
from app.repositories.platform_ops import PlatformOpsRepository
from app.schemas.ai_credits_ops import (
    OpsCreditAccountRead,
    OpsCreditChange,
    OpsCreditEntryRead,
    OpsCreditRateRead,
    OpsCreditRatesRead,
    OpsCreditRequestDecline,
    OpsCreditRequestGrant,
    OpsCreditRequestRead,
    OpsWorkspaceRef,
)
from app.schemas.platform_ops import Operator
from app.services.ai_credit_policy_service import load_effective_policy
from app.services.ai_credit_service import CreditLedger
from app.services.platform_ops_service import PlatformOpsService

MAX_TENANTS = 5000
OPERATOR_LABEL = "operator"
REQUEST_SUBJECT = "ai_credit_request"
RESOLVED_EVENT = "ai_credit_request.resolved"
IDEMPOTENCY_KEY_MAX = 150
WORKSPACE_NOT_FOUND_CODE = "workspace_not_found"


def workspace_not_found() -> NotFoundError:
    return NotFoundError(
        copy.OPS_CREDITS["workspace_not_found"], details={"code": WORKSPACE_NOT_FOUND_CODE}
    )


def request_not_found() -> NotFoundError:
    return NotFoundError(
        copy.OPS_CREDITS["request_not_found"], details={"code": "credit_request_not_found"}
    )


def ops_source_key(idempotency_key: str | None) -> str:
    """`ops:<key>`; a missing, blank or over-long key is 400 `idempotency_key_required`."""
    key = (idempotency_key or "").strip()
    if not key or len(key) > IDEMPOTENCY_KEY_MAX:
        raise BadRequestError(
            copy.OPS_CREDITS["idempotency_key_required"],
            details={"code": "idempotency_key_required"},
        )
    return f"ops:{key}"


def _q(value: Decimal) -> str:
    """An amount for payloads and audit details: no trailing zeros, no exponent."""
    return format(value.normalize(), "f")


def _ref(tenant: Tenant) -> OpsWorkspaceRef:
    return OpsWorkspaceRef(
        tenant_id=tenant.id, name=tenant.name, slug=tenant.slug, country=tenant.country
    )


def _ctx(tenant_id: uuid.UUID, operator: Operator | None) -> TenantContext:
    return TenantContext(
        tenant_id=tenant_id,
        actor_type=ActorType.SYSTEM,
        request_id=operator.request_id if operator else None,
    )


class AICreditOpsService:
    def __init__(self, sessions: SessionMaker) -> None:
        self._sessions = sessions

    # ------------------------------------------------------------ workspaces

    async def _target(self, tenant_id: uuid.UUID) -> OpsWorkspaceRef:
        """A workspace an operator may act on: it exists, is not the platform workspace and
        is not deleted."""
        async with system_session(self._sessions) as s:
            tenant = await TenantRepository(s).get(tenant_id)
            if (
                tenant is None
                or tenant.is_platform
                or tenant.id == PLATFORM_TENANT_ID
                or tenant.status == TenantStatus.DELETED.value
            ):
                raise workspace_not_found()
            return _ref(tenant)

    async def target_by_slug(self, slug: str) -> OpsWorkspaceRef:
        """Same as `_target`, by slug (the command line)."""
        async with system_session(self._sessions) as s:
            tenant = await TenantRepository(s).get_by_slug(slug.strip())
            if tenant is None or tenant.is_platform or tenant.status == TenantStatus.DELETED.value:
                raise workspace_not_found()
            return _ref(tenant)

    # ------------------------------------------------------------ the queue

    @staticmethod
    async def _request_read(
        db: DbSession,
        row: AICreditRequest,
        workspace: OpsWorkspaceRef,
        *,
        emails: dict[uuid.UUID, str] | None = None,
    ) -> OpsCreditRequestRead:
        repo = AICreditOpsRepository(db)
        if emails is None:
            emails = await repo.emails([row.created_by] if row.created_by else [])
        return OpsCreditRequestRead(
            id=row.id,
            workspace=workspace,
            reference=row.reference,
            status=CreditRequestStatus(row.status),
            reason=row.reason,
            balance_at_request=row.balance_at_request,
            balance_now=await repo.balance(),
            created_at=row.created_at,
            requested_by_email=emails.get(row.created_by) if row.created_by else None,
            resolved_at=row.resolved_at,
            resolved_by_label=row.resolved_by_label,
            resolution_note=row.resolution_note,
            granted_amount=row.granted_amount,
            version=row.version,
        )

    async def list_requests(
        self, status: CreditRequestStatus, *, limit: int
    ) -> list[OpsCreditRequestRead]:
        """Requests with `status` across the active workspaces: open oldest first, answered
        newest first."""
        async with system_session(self._sessions) as s:
            ids = await MaintenanceRepository(s).active_tenant_ids(limit=MAX_TENANTS)
            tenants = {
                t.id: t
                for t in await TenantRepository(s).get_many(ids)
                if not t.is_platform and t.id != PLATFORM_TENANT_ID
            }
        out: list[OpsCreditRequestRead] = []
        for tenant_id, tenant in tenants.items():
            async with tenant_session(_ctx(tenant_id, None), self._sessions) as db:
                repo = AICreditOpsRepository(db)
                rows = await repo.requests(status.value, limit=limit)
                if not rows:
                    continue
                emails = await repo.emails([r.created_by for r in rows if r.created_by])
                ref = _ref(tenant)
                out += [await self._request_read(db, r, ref, emails=emails) for r in rows]
        if status is CreditRequestStatus.OPEN:
            out.sort(key=lambda r: (r.created_at, r.id))
        else:
            out.sort(key=lambda r: (r.resolved_at or r.created_at, r.id), reverse=True)
        return out[:limit]

    # ------------------------------------------------------------ grant and decline

    async def _locked_open_request(
        self, db: DbSession, request_id: uuid.UUID, expected_version: int
    ) -> AICreditRequest:
        row = await AICreditOpsRepository(db).request(request_id, lock=True)
        if row is None:
            raise request_not_found()
        # Closed before stale: a second operator racing on the same request is told it was
        # answered (409), not asked to reload (412).
        if row.status != CreditRequestStatus.OPEN.value:
            raise ConflictError(
                copy.OPS_CREDITS["request_closed"], details={"code": "credit_request_closed"}
            )
        ensure_version(expected_version, row.version)
        return row

    async def _resolved(
        self,
        db: DbSession,
        ctx: TenantContext,
        operator: Operator,
        row: AICreditRequest,
        workspace: OpsWorkspaceRef,
        *,
        ops_action: OpsAuditAction,
        details: dict[str, object],
    ) -> OpsCreditRequestRead:
        """Tenant audit row, `ai_credit_request.resolved` and the `ops_audit` row, in the
        caller's transaction."""
        row.resolved_at = clock.now()
        row.resolved_by_label = OPERATOR_LABEL
        row.version += 1
        await db.flush()
        account = await AICreditRepository(db).account()
        granted = row.granted_amount
        await AuditRepository(db).record(
            ctx,
            action=AuditAction.UPDATE,
            subject_type=REQUEST_SUBJECT,
            subject_id=row.id,
            summary=f"AI credit request {row.reference} {row.status}",
            changes={
                "status": row.status,
                "granted_amount": _q(granted) if granted is not None else None,
                "note": row.resolution_note,
            },
        )
        await EventRepository(db).append(
            ctx,
            type=RESOLVED_EVENT,
            subject_type=REQUEST_SUBJECT,
            subject_id=row.id,
            payload={
                "reference": row.reference,
                "status": row.status,
                "granted_amount": _q(granted) if granted is not None else None,
                "balance": _q(account.balance) if account is not None else "0",
                "cycle_credited": _q(account.cycle_credited) if account is not None else "0",
                "requested_by": str(row.created_by) if row.created_by else None,
            },
        )
        await PlatformOpsService.audit(
            PlatformOpsRepository(db),
            actor=operator,
            action=ops_action,
            target_type=OpsAuditTarget.WORKSPACE,
            target_id=str(workspace.tenant_id),
            details={"request_id": str(row.id), **details},
        )
        return await self._request_read(db, row, workspace)

    async def grant_request(
        self,
        operator: Operator,
        tenant_id: uuid.UUID,
        request_id: uuid.UUID,
        body: OpsCreditRequestGrant,
        *,
        expected_version: int,
    ) -> OpsCreditRequestRead:
        workspace = await self._target(tenant_id)
        ctx = _ctx(tenant_id, operator)
        async with tenant_session(ctx, self._sessions) as db:
            row = await self._locked_open_request(db, request_id, expected_version)
            reason = body.note or copy.OPS_CREDITS["default_top_up_reason"].format(
                reference=row.reference
            )
            entry = await CreditLedger.on(ctx, db).credit(
                CreditEntryKind.TOP_UP,
                body.amount,
                source_key=f"request:{row.id}",
                reason=reason,
                actor_label=OPERATOR_LABEL,
                credit_request_id=row.id,
            )
            row.status = CreditRequestStatus.GRANTED.value
            row.granted_amount = entry.amount
            row.resolution_note = body.note
            return await self._resolved(
                db,
                ctx,
                operator,
                row,
                workspace,
                ops_action=OpsAuditAction.CREDIT_REQUEST_GRANTED,
                details={"amount": _q(entry.amount)},
            )

    async def decline_request(
        self,
        operator: Operator,
        tenant_id: uuid.UUID,
        request_id: uuid.UUID,
        body: OpsCreditRequestDecline,
        *,
        expected_version: int,
    ) -> OpsCreditRequestRead:
        workspace = await self._target(tenant_id)
        ctx = _ctx(tenant_id, operator)
        async with tenant_session(ctx, self._sessions) as db:
            row = await self._locked_open_request(db, request_id, expected_version)
            row.status = CreditRequestStatus.DECLINED.value
            row.resolution_note = body.note
            return await self._resolved(
                db,
                ctx,
                operator,
                row,
                workspace,
                ops_action=OpsAuditAction.CREDIT_REQUEST_DECLINED,
                details={},
            )

    # ------------------------------------------------------------ direct change

    async def change(
        self,
        operator: Operator | None,
        tenant_id: uuid.UUID,
        body: OpsCreditChange,
        *,
        idempotency_key: str | None,
        actor_label: str = OPERATOR_LABEL,
    ) -> tuple[OpsCreditEntryRead, bool]:
        """Add or deduct credits. `(entry, created)`: the same key again returns the first
        entry with `created` False and writes nothing."""
        source_key = ops_source_key(idempotency_key)
        await self._target(tenant_id)
        ctx = _ctx(tenant_id, operator)
        async with tenant_session(ctx, self._sessions) as db:
            seen = await AICreditRepository(db).entry_by_key(source_key)
            if seen is not None:
                return OpsCreditEntryRead.model_validate(seen), False
            entry = await CreditLedger.on(ctx, db).credit(
                body.entry_kind,
                body.amount,
                source_key=source_key,
                reason=body.reason,
                actor_label=actor_label,
            )
            await PlatformOpsService.audit(
                PlatformOpsRepository(db),
                actor=operator,
                action=(
                    OpsAuditAction.CREDITS_TOPPED_UP
                    if body.entry_kind is CreditEntryKind.TOP_UP
                    else OpsAuditAction.CREDITS_ADJUSTED
                ),
                target_type=OpsAuditTarget.WORKSPACE,
                target_id=str(tenant_id),
                details={
                    "entry_id": str(entry.id),
                    "amount": _q(entry.amount),
                    "reason": body.reason,
                },
            )
            await db.refresh(entry)  # database-normalised amounts, as a replay reads them
            return OpsCreditEntryRead.model_validate(entry), True

    # ------------------------------------------------------------ reads

    async def account(self, tenant_id: uuid.UUID, *, limit: int) -> OpsCreditAccountRead:
        workspace = await self._target(tenant_id)
        async with tenant_session(_ctx(tenant_id, None), self._sessions) as db:
            row = await AICreditRepository(db).account()
            if row is None:
                return OpsCreditAccountRead(
                    workspace=workspace,
                    state=CreditState.NOT_METERED,
                    balance=None,
                    cycle_started_at=None,
                    cycle_credited=None,
                    used_this_cycle=Decimal(0),
                    entries=[],
                )
            repo = AICreditOpsRepository(db)
            entries = await repo.latest_entries(limit)
            return OpsCreditAccountRead(
                workspace=workspace,
                state=credit_state(
                    row.balance, row.cycle_credited, (await load_effective_policy(db)).low_ratio
                ),
                balance=row.balance,
                cycle_started_at=row.cycle_started_at,
                cycle_credited=row.cycle_credited,
                used_this_cycle=await repo.used_since(row.cycle_started_at),
                entries=[_entry(e) for e in entries],
            )

    async def rates(self) -> OpsCreditRatesRead:
        async with system_session(self._sessions) as s:
            repo = AICreditRepository(s)
            current = await repo.rates_current()
            history = await AICreditOpsRepository(s).all_rates()
        return OpsCreditRatesRead(
            current=[OpsCreditRateRead.model_validate(r) for r in current.values()],
            history=[OpsCreditRateRead.model_validate(r) for r in history],
        )


def _entry(row: AICreditEntry) -> OpsCreditEntryRead:
    return OpsCreditEntryRead.model_validate(row)
