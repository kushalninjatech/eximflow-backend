"""AI credits for the workspace (ADR 0702, screen SET-16): the balance and state for every
member, the usage breakdown, rate card and ledger for owners and admins, and a member's request
for more credits. This service never changes a balance; operators resolve requests (#711)."""

from __future__ import annotations

import uuid
from decimal import Decimal

from app.core import clock, copy
from app.core.ai_credits import (
    ZERO,
    CreditEntryKind,
    CreditRequestStatus,
    CreditState,
    credit_state,
    request_reference,
)
from app.core.ai_features import FeatureReason, credit_pause_reason
from app.core.ai_usage import METERS, Meter
from app.core.constants import AuditAction
from app.core.exceptions import ConflictError, NotFoundError
from app.core.record_constants import SUPPORT_EMAIL_KIND
from app.core.tenancy import TenantContext
from app.models.ai_credits import AICreditAccount, AICreditRequest
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.ai_credit_reads import AICreditReadRepository, LedgerRow
from app.repositories.ai_credits import AICreditRepository
from app.repositories.ai_feature import AIFeatureSettingRepository
from app.repositories.identity import TenantRepository
from app.repositories.reliability import OutboxRepository
from app.schemas.ai_credits_workspace import (
    CreditEntryRead,
    CreditFeatureUsage,
    CreditMeterUsage,
    CreditRateRead,
    CreditRequestCreate,
    CreditRequestRead,
    CreditRequestSummary,
    CreditsOverviewRead,
    CreditStatusRead,
)
from app.schemas.pagination import Page
from app.services.ai_credit_policy_service import load_effective_policy
from app.services.ai_feature_service import credit_pause

REQUEST_SUBJECT = "ai_credit_request"
REQUEST_CREATED_EVENT = "ai_credit_request.created"
OTHER_FEATURE = "other"
OTHER_FEATURE_NAME = "Other"


def _summary(row: AICreditRequest) -> CreditRequestSummary:
    return CreditRequestSummary(
        id=row.id,
        reference=row.reference,
        status=CreditRequestStatus(row.status),
        created_at=row.created_at,
    )


def _entry(row: LedgerRow) -> CreditEntryRead:
    e = row.entry
    meter = Meter(e.meter) if e.meter is not None else None
    feature = e.feature
    return CreditEntryRead(
        id=e.id,
        created_at=e.created_at,
        kind=CreditEntryKind(e.kind),
        kind_label=copy.AI_CREDIT_ENTRY_KIND_LABELS[e.kind],
        amount=e.amount,
        balance_after=e.balance_after,
        unfunded=e.unfunded,
        meter=meter,
        meter_name=copy.AI_USAGE_METER_NAMES.get(e.meter) if e.meter else None,
        quantity=e.quantity,
        unit_label=(copy.AI_USAGE_UNITS[METERS[meter].unit.value][1] if meter else None),
        feature=feature,
        feature_name=(copy.AI_FEATURE_NAMES.get(feature, OTHER_FEATURE_NAME) if feature else None),
        reason=e.reason,
        credit_request_reference=row.request_reference,
    )


class CreditAccountService:
    def __init__(
        self,
        ctx: TenantContext,
        reads: AICreditReadRepository,
        ledger_repo: AICreditRepository,
        tenants: TenantRepository,
        outbox: OutboxRepository,
        audit: AuditRepository,
        events: EventRepository,
        *,
        member_email: str,
    ) -> None:
        self._ctx = ctx
        self._reads = reads
        self._ledger = ledger_repo
        self._tenants = tenants
        self._outbox = outbox
        self._audit = audit
        self._events = events
        self._member_email = member_email

    # ------------------------------------------------------------ reads

    async def _status_fields(
        self, account: AICreditAccount | None
    ) -> tuple[CreditState, CreditRequestSummary | None]:
        if account is None:
            return CreditState.NOT_METERED, None
        open_request = await self._reads.open_request()
        return (
            credit_state(
                account.balance,
                account.cycle_credited,
                (await load_effective_policy(self._ledger.db)).low_ratio,
            ),
            _summary(open_request) if open_request is not None else None,
        )

    async def _pauses_at_zero(self, account: AICreditAccount | None) -> bool:
        """#709: AI pauses at 0 for this workspace (its effective credit policy, ADR 0760).
        False when it is not on credits: nothing pauses then."""
        if account is None:
            return False
        from app.services.ai_credit_policy_service import load_effective_policy

        return (await load_effective_policy(self._ledger.db)).pauses_at_zero

    async def _paused_reason(self) -> FeatureReason | None:
        """#1030: the reason a usage limit pauses AI, from the same decision the feature gate
        uses (`credit_pause` + `decide`), so it always equals what /ai/features reports."""
        repo = AIFeatureSettingRepository(self._ledger.db)
        credits = await credit_pause(repo)
        return credit_pause_reason(credits, await repo.paused_features(clock.now()))

    async def status(self) -> CreditStatusRead:
        account = await self._ledger.account()
        state, open_request = await self._status_fields(account)
        return CreditStatusRead(
            state=state,
            balance=account.balance if account else None,
            cycle_started_at=account.cycle_started_at if account else None,
            cycle_credited=account.cycle_credited if account else None,
            open_request=open_request,
            pauses_at_zero=await self._pauses_at_zero(account),
            paused_reason=await self._paused_reason(),
        )

    async def overview(self) -> CreditsOverviewRead:
        account = await self._ledger.account()
        state, open_request = await self._status_fields(account)
        by_meter: list[CreditMeterUsage] = []
        by_feature: list[CreditFeatureUsage] = []
        used = unfunded = ZERO
        if account is not None:
            since = account.cycle_started_at
            for m in await self._reads.usage_by_meter(since):
                used += m.credits
                unfunded += m.unfunded
                if m.key is None:
                    # Usage entries always carry a meter; if one ever does not, it still counts
                    # in the totals (and shows under "other" by feature), just not by meter.
                    continue
                meter = Meter(m.key)
                spec = METERS[meter]
                by_meter.append(
                    CreditMeterUsage(
                        meter=meter,
                        name=copy.AI_USAGE_METER_NAMES[m.key],
                        unit=spec.unit,
                        unit_label=copy.AI_USAGE_UNITS[spec.unit.value][1],
                        quantity=m.quantity,
                        credits=m.credits,
                    )
                )
            totals: dict[str, Decimal] = {}
            for f in await self._reads.usage_by_feature(since):
                key = f.key or OTHER_FEATURE
                totals[key] = totals.get(key, ZERO) + f.credits
            by_feature = [
                CreditFeatureUsage(
                    feature=key,
                    name=copy.AI_FEATURE_NAMES.get(key, OTHER_FEATURE_NAME),
                    credits=credits,
                )
                for key, credits in sorted(totals.items(), key=lambda kv: (-kv[1], kv[0]))
            ]
        rates = [
            CreditRateRead(
                meter=meter,
                name=copy.AI_USAGE_METER_NAMES[meter.value],
                unit=METERS[meter].unit,
                unit_label=copy.AI_USAGE_UNITS[METERS[meter].unit.value][0],
                credits_per_unit=row.credits_per_unit,
                effective_from=row.effective_from,
            )
            for meter, row in (await self._ledger.rates_current()).items()
        ]
        return CreditsOverviewRead(
            state=state,
            balance=account.balance if account else None,
            cycle_started_at=account.cycle_started_at if account else None,
            cycle_credited=account.cycle_credited if account else None,
            open_request=open_request,
            pauses_at_zero=await self._pauses_at_zero(account),
            paused_reason=await self._paused_reason(),
            used_this_cycle=used,
            unfunded_this_cycle=unfunded,
            by_meter=by_meter,
            by_feature=by_feature,
            rates=rates,
        )

    async def ledger(
        self, *, cursor: str | None, limit: int, kind: CreditEntryKind | None
    ) -> Page[CreditEntryRead]:
        rows, next_cursor = await self._reads.ledger_page(limit=limit, cursor=cursor, kind=kind)
        return Page[CreditEntryRead](items=[_entry(r) for r in rows], next_cursor=next_cursor)

    async def get_request(self, request_id: uuid.UUID) -> CreditRequestRead:
        row = await self._reads.request_by_id(request_id)
        if row is None:
            raise NotFoundError(
                copy.AI_CREDIT_REQUESTS["request_not_found"],
                details={"code": "credit_request_not_found"},
            )
        return CreditRequestRead.model_validate(row)

    # ------------------------------------------------------------ request more credits

    def _open_error(self, open_request: AICreditRequest) -> ConflictError:
        return ConflictError(
            copy.AI_CREDIT_REQUESTS["request_open"],
            details={"code": "credit_request_open", "reference": open_request.reference},
        )

    async def request_more(self, data: CreditRequestCreate) -> CreditRequestRead:
        account = await self._ledger.account()
        if account is None:
            raise ConflictError(
                copy.AI_CREDIT_REQUESTS["not_enabled"], details={"code": "credits_not_enabled"}
            )
        existing = await self._reads.open_request()
        if existing is not None:
            raise self._open_error(existing)
        tenant = await self._tenants.get(self._ctx.tenant_id)
        if tenant is None:
            raise NotFoundError(copy.AI_CREDIT_REQUESTS["request_not_found"])
        request_id = uuid.uuid4()
        row = await self._reads.add_request(
            AICreditRequest(
                id=request_id,
                tenant_id=self._ctx.tenant_id,
                reference=request_reference(request_id),
                status=CreditRequestStatus.OPEN.value,
                reason=data.reason,
                balance_at_request=account.balance,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        if row is None:  # a concurrent request won the partial unique index
            winner = await self._reads.open_request()
            raise (
                self._open_error(winner)
                if winner is not None
                else ConflictError(
                    copy.AI_CREDIT_REQUESTS["request_open"], details={"code": "credit_request_open"}
                )
            )
        used = sum(
            (m.credits for m in await self._reads.usage_by_meter(account.cycle_started_at)), ZERO
        )
        workspace = " ".join(tenant.name.split())
        await self._outbox.enqueue(
            tenant_id=self._ctx.tenant_id,
            kind=SUPPORT_EMAIL_KIND,
            payload={
                "subject": copy.AI_CREDIT_REQUESTS["email_subject"].format(
                    reference=row.reference, workspace=workspace
                )[:200],
                "body_text": copy.AI_CREDIT_REQUESTS["email_body"].format(
                    reference=row.reference,
                    workspace=tenant.name,
                    tenant_id=tenant.id,
                    email=self._member_email,
                    user_id=self._ctx.actor_id,
                    balance=account.balance,
                    cycle_credited=account.cycle_credited,
                    used=used,
                    reason=row.reason,
                ),
                "summary": copy.AI_CREDIT_REQUESTS["email_summary"].format(reference=row.reference),
            },
            idempotency_key=f"credit-request:{row.id}",
            now=clock.now(),
            subject_type=REQUEST_SUBJECT,
            subject_id=row.id,
        )
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=REQUEST_SUBJECT,
            subject_id=row.id,
            summary=copy.AI_CREDIT_REQUESTS["audit_summary"].format(reference=row.reference),
            changes={"reference": row.reference, "balance": str(account.balance)},
        )
        await self._events.append(
            self._ctx,
            type=REQUEST_CREATED_EVENT,
            subject_type=REQUEST_SUBJECT,
            subject_id=row.id,
            payload={"reference": row.reference, "balance": str(account.balance)},
        )
        return CreditRequestRead.model_validate(row)
