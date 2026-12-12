"""Onboarding progress (ONB-01..07, ADR 0119 §2).

A step is **done when its data exists** (company details filled in, a registration, a bank account,
a colleague invited, parties and products imported or entered, an email/WhatsApp connection, the
document rules for the trade lanes installed), however it got there: the wizard, the settings
screens, an import or the API. What can't be computed is stored: a person *skipping* an optional
step, or *completing* one (the wizard's "continue", which needs the data to exist; 409 with what is
missing otherwise). The company step can't be skipped. No AI is involved anywhere.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.exceptions import ConflictError, NotFoundError
from app.core.setup_constants import (
    ONBOARDING_ORDER,
    REQUIRED_ONBOARDING_STEPS,
    OnboardingMark,
    OnboardingState,
    OnboardingStep,
)
from app.core.tenancy import TenantContext
from app.models.onboarding import OnboardingStepMark
from app.models.tenant import Tenant
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.identity import TenantRepository
from app.repositories.onboarding import OnboardingFacts, OnboardingRepository
from app.schemas.onboarding import OnboardingMissing, OnboardingRead, OnboardingStepRead

# The ISO "unknown" codes a workspace created by the auth provider's webhook starts with.
UNKNOWN_COUNTRY = "ZZ"
UNKNOWN_CURRENCY = "XXX"

SCREENS: dict[OnboardingStep, str] = {
    OnboardingStep.COMPANY: "ONB-01",
    OnboardingStep.REGISTRATIONS: "ONB-01",
    OnboardingStep.BANK: "ONB-02",
    OnboardingStep.TEAM: "ONB-03",
    OnboardingStep.DATA_IMPORT: "ONB-04",
    OnboardingStep.CHANNELS: "ONB-05",
    OnboardingStep.TRADE_LANES: "ONB-06",
}


@dataclass(frozen=True, slots=True)
class CompanyFacts:
    legal_name: str | None
    registered_address: Mapping[str, Any] | None
    country: str
    base_currency: str

    @classmethod
    def of(cls, tenant: Tenant) -> CompanyFacts:
        return cls(
            tenant.legal_name, tenant.registered_address, tenant.country, tenant.base_currency
        )


@dataclass(frozen=True, slots=True)
class StepData:
    missing: tuple[str, ...]  # hint codes; empty = the step's data exists
    counts: dict[str, int] = field(default_factory=dict)

    @property
    def ready(self) -> bool:
        return not self.missing


def step_data(step: OnboardingStep, company: CompanyFacts, facts: OnboardingFacts) -> StepData:
    """What exists for a step (pure)."""
    match step:
        case OnboardingStep.COMPANY:
            missing = []
            if not (company.legal_name or "").strip():
                missing.append("company.legal_name")
            address = company.registered_address or {}
            if not (address.get("line1") and address.get("city")):
                missing.append("company.address")
            if company.country == UNKNOWN_COUNTRY:
                missing.append("company.country")
            if company.base_currency == UNKNOWN_CURRENCY:
                missing.append("company.currency")
            return StepData(tuple(missing))
        case OnboardingStep.REGISTRATIONS:
            n = facts.registrations
            return StepData(() if n else ("registrations",), {"registrations": n})
        case OnboardingStep.BANK:
            n = facts.bank_accounts
            return StepData(() if n else ("bank",), {"bank_accounts": n})
        case OnboardingStep.TEAM:
            ready = facts.members > 1 or facts.invitations > 0
            return StepData(
                () if ready else ("team",),
                {"members": facts.members, "invitations": facts.invitations},
            )
        case OnboardingStep.DATA_IMPORT:
            ready = facts.imports_completed or (facts.has_parties and facts.has_products)
            return StepData(() if ready else ("data_import",))
        case OnboardingStep.CHANNELS:
            n = facts.connections
            return StepData(() if n else ("channels",), {"connections": n})
        case OnboardingStep.TRADE_LANES:
            n = facts.rule_packs
            return StepData(() if n else ("trade_lanes",), {"rule_packs": n})


def evaluate(
    company: CompanyFacts,
    facts: OnboardingFacts,
    marks: Mapping[str, OnboardingStepMark],
    getting_started: ChecklistRead | None = None,
) -> OnboardingRead:
    """Every step's state, in wizard order (pure: the data wins over a person's mark).

    `getting_started` is the checklist (ONB-08); without it the checklist is built from
    `facts` alone with nothing else known (no quotation, shipment or document)."""
    steps: list[OnboardingStepRead] = []
    for step in ONBOARDING_ORDER:
        data = step_data(step, company, facts)
        mark = marks.get(step.value)
        if data.ready:
            state = OnboardingState.DONE
        elif mark is not None and mark.mark == OnboardingMark.SKIPPED:
            state = OnboardingState.SKIPPED
        else:
            state = OnboardingState.PENDING
        steps.append(
            OnboardingStepRead(
                key=step,
                label=copy.ONBOARDING_STEPS[step.value],
                screen=SCREENS[step],
                state=state,
                required=step in REQUIRED_ONBOARDING_STEPS,
                data_ready=data.ready,
                counts=data.counts,
                missing=[
                    OnboardingMissing(code=code, message=copy.ONBOARDING_STEP_HINTS[code])
                    for code in data.missing
                ],
                mark=OnboardingMark(mark.mark) if mark is not None else None,
                marked_at=mark.marked_at if mark is not None else None,
                marked_by=mark.marked_by if mark is not None else None,
            )
        )
    pending = [s for s in steps if s.state is OnboardingState.PENDING]
    return OnboardingRead(
        steps=steps,
        next_step=pending[0].key if pending else None,
        done=sum(1 for s in steps if s.state is OnboardingState.DONE),
        skipped=sum(1 for s in steps if s.state is OnboardingState.SKIPPED),
        total=len(steps),
        finished=not pending,
        checklist=getting_started
        or checklist(facts, GettingStartedFacts(False, False, False, 0), dismissed=False),
    )


class OnboardingService:
    def __init__(
        self,
        ctx: TenantContext,
        onboarding: OnboardingRepository,
        tenants: TenantRepository,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._onboarding = onboarding
        self._tenants = tenants
        self._audit = audit
        self._events = events

    async def get(self) -> OnboardingRead:
        return evaluate(
            CompanyFacts.of(await self._tenant()),
            await self._onboarding.facts(),
            await self._onboarding.marks(),
        )

    async def complete(self, step: OnboardingStep) -> OnboardingRead:
        """The wizard's "continue": records who confirmed the step. The step's data must exist."""
        data = step_data(
            step, CompanyFacts.of(await self._tenant()), await self._onboarding.facts()
        )
        if not data.ready:
            missing = [copy.ONBOARDING_STEP_HINTS[c] for c in data.missing]
            raise ConflictError(
                copy.SETUP["onboarding_step_incomplete"].format(
                    label=copy.ONBOARDING_STEPS[step.value], missing="; ".join(missing)
                ),
                details={
                    "code": "onboarding_step_incomplete",
                    "step": step.value,
                    "missing": list(data.missing),
                },
            )
        await self._mark(step, OnboardingMark.COMPLETED)
        return await self.get()

    async def skip(self, step: OnboardingStep) -> OnboardingRead:
        if step in REQUIRED_ONBOARDING_STEPS:
            raise ConflictError(
                copy.SETUP["onboarding_step_required"].format(
                    label=copy.ONBOARDING_STEPS[step.value]
                ),
                details={"code": "onboarding_step_required", "step": step.value},
            )
        await self._mark(step, OnboardingMark.SKIPPED)
        return await self.get()

    async def _mark(self, step: OnboardingStep, mark: OnboardingMark) -> None:
        existing = await self._onboarding.mark_for_update(step.value)
        if existing is not None and existing.mark == mark:
            return  # idempotent: the same answer again changes nothing
        before = existing.mark if existing is not None else None
        now = clock.now()
        if existing is None:
            await self._onboarding.add(
                OnboardingStepMark(
                    tenant_id=self._ctx.tenant_id,
                    step=step.value,
                    mark=mark.value,
                    marked_by=self._ctx.actor_id,
                    marked_at=now,
                )
            )
        else:
            existing.mark = mark.value
            existing.marked_by = self._ctx.actor_id
            existing.marked_at = now
            await self._onboarding.flush()
        label = copy.ONBOARDING_STEPS[step.value]
        key = "onboarding_completed" if mark is OnboardingMark.COMPLETED else "onboarding_skipped"
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type="tenant",
            subject_id=self._ctx.tenant_id,
            summary=copy.SETUP[key].format(label=label),
            changes={f"onboarding.{step.value}": {"from": before, "to": mark.value}},
        )
        await self._events.append(
            self._ctx,
            type=f"onboarding.step_{mark.value}",
            subject_type="tenant",
            subject_id=self._ctx.tenant_id,
            payload={"step": step.value, "label": label},
        )

    async def _tenant(self) -> Tenant:
        tenant = await self._tenants.get(self._ctx.tenant_id)
        if tenant is None:
            raise NotFoundError("Workspace not found.")
        return tenant


# --- #37 getting started

from app.models.membership import Membership  # noqa: E402
from app.repositories.onboarding import (  # noqa: E402
    GettingStartedFacts,
    GettingStartedRepository,
)
from app.schemas.onboarding import ChecklistItemRead, ChecklistRead  # noqa: E402

CHECKLIST: tuple[tuple[str, str, str], ...] = (
    ("first_quote", "getting_started_first_quote", "QUO-02"),
    ("first_shipment", "getting_started_first_shipment", "SHP-01"),
    ("first_document", "getting_started_first_document", "DOC-01"),
    ("invite_team", "getting_started_invite_team", "SET-06"),
)


def checklist(
    facts: OnboardingFacts, extra: GettingStartedFacts, *, dismissed: bool
) -> ChecklistRead:
    """The four getting-started items, in order (pure; computed from real data, never stored)."""
    done_by_key = {
        "first_quote": extra.has_quotation,
        "first_shipment": extra.has_shipment,
        "first_document": extra.has_issued_document,
        "invite_team": facts.members > 1 or extra.pending_invitations > 0,
    }
    items = [
        ChecklistItemRead.model_validate(
            {"key": key, "label": copy.SETUP[label], "screen": screen, "done": done_by_key[key]}
        )
        for key, label, screen in CHECKLIST
    ]
    return ChecklistRead(
        dismissed=dismissed,
        done=sum(1 for i in items if i.done),
        total=len(items),
        items=items,
    )


class GettingStartedService(OnboardingService):
    """Onboarding progress plus the getting-started checklist and the caller's dismissal."""

    _started: GettingStartedRepository

    def __init__(
        self,
        ctx: TenantContext,
        onboarding: GettingStartedRepository,
        tenants: TenantRepository,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        super().__init__(ctx, onboarding, tenants, audit, events)
        self._started = onboarding

    async def get(self) -> OnboardingRead:
        facts = await self._started.facts()
        member = await self._member()
        dismissed = member is not None and member.getting_started_dismissed_at is not None
        return evaluate(
            CompanyFacts.of(await self._tenant()),
            facts,
            await self._started.marks(),
            checklist(facts, await self._started.getting_started_facts(), dismissed=dismissed),
        )

    async def dismiss(self) -> OnboardingRead:
        return await self._set_dismissed(True)

    async def restore(self) -> OnboardingRead:
        return await self._set_dismissed(False)

    async def _set_dismissed(self, dismissed: bool) -> OnboardingRead:
        member = await self._member(lock=True)
        if member is None:
            raise NotFoundError("Member not found.")
        if (member.getting_started_dismissed_at is not None) != dismissed:
            before = member.getting_started_dismissed_at
            member.getting_started_dismissed_at = clock.now() if dismissed else None
            await self._started.flush()
            await self._audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type="membership",
                subject_id=member.id,
                summary=copy.SETUP[
                    "getting_started_dismissed" if dismissed else "getting_started_restored"
                ],
                changes={
                    "getting_started_dismissed_at": {
                        "from": before.isoformat() if before else None,
                        "to": member.getting_started_dismissed_at.isoformat()
                        if member.getting_started_dismissed_at
                        else None,
                    }
                },
            )
        return await self.get()

    async def _member(self, *, lock: bool = False) -> Membership | None:
        if self._ctx.actor_id is None:
            return None
        return await self._started.membership_of(self._ctx.actor_id, lock=lock)
