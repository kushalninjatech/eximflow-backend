"""FollowUpGraph: one short, explicit run per trigger (BUILD_PROMPT §8.7; ADR 0054, ADR 0002).

    load -> still_needed? -> pick_step -+-> notify_owner ------------------------+-> record
                                        +-> suggest_call ------------------------+
                                        +-> recipient -> quiet_hours -> draft ----+
                                                  (none: notify_owner)   (defer)

Typed state, explicit nodes, edges in code; there is no model call in this workflow (contacts,
channels, tone and wording are deterministic), so it is plain Python rather than LangGraph. A run
ends at the approval it proposes: the approvals module routes it (always ask, or "act, then tell
me" with the 30 s undo window when a policy allows exactly this) and the outbox sends it.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict

from app.core import copy
from app.core.approval_constants import ActionType, AutomationKey
from app.core.autonomy import classify_recipient
from app.core.compose_constants import (
    ESCALATION_LADDER,
    EscalationStep,
    FollowUpKind,
    FollowUpStatus,
    FollowUpStepOutcome,
    FollowUpTimer,
    Tone,
)
from app.core.constants import AuditAction
from app.core.delivery import recipient_time_zone
from app.core.exceptions import AppError
from app.core.intake_constants import CommitmentStatus
from app.core.logging import get_logger
from app.core.provenance import ContentProvenance, Provenance
from app.core.shipment_constants import (
    CUTOFF_DONE_MILESTONE,
    TERMINAL_STATUSES,
    CutoffKind,
    TaskSource,
)
from app.core.tenancy import TenantContext
from app.models.follow_up import FollowUp, FollowUpStepRecord
from app.repositories.follow_up import FollowUpRepositories
from app.schemas.approval import ProposalCreate, Reasoning
from app.schemas.shipment import TaskCreate
from app.services.approval_service import ApprovalService
from app.services.followups.memory import MemoryFactsSource
from app.services.followups.policy import (
    ContactView,
    PartyView,
    RecipientChoice,
    choose_recipient,
    choose_tone,
    draft_message,
    next_due,
    quiet_until,
    relationship_label,
    step_at,
)
from app.services.shipments.coordinator import ShipmentCoordinator
from app.services.shipments.proposals import TaskAdded

log = get_logger("follow_ups")

SUBJECT = "follow_up"
QUIET_FLAG = "quiet_hours"
CLOSED_COMMITMENTS = frozenset({CommitmentStatus.FULFILLED.value, CommitmentStatus.CANCELLED.value})


@dataclass(frozen=True)
class FollowUpSettings:
    step_interval: timedelta = timedelta(hours=24)
    quiet_start: time = time(20, 0)
    quiet_end: time = time(8, 0)


class FollowUpState(BaseModel):
    """What one run knows and decided; recorded as a `follow_up_steps` row."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    follow_up_id: uuid.UUID
    now: datetime
    step: EscalationStep | None = None
    outcome: FollowUpStepOutcome | None = None
    tone: Tone | None = None
    choice: RecipientChoice | None = None
    reasons: list[str] = []
    deferred_until: datetime | None = None
    approval_id: uuid.UUID | None = None
    route: str | None = None


class FollowUpGraph:
    def __init__(
        self,
        ctx: TenantContext,
        repos: FollowUpRepositories,
        approvals: ApprovalService,
        memory: MemoryFactsSource,
        settings: FollowUpSettings | None = None,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._approvals = approvals
        self._memory = memory
        self._settings = settings or FollowUpSettings()

    # ================================================================ entry

    async def run(self, follow_up_id: uuid.UUID, *, now: datetime) -> FollowUpState:
        state = FollowUpState(follow_up_id=follow_up_id, now=now)
        fu = await self._r.follow_ups.get_locked(follow_up_id)
        if fu is None or not await self._gate(fu, state):
            state.outcome = FollowUpStepOutcome.SKIPPED
            return state
        if not await self.still_needed(fu, now):
            await self.resolve(fu, now=now)
            state.outcome = FollowUpStepOutcome.SKIPPED
            return state
        state.step = step_at(fu.steps_taken)
        if state.step is None:
            state.outcome = FollowUpStepOutcome.SKIPPED
            return state
        match state.step:
            case EscalationStep.NOTIFY_OWNER:
                await self._notify_owner(fu, state)
            case EscalationStep.SUGGEST_CALL:
                await self._suggest_call(fu, state)
            case _:
                await self._remind(fu, state)
        await self._record(fu, state)
        return state

    # ================================================================ nodes

    async def _gate(self, fu: FollowUp, state: FollowUpState) -> bool:
        if fu.status == FollowUpStatus.SNOOZED:
            if fu.snoozed_until is not None and fu.snoozed_until > state.now:
                return False
            fu.status = FollowUpStatus.OPEN.value
            fu.snoozed_until = None
        return fu.status == FollowUpStatus.OPEN

    async def still_needed(self, fu: FollowUp, now: datetime) -> bool:
        """Deterministic: is the awaited thing still missing?"""
        if (
            fu.kind == FollowUpKind.COMMITMENT
            and fu.subject_type == "commitment"
            and fu.subject_id is not None
        ):
            # A promise found by the Smart inbox: done once intake saw it kept (ADR 0063).
            status = await self._r.follow_ups.commitment_status(fu.subject_id)
            if status is None or status in CLOSED_COMMITMENTS:
                return False
        if fu.shipment_id is None:
            return True
        shipment = await self._r.shipments.shipments.get_live(fu.shipment_id)
        if shipment is None or shipment.status in TERMINAL_STATUSES:
            return False
        if fu.kind == FollowUpKind.MISSING_DOCUMENT and fu.subject_type == "document_type":
            docs = await self._r.lookups.current_documents(fu.shipment_id)
            code = key_part(fu.dedupe_key, 3)
            return not any(d.document_type_code == code for d in docs)
        if fu.kind == FollowUpKind.CUTOFF and fu.subject_type == "cutoff":
            code = CUTOFF_DONE_MILESTONE[CutoffKind(key_part(fu.dedupe_key, 3))]
            milestone = await self._r.shipments.milestones.get_by_code(fu.shipment_id, code)
            return milestone is None or milestone.actual_at is None
        return True

    async def _remind(self, fu: FollowUp, state: FollowUpState) -> None:
        party = await self._r.shipments.parties.get_live(fu.party_id) if fu.party_id else None
        if party is None or not party.is_active:
            await self._notify_owner(fu, state, no_recipient=True)
            return
        contacts = [
            ContactView(
                id=c.id,
                name=c.name,
                email=c.email,
                whatsapp=c.whatsapp,
                phone=c.phone,
                preferred_channel=c.preferred_channel,
                language=c.language,
                is_primary=c.is_primary,
            )
            for c in await self._r.contacts.for_party(party.id)
        ]
        tenant = await self._r.tenants.get(self._ctx.tenant_id)
        choice = choose_recipient(
            PartyView(
                id=party.id,
                name=party.legal_name,
                roles=tuple(party.roles),
                preferred_channel=party.preferred_channel,
                language=party.language,
                country=party.country,
            ),
            contacts,
            await self._memory.confirmed_facts(party.id),
            tenant_locale=tenant.locale if tenant else "en",
        )
        if choice is None:
            await self._notify_owner(fu, state, no_recipient=True)
            return
        state.choice = choice
        state.reasons.extend(choice.reasons)
        zone = recipient_time_zone(party.country, tenant.timezone if tenant else "UTC")
        quiet_end = quiet_until(
            state.now, zone, self._settings.quiet_start, self._settings.quiet_end
        )
        risk_flags: list[str] = []
        if quiet_end is not None:
            if fu.due_at is None or fu.due_at > quiet_end:
                # Nothing is lost by waiting for the recipient's morning: draft then.
                state.deferred_until = quiet_end
                state.outcome = FollowUpStepOutcome.DEFERRED
                return
            # The deadline falls inside the quiet hours: draft now, but a person must approve it.
            risk_flags.append(QUIET_FLAG)
        recipient_class = classify_recipient(party.roles)
        prior = await self._prior_reminders(fu)
        hours_to_due = (
            (fu.due_at - state.now).total_seconds() / 3600 if fu.due_at is not None else None
        )
        tone = choose_tone(recipient_class, prior, hours_to_due=hours_to_due)
        state.tone = tone
        state.reasons.append(
            copy.FOLLOW_UPS["reason_tone"].format(
                tone=tone.value, relationship=relationship_label(recipient_class), count=prior
            )
        )
        ref = await self._ref(fu)
        subject, body = draft_message(
            kind=FollowUpKind(fu.kind),
            language=choice.language,
            tone=tone,
            contact_name=choice.contact.name,
            item=fu.item,
            ref=ref,
            due=local_time(fu.due_at, zone),
            sender=tenant.name if tenant else "",
        )
        expires = fu.due_at if fu.due_at and fu.due_at > state.now + timedelta(minutes=5) else None
        outcome = await self._approvals.propose(
            ProposalCreate(
                automation=AutomationKey.FOLLOW_UPS,
                action_type=ActionType.SEND_REMINDER,
                summary=copy.FOLLOW_UPS["step"]
                .format(step=copy.FOLLOW_UP_STEP_LABELS[state.step or "reminder"], title=fu.title)
                .strip()[:300],
                subject_type=SUBJECT,
                subject_id=fu.id,
                channel=choice.channel,
                recipient_party_id=party.id,
                recipient_contact_ids=[choice.contact.id],
                payload={"subject": subject, "body": body},
                reasoning=Reasoning(
                    trigger=copy.FOLLOW_UPS["trigger"].format(
                        title=fu.title, due=local_time(fu.due_at, zone) or "-"
                    )[:2000],
                    reasoning="; ".join(state.reasons)[:2000],
                    if_approved=copy.FOLLOW_UPS["if_approved"].format(
                        name=choice.contact.name, channel=choice.channel.value
                    ),
                ),
                risk_flags=risk_flags,
                expires_at=expires,
                dedupe_key=f"follow_up:{fu.id}:step:{fu.steps_taken + 1}",
                trigger_provenance=follow_up_trigger(FollowUpKind(fu.kind)),
                # Every reminder is our own template, filled from records (ADR 0210 §5.2).
                content_provenance=ContentProvenance.TEMPLATE,
            )
        )
        # In shadow mode (ADR 0212) the proposal is a shadow run, not an approval: no id to keep.
        approval_id = outcome.approval.id if outcome.shadow_run_id is None else None
        state.approval_id = approval_id
        state.route = outcome.route.value
        state.outcome = FollowUpStepOutcome.DRAFTED
        fu.last_approval_id = approval_id

    async def _notify_owner(
        self, fu: FollowUp, state: FollowUpState, *, no_recipient: bool = False
    ) -> None:
        count = await self._prior_reminders(fu)
        line = (
            copy.FOLLOW_UPS["no_recipient"].format(title=fu.title)
            if no_recipient
            else copy.FOLLOW_UPS["owner_notified"].format(title=fu.title, count=count)
        )
        await self._task(fu, copy.FOLLOW_UPS["task_owner"].format(title=fu.title), line, "owner")
        await self._event(fu, "follow_up.escalated", line)
        state.reasons.append(line)
        state.outcome = (
            FollowUpStepOutcome.NO_RECIPIENT if no_recipient else FollowUpStepOutcome.OWNER_NOTIFIED
        )
        if no_recipient:
            # Nobody to write to: the owner now holds it; the next step is suggesting a call.
            state.step = EscalationStep.NOTIFY_OWNER

    async def _suggest_call(self, fu: FollowUp, state: FollowUpState) -> None:
        name, phone = fu.title, ""
        if fu.party_id is not None:
            contacts = await self._r.contacts.for_party(fu.party_id)
            primary = sorted(contacts, key=lambda c: (not c.is_primary, c.name))
            with_phone = [c for c in primary if c.phone or c.whatsapp]
            if with_phone:
                name = with_phone[0].name
                phone = f" ({with_phone[0].phone or with_phone[0].whatsapp})"
            elif primary:
                name = primary[0].name
        line = copy.FOLLOW_UPS["suggest_call"].format(name=name, phone=phone, title=fu.title)
        await self._task(
            fu, copy.FOLLOW_UPS["task_call"].format(name=name, title=fu.title), line, "call"
        )
        await self._event(fu, "follow_up.call_suggested", line)
        state.reasons.append(line)
        state.outcome = FollowUpStepOutcome.CALL_SUGGESTED

    async def _record(self, fu: FollowUp, state: FollowUpState) -> None:
        assert state.step is not None
        assert state.outcome is not None
        await self._r.steps.add(
            FollowUpStepRecord(
                tenant_id=self._ctx.tenant_id,
                follow_up_id=fu.id,
                step_no=await self._r.steps.next_no(fu.id),
                step=state.step.value,
                outcome=state.outcome.value,
                tone=state.tone.value if state.tone else None,
                channel=state.choice.channel.value if state.choice else None,
                contact_id=state.choice.contact.id if state.choice else None,
                language=state.choice.language if state.choice else None,
                approval_id=state.approval_id,
                route=state.route,
                reasons="; ".join(state.reasons)[:4000] or None,
                deferred_until=state.deferred_until,
            )
        )
        if state.outcome is FollowUpStepOutcome.DEFERRED:
            assert state.deferred_until is not None
            fu.next_due_at = state.deferred_until
            await self._schedule(fu, state.deferred_until, tag="quiet")
        else:
            fu.steps_taken = ESCALATION_LADDER.index(state.step) + 1
            fu.last_step_at = state.now
            upcoming = step_at(fu.steps_taken)
            fu.next_step = upcoming.value if upcoming else None
            if upcoming is None:
                fu.next_due_at = None
            elif (
                fu.kind == FollowUpKind.CUTOFF
                and fu.due_at is not None
                and fu.due_at > state.now
                and upcoming is not EscalationStep.SUGGEST_CALL
            ):
                # Cut-off chases advance on the shipment's own T-48/24/6 h reminders; only the
                # last rung (suggest a call) has a timer of its own.
                fu.next_due_at = None
            else:
                fu.next_due_at = next_due(state.now, self._settings.step_interval, fu.due_at)
                await self._schedule(fu, fu.next_due_at, tag=f"step{fu.steps_taken + 1}")
        fu.version += 1
        fu.updated_by = self._ctx.actor_id
        await self._r.follow_ups.flush()
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=fu.id,
            summary=copy.FOLLOW_UPS["step"].format(
                step=copy.FOLLOW_UP_STEP_LABELS[state.step.value], title=fu.title
            )[:500],
            changes={"outcome": {"to": state.outcome.value}},
        )

    # ================================================================ helpers

    async def resolve(self, fu: FollowUp, *, now: datetime) -> None:
        fu.status = FollowUpStatus.RESOLVED.value
        fu.resolved_at = now
        fu.next_step = None
        fu.next_due_at = None
        fu.version += 1
        await self._r.timers.cancel_for_subject(SUBJECT, fu.id)
        await self._r.follow_ups.flush()
        await self._event(
            fu, "follow_up.resolved", copy.FOLLOW_UPS["resolved"].format(title=fu.title)
        )

    async def _schedule(self, fu: FollowUp, at: datetime, *, tag: str) -> None:
        await self._r.timers.schedule(
            tenant_id=self._ctx.tenant_id,
            kind=FollowUpTimer.STEP.value,
            subject_type=SUBJECT,
            subject_id=fu.id,
            due_at=at,
            dedupe_key=f"follow_up:{fu.id}:{tag}:{int(at.timestamp())}",
        )

    async def _prior_reminders(self, fu: FollowUp) -> int:
        steps = await self._r.steps.for_follow_up(fu.id)
        return sum(1 for s in steps if s.outcome == FollowUpStepOutcome.DRAFTED)

    async def _ref(self, fu: FollowUp) -> str:
        if fu.shipment_id is None:
            if fu.kind == FollowUpKind.COMMITMENT:
                # The title names records for people inside the company; the message doesn't.
                return copy.FOLLOW_UPS["commitment_ref"]
            return fu.title
        shipment = await self._r.shipments.shipments.get_live(fu.shipment_id)
        return shipment.ref if shipment else fu.title

    async def _task(self, fu: FollowUp, title: str, detail: str, tag: str) -> None:
        if fu.shipment_id is None:
            return
        try:
            await ShipmentCoordinator(self._ctx, self._r.shipments).apply(
                fu.shipment_id,
                TaskAdded(
                    task=TaskCreate(
                        title=title[:300],
                        detail=detail[:5000],
                        assignee_user_id=fu.owner_user_id,
                        due_at=fu.due_at,
                        subject_type=SUBJECT,
                        subject_id=fu.id,
                    ),
                    source=TaskSource.AI,
                    dedupe_key=f"follow_up:{fu.id}:{tag}",
                ),
            )
        except AppError:
            # A closed shipment (or a departed owner) takes no tasks; the event still tells.
            log.info("follow_up_task_skipped", follow_up_id=str(fu.id), tag=tag)

    async def _event(self, fu: FollowUp, type_: str, line: str) -> None:
        payload: dict[str, object] = {
            "kind": fu.kind,
            "title": fu.title,
            "shipment_id": str(fu.shipment_id) if fu.shipment_id else None,
            "line": line,
        }
        if fu.owner_user_id is not None:
            payload["audience_user_ids"] = [str(fu.owner_user_id)]
        await self._r.events.append(
            self._ctx, type=type_, subject_type=SUBJECT, subject_id=fu.id, payload=payload
        )


def key_part(dedupe_key: str, index: int) -> str:
    """`follow_up:cutoff:<shipment>:<kind>:<epoch>` / `follow_up:missing:<shipment>:<code>`."""
    parts = dedupe_key.split(":")
    return parts[index] if len(parts) > index else ""


def local_time(at: datetime | None, zone: str) -> str:
    if at is None:
        return ""
    try:
        tz = ZoneInfo(zone)
    except (KeyError, ValueError):
        tz = ZoneInfo("UTC")
    return f"{at.astimezone(tz):%Y-%m-%d %H:%M} ({zone})"


def follow_up_trigger(kind: FollowUpKind) -> Provenance:
    """Where a follow-up's trigger came from (ADR 0213): a promise read from a message by intake
    is untrusted input; cut-offs and the rule pack's missing documents are deterministic."""
    if kind is FollowUpKind.COMMITMENT:
        return Provenance.AI_UNTRUSTED_INPUT
    return Provenance.DETERMINISTIC
