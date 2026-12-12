"""Claims register: record, list, board, view, edit, move and archive claims (ADR 0378, CLM-01/02).

A claim is a record, not an action: nothing is sent to a buyer, insurer or carrier from here, so
there is no approval and no outbox item. Reads need `trade:read`, writes `trade:write`; the amounts
of received claims are a margin matter and show only to people who may see margins (finance:read
or trade:write), others get `amounts_visible: false` and null money. Events carry the reference
and the status, never amounts; audit entries of received claims withhold the amounts too.

Statuses move along `CLAIM_TRANSITIONS`; `settled` comes only from the settlement work (422
`use_settlement`). Every write records a line on the claim's own timeline (`claim_events`), an
audit entry and a domain event, and re-arms the time-bar reminders (`claim_timers`).
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.core import clock, copy
from app.core.access_policy import HIDDEN_CHANGE
from app.core.claim_constants import (
    ARCHIVABLE_STATUSES,
    BOARD_ITEMS_DEFAULT,
    CLAIM_SERIES,
    CLAIM_SUBJECT,
    CLAIM_TRANSITIONS,
    CLOSED_CLAIM_STATUSES,
    DEFAULT_NOTICE_DAYS,
    FILED_ONLY_KINDS,
    GROUP_ORDER,
    REASON_MIN,
    ClaimDirection,
    ClaimEventKind,
    ClaimGroupBy,
    ClaimKind,
    ClaimStatus,
    CounterpartyRole,
    RootCause,
)
from app.core.constants import ActorType, AuditAction
from app.core.diff import changes_between
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.http import ensure_version
from app.core.ids import new_id
from app.core.permissions import Permission
from app.core.sales_constants import FX_MAX_AGE_DAYS
from app.core.tenancy import TenantContext
from app.models.claim import Claim, ClaimEvent, ClaimEvidence
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.claim import ClaimLabels, ClaimRepository, EvidenceRow, GroupTotal, Linked
from app.repositories.payments import FxRateRepository
from app.repositories.reliability import TimerRepository
from app.schemas.claim import (
    ClaimBoard,
    ClaimCounterparty,
    ClaimCounterpartyRead,
    ClaimCreate,
    ClaimDetail,
    ClaimEventRead,
    ClaimEvidenceInput,
    ClaimEvidenceRead,
    ClaimFilter,
    ClaimGroup,
    ClaimMoney,
    ClaimRead,
    ClaimSurvey,
    ClaimSurveyRead,
    ClaimTransition,
    ClaimUpdate,
    MoneyRead,
    QuantityRead,
    money,
)
from app.schemas.document import DocumentUploadMeta, UploadedFile
from app.schemas.pagination import Page
from app.services.claim_timers import notice_due, sync_reminders, time_bar_of
from app.services.document_service import DocumentService
from app.services.numbering_service import NumberingService
from app.services.payments.matching import FxRate, find_rate
from app.services.payments.money import fits_minor_unit, round_money
from app.services.record_support import ensure_can_see_archived
from app.validators.iso import validate_currency

SUBJECT = CLAIM_SUBJECT
_RATE_SCALE = Decimal("0.000001")
# Columns a claim's audit entries track.
_AUDITED = (
    "title",
    "counterparty_party_id",
    "counterparty_name",
    "counterparty_country",
    "counterparty_role",
    "shipment_id",
    "sales_order_id",
    "invoice_id",
    "policy_id",
    "currency",
    "claimed_amount",
    "assessed_amount",
    "agreed_amount",
    "fx_rate",
    "incident_date",
    "discovered_on",
    "notified_on",
    "due_date",
    "notice_due_on",
    "suit_due_on",
    "description",
    "quantity_affected",
    "quantity_unit",
    "root_cause",
    "corrective_action",
    "survey",
    "owner_id",
    "status",
    "rejection_reason",
    "withdrawal_reason",
)
# Withheld from the audit entries of received claims (margin, ADR 0378 §4).
_AMOUNT_FIELDS = frozenset(
    {"currency", "claimed_amount", "assessed_amount", "agreed_amount", "fx_rate", "survey"}
)


# ================================================================ pure rules


def direction_allowed(kind: str, direction: str) -> bool:
    """Credit insurance and transit damage are claims we file."""
    return not (kind in FILED_ONLY_KINDS and direction != ClaimDirection.FILED)


def transition_allowed(status: str, to: str, direction: str) -> bool:
    """The ADR 0378 table; a rejected claim is reopened only when we filed it."""
    if ClaimStatus(to) not in CLAIM_TRANSITIONS[ClaimStatus(status)]:
        return False
    return not (
        status == ClaimStatus.REJECTED
        and to == ClaimStatus.NEGOTIATING
        and direction != ClaimDirection.FILED
    )


def reason_needed(status: str, to: str) -> bool:
    return to in (ClaimStatus.REJECTED, ClaimStatus.WITHDRAWN) or status == ClaimStatus.REJECTED


def reason_ok(reason: str | None) -> bool:
    return len((reason or "").strip()) >= REASON_MIN


def dates_ok(
    incident_date: date | None,
    discovered_on: date | None,
    notified_on: date | None,
    today: date,
) -> bool:
    """None in the future, and the loss is found on or after it happened."""
    if any(d is not None and d > today for d in (incident_date, discovered_on, notified_on)):
        return False
    return not (
        incident_date is not None and discovered_on is not None and discovered_on < incident_date
    )


def notice_days_of(marine: dict[str, Any] | None) -> int:
    """N from the linked marine policy when it states one, else `DEFAULT_NOTICE_DAYS` (30)."""
    value = (marine or {}).get("notice_days")
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return DEFAULT_NOTICE_DAYS


def claimed_base(
    amount: Decimal, currency: str, fx_rate: Decimal | None, base: str
) -> Decimal | None:
    """`amount` in the base currency, rounded once to its minor unit; None without a rate."""
    if currency == base:
        return round_money(amount, base)
    if fx_rate is None:
        return None
    return round_money(amount * fx_rate, base)


def board_groups(
    group_by: ClaimGroupBy,
    totals: Sequence[GroupTotal],
    items: Sequence[ClaimRead],
    label: dict[str, str],
) -> ClaimBoard:
    """Groups in workflow order (empty ones left out), claimed totals per currency."""
    groups: list[ClaimGroup] = []
    for key in GROUP_ORDER[group_by]:
        rows = [t for t in totals if t.key == key]
        count = sum(t.count for t in rows)
        if not count:
            continue
        sums = sorted(
            (t for t in rows if t.visible_count and t.visible_sum is not None),
            key=lambda t: t.currency,
        )
        groups.append(
            ClaimGroup(
                key=key,
                label=label.get(key, key),
                count=count,
                totals=[MoneyRead(amount=t.visible_sum, currency=t.currency) for t in sums],
                items=[i for i in items if str(getattr(i, group_by.value)) == key],
            )
        )
    return ClaimBoard(groups=groups, total=sum(t.count for t in totals))


def _snapshot(c: Claim) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in _AUDITED:
        value = getattr(c, name)
        if isinstance(value, Decimal):
            # 12.5000 from the database and 12.50 from a request are one amount.
            value = f"{value.normalize():f}"
        elif value is not None and not isinstance(value, str | dict):
            value = str(value)
        out[name] = value
    return out


def _audit_changes(c: Claim, changes: dict[str, Any]) -> dict[str, Any]:
    if c.direction != ClaimDirection.RECEIVED:
        return changes
    return {k: (dict(HIDDEN_CHANGE) if k in _AMOUNT_FIELDS else v) for k, v in changes.items()}


def _unprocessable(code: str, **params: object) -> UnprocessableError:
    return UnprocessableError(copy.CLAIMS[code].format(**params), details={"code": code})


def _not_found(code: str) -> NotFoundError:
    return NotFoundError(copy.CLAIMS[code], details={"code": code})


def _label(status: str) -> str:
    return copy.CLAIM_STATUS_LABELS[status].lower()


@dataclass(frozen=True)
class ClaimRepositories:
    claims: ClaimRepository
    fx_rates: FxRateRepository
    timers: TimerRepository
    audit: AuditRepository
    events: EventRepository


class ClaimService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: ClaimRepositories,
        numbering: NumberingService,
        documents: DocumentService,
        *,
        costs_visible: bool = False,
        permissions: frozenset[Permission] = frozenset(),
        amounts_visible: bool = False,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._numbering = numbering
        self._documents = documents
        # May this reader see documents that show supplier costs (ADR 0025)?
        self._costs_visible = costs_visible
        self._permissions = permissions
        # May this reader see the amounts of received claims (the margin rule)?
        self._amounts_visible = amounts_visible

    # ================================================================ checks

    def _check_money(self, m: ClaimMoney, currency: str, *, positive: bool = False) -> None:
        if m.currency != currency:
            raise _unprocessable("claim_currency", currency=currency)
        if positive and m.amount <= 0:
            raise _unprocessable("claimed_required")
        if not fits_minor_unit(m.amount, currency):
            raise _unprocessable("amount_precision", currency=currency)

    @staticmethod
    def _check_currency(currency: str) -> None:
        if not validate_currency(currency, tradable=True).ok:
            raise UnprocessableError(
                copy.CLAIMS["claim_currency_unknown"], details={"code": "claim_currency"}
            )

    async def _counterparty(self, cp: ClaimCounterparty) -> tuple[str, str | None]:
        """The name and country the claim stores (the party's, when one is chosen)."""
        if cp.party_id is not None:
            party = await self._r.claims.party(cp.party_id)
            if party is None:
                raise _not_found("party_not_found")
            return party.legal_name, party.country
        if not cp.name:
            raise _unprocessable("counterparty_required")
        return cp.name, cp.country

    async def _link(
        self,
        kind: str,
        record_id: uuid.UUID | None,
        ref: str | None,
    ) -> Linked | None:
        if record_id is None and ref is None:
            return None
        lookup = {
            "shipment": self._r.claims.shipment,
            "sales_order": self._r.claims.sales_order,
            "invoice": self._r.claims.invoice,
        }[kind]
        found = await lookup(record_id, ref)
        if found is None:
            raise _not_found(f"{kind}_not_found")
        return found

    async def _notice_days(self, policy_id: uuid.UUID | None, *, strict: bool = True) -> int:
        """`strict`: the policy was just chosen, so it must be a live policy of this workspace;
        otherwise a policy archived since falls back to the default."""
        if policy_id is None:
            return DEFAULT_NOTICE_DAYS
        policy = await self._r.claims.policy(policy_id)
        if policy is None:
            if strict:
                raise _not_found("policy_not_found")
            return DEFAULT_NOTICE_DAYS
        return notice_days_of(policy.marine)

    async def _check_owner(self, owner_id: uuid.UUID | None) -> None:
        """An active member of the workspace who can act on the claim (`trade:write`), since the
        time-bar reminders become their tasks."""
        if owner_id is None:
            return
        can_write = await self._r.claims.member_can_write(owner_id)
        if can_write is None:
            raise _not_found("owner_not_found")
        if not can_write:
            raise _unprocessable("owner_cannot_write")

    async def _rule_rate(self, currency: str, on: date) -> Decimal | None:
        """The workspace FX rule: the newest recorded rate at most 30 days old, else None."""
        base = await self._r.claims.base_currency(self._ctx.tenant_id)
        if currency == base:
            return None
        rows = await self._r.fx_rates.around([currency, base], on=on, max_age_days=FX_MAX_AGE_DAYS)
        found = find_rate(
            [FxRate(r.base, r.quote, r.rate_date, r.rate, r.id) for r in rows],
            currency,
            base,
            on,
            max_age_days=FX_MAX_AGE_DAYS,
        )
        if found is None:
            return None
        rate = found.rate.quantize(_RATE_SCALE, rounding=ROUND_HALF_UP)
        return rate if rate > 0 else None

    # ================================================================ writes

    async def create(self, data: ClaimCreate) -> ClaimDetail:
        if not direction_allowed(data.kind, data.direction):
            raise _unprocessable(
                "claim_direction", kind=copy.CLAIM_KIND_LABELS[data.kind.value].lower()
            )
        currency = data.claimed.currency
        self._check_currency(currency)
        self._check_money(data.claimed, currency, positive=True)
        today = clock.now().date()
        if not dates_ok(data.incident_date, data.discovered_on, data.notified_on, today):
            raise _unprocessable("claim_dates")
        name, country = await self._counterparty(data.counterparty)
        shipment = await self._link("shipment", data.shipment_id, data.shipment_ref)
        order = await self._link("sales_order", data.sales_order_id, data.sales_order_ref)
        invoice = await self._link("invoice", data.invoice_id, data.invoice_ref)
        notice_days = await self._notice_days(data.policy_id)
        owner_id = data.owner_id
        if owner_id is None and self._ctx.actor_type is ActorType.HUMAN:
            owner_id = self._ctx.actor_id
        else:
            await self._check_owner(owner_id)
        fx_rate = (
            data.fx_rate if data.fx_rate is not None else await self._rule_rate(currency, today)
        )
        claim = Claim(
            id=new_id(),
            tenant_id=self._ctx.tenant_id,
            ref=await self._numbering.next(CLAIM_SERIES),
            kind=data.kind.value,
            direction=data.direction.value,
            status=ClaimStatus.DRAFT.value,
            title=data.title,
            counterparty_party_id=data.counterparty.party_id,
            counterparty_name=name,
            counterparty_country=country,
            counterparty_role=data.counterparty.role.value,
            shipment_id=shipment.id if shipment else None,
            sales_order_id=order.id if order else None,
            invoice_id=invoice.id if invoice else None,
            policy_id=data.policy_id,
            currency=currency,
            claimed_amount=data.claimed.amount,
            fx_rate=fx_rate,
            incident_date=data.incident_date,
            discovered_on=data.discovered_on,
            notified_on=data.notified_on,
            due_date=data.due_date,
            notice_due_on=notice_due(data.discovered_on, notice_days),
            suit_due_on=data.suit_due_on,
            description=data.description,
            quantity_affected=data.quantity_affected.value if data.quantity_affected else None,
            quantity_unit=data.quantity_affected.unit if data.quantity_affected else None,
            owner_id=owner_id,
            version=1,
            created_by=self._ctx.actor_id,
            updated_by=self._ctx.actor_id,
        )
        claim = await self._r.claims.add(claim)
        await self._timeline(claim, ClaimEventKind.CREATED)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=claim.id,
            summary=copy.CLAIMS["created"].format(ref=claim.ref, title=claim.title)[:500],
            changes=_audit_changes(claim, changes_between({}, _snapshot(claim))),
        )
        await self._event(claim, "claim.created", kind=claim.kind, direction=claim.direction)
        await sync_reminders(self._r.timers, claim, today=today)
        return await self._fresh(claim)

    async def update(
        self, claim_id: uuid.UUID, data: ClaimUpdate, *, expected_version: int
    ) -> ClaimDetail:
        claim = await self._writable(claim_id)
        if claim.status in CLOSED_CLAIM_STATUSES:
            raise ConflictError(
                copy.CLAIMS["claim_closed"].format(status=_label(claim.status)),
                details={"code": "claim_closed", "status": claim.status},
            )
        ensure_version(expected_version, claim.version)
        sent = data.model_fields_set
        before = _snapshot(claim)
        today = clock.now().date()
        await self._apply(claim, data, sent, today)
        changes = changes_between(before, _snapshot(claim))
        if not changes:
            return await self._fresh(claim)
        claim.version += 1
        claim.updated_by = self._ctx.actor_id
        await self._r.claims.flush()
        if "survey" in changes:
            await self._timeline(claim, ClaimEventKind.SURVEY, text=copy.CLAIMS["survey_updated"])
        edited = sorted(
            {copy.CLAIM_FIELD_LABELS.get(k, k) for k in changes if k != "survey"},
        )
        if edited:
            await self._timeline(
                claim,
                ClaimEventKind.EDIT,
                text=copy.CLAIMS["edited"].format(fields=", ".join(edited)),
            )
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=claim.id,
            summary=copy.CLAIMS["updated"].format(ref=claim.ref),
            changes=_audit_changes(claim, changes),
        )
        await self._event(claim, "claim.updated", fields=sorted(changes))
        await sync_reminders(self._r.timers, claim, today=today)
        return await self._fresh(claim)

    async def _apply(self, claim: Claim, data: ClaimUpdate, sent: set[str], today: date) -> None:
        if "title" in sent and data.title is not None:
            claim.title = data.title
        if "counterparty" in sent and data.counterparty is not None:
            name, country = await self._counterparty(data.counterparty)
            claim.counterparty_party_id = data.counterparty.party_id
            claim.counterparty_name = name
            claim.counterparty_country = country
            claim.counterparty_role = data.counterparty.role.value
        for kind, column in (
            ("shipment", "shipment_id"),
            ("sales_order", "sales_order_id"),
            ("invoice", "invoice_id"),
        ):
            ref_field = f"{kind}_ref"
            if column in sent or ref_field in sent:
                linked = await self._link(kind, getattr(data, column), getattr(data, ref_field))
                setattr(claim, column, linked.id if linked else None)
        # Money: one currency per claim.
        currency = claim.currency
        if "claimed" in sent and data.claimed is not None:
            currency = data.claimed.currency
            self._check_currency(currency)
            self._check_money(data.claimed, currency, positive=True)
        for name, column in (("assessed", "assessed_amount"), ("agreed", "agreed_amount")):
            value: ClaimMoney | None = getattr(data, name)
            if name in sent and value is not None:
                self._check_money(value, currency)
            elif (
                currency != claim.currency
                and name not in sent
                and getattr(claim, column) is not None
            ):
                # A stored amount was given in the old currency.
                raise _unprocessable("claim_currency", currency=currency)
        if "survey" in sent and data.survey is not None and data.survey.assessed_loss:
            self._check_money(data.survey.assessed_loss, currency)
        elif (
            currency != claim.currency
            and "survey" not in sent
            and claim.survey
            and claim.survey.get("assessed_loss")
        ):
            raise _unprocessable("claim_currency", currency=currency)
        currency_changed = currency != claim.currency
        if "claimed" in sent and data.claimed is not None:
            claim.currency = currency
            claim.claimed_amount = data.claimed.amount
        if "assessed" in sent:
            claim.assessed_amount = data.assessed.amount if data.assessed else None
        if "agreed" in sent:
            claim.agreed_amount = data.agreed.amount if data.agreed else None
        if "fx_rate" in sent and data.fx_rate is not None:
            claim.fx_rate = data.fx_rate
        elif currency_changed or "fx_rate" in sent:
            # A new currency, or the rate cleared: the workspace FX rule again.
            claim.fx_rate = await self._rule_rate(claim.currency, today)
        # Dates and deadlines.
        dates = {
            n: getattr(data, n) if n in sent else getattr(claim, n)
            for n in ("incident_date", "discovered_on", "notified_on")
        }
        if not dates_ok(
            dates["incident_date"], dates["discovered_on"], dates["notified_on"], today
        ):
            raise _unprocessable("claim_dates")
        for n in ("incident_date", "discovered_on", "notified_on", "due_date", "suit_due_on"):
            if n in sent:
                setattr(claim, n, getattr(data, n))
        if "policy_id" in sent:
            claim.policy_id = data.policy_id
        if {"policy_id", "discovered_on"} & sent:
            days = await self._notice_days(claim.policy_id, strict="policy_id" in sent)
            claim.notice_due_on = notice_due(claim.discovered_on, days)
        # The rest.
        if "description" in sent:
            claim.description = data.description
        if "quantity_affected" in sent:
            q = data.quantity_affected
            claim.quantity_affected = q.value if q else None
            claim.quantity_unit = q.unit if q else None
        if "owner_id" in sent:
            await self._check_owner(data.owner_id)
            claim.owner_id = data.owner_id
        if "survey" in sent:
            report = data.survey.report_evidence_id if data.survey else None
            if report is not None and report not in await self._r.claims.evidence_ids(
                claim.id, hide_cost=not self._costs_visible
            ):
                raise _unprocessable("survey_report_unknown")
            claim.survey = data.survey.model_dump(mode="json") if data.survey else None
        if "root_cause" in sent:
            claim.root_cause = data.root_cause.value if data.root_cause else None
        if "corrective_action" in sent:
            claim.corrective_action = data.corrective_action

    async def transition(
        self, claim_id: uuid.UUID, data: ClaimTransition, *, expected_version: int
    ) -> ClaimDetail:
        claim = await self._writable(claim_id)
        if data.to is ClaimStatus.SETTLED:
            raise _unprocessable("use_settlement")
        if not transition_allowed(claim.status, data.to, claim.direction):
            raise ConflictError(
                copy.CLAIMS["invalid_transition"].format(
                    status=_label(claim.status), to=_label(data.to.value)
                ),
                details={"code": "invalid_transition", "from": claim.status, "to": data.to.value},
            )
        if reason_needed(claim.status, data.to) and not reason_ok(data.reason):
            raise _unprocessable("reason_required", min=REASON_MIN)
        ensure_version(expected_version, claim.version)
        reason = (data.reason or "").strip() or None
        before = _snapshot(claim)
        previous = claim.status
        claim.status = data.to.value
        if data.to is ClaimStatus.REJECTED:
            claim.rejection_reason = reason
        elif data.to is ClaimStatus.WITHDRAWN:
            claim.withdrawal_reason = reason
        elif previous == ClaimStatus.REJECTED:
            # Reopened: the rejection no longer stands (its reason stays on the timeline).
            claim.rejection_reason = None
        claim.version += 1
        claim.updated_by = self._ctx.actor_id
        await self._r.claims.flush()
        await self._timeline(
            claim, ClaimEventKind.STATUS, from_status=previous, to_status=claim.status, text=reason
        )
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=claim.id,
            summary=copy.CLAIMS["status_changed"].format(
                ref=claim.ref, status=_label(previous), to=_label(claim.status)
            ),
            changes=changes_between(before, _snapshot(claim)),
        )
        await self._event(claim, "claim.status_changed", **{"from": previous, "to": claim.status})
        await sync_reminders(self._r.timers, claim, today=clock.now().date())
        return await self._fresh(claim)

    async def archive(self, claim_id: uuid.UUID, *, expected_version: int) -> None:
        """Drafts and claims that ended without money are archived; a settled claim stays on
        record and one in progress is withdrawn first (409 `claim_in_use`)."""
        claim = await self._writable(claim_id)
        if claim.status not in ARCHIVABLE_STATUSES:
            key = (
                "claim_in_use_settled"
                if claim.status == ClaimStatus.SETTLED
                else "claim_in_use_open"
            )
            raise ConflictError(
                copy.CLAIMS[key], details={"code": "claim_in_use", "status": claim.status}
            )
        ensure_version(expected_version, claim.version)
        claim.archived_at = clock.now()
        claim.version += 1
        claim.updated_by = self._ctx.actor_id
        await self._r.claims.flush()
        await self._r.timers.cancel_for_subject(SUBJECT, claim.id)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.ARCHIVE,
            subject_type=SUBJECT,
            subject_id=claim.id,
            summary=copy.CLAIMS["archived"].format(ref=claim.ref),
            changes={"archived_at": {"from": None, "to": claim.archived_at.isoformat()}},
        )
        await self._event(claim, "claim.archived")

    async def _writable(self, claim_id: uuid.UUID) -> Claim:
        """Order of answers (ADR 0074): 404, archived (409), then status and version."""
        claim = await self._r.claims.get_one(claim_id, lock=True)
        if claim is None:
            raise _not_found("not_found")
        if claim.archived_at is not None:
            raise ConflictError(
                copy.RECORDS["subject_archived"], details={"code": "subject_archived"}
            )
        return claim

    async def _timeline(
        self,
        claim: Claim,
        kind: ClaimEventKind,
        *,
        from_status: str | None = None,
        to_status: str | None = None,
        text: str | None = None,
    ) -> None:
        await self._r.claims.add_event(
            ClaimEvent(
                id=new_id(),
                tenant_id=self._ctx.tenant_id,
                claim_id=claim.id,
                at=clock.now(),
                by=self._ctx.actor_id,
                kind=kind.value,
                from_status=from_status,
                to_status=to_status,
                text=text,
            )
        )

    async def _event(self, claim: Claim, type_: str, **extra: Any) -> None:
        # No amounts in events: the activity feed is workspace-wide (ADR 0025 §5).
        await self._r.events.append(
            self._ctx,
            type=type_,
            subject_type=SUBJECT,
            subject_id=claim.id,
            payload={
                "label": copy.CLAIM_EVENTS[type_],
                "ref": claim.ref,
                "status": claim.status,
                **extra,
            },
        )

    # ================================================================ evidence

    async def add_evidence(
        self, claim_id: uuid.UUID, data: ClaimEvidenceInput, file: UploadedFile | None
    ) -> ClaimEvidenceRead:
        """Attach a file (stored as a document: scanned, hashed, size-capped) or an existing
        document of this workspace to the claim."""
        claim = await self._writable(claim_id)
        self._check_evidence_open(claim)
        if (file is None) == (data.document_id is None):
            raise _unprocessable("evidence_file_or_document")
        if file is not None:
            # On the claim's shipment, when it has one, so it shows with that shipment's documents.
            # Always type OTHER: a typed upload would become the shipment's next version of that
            # document (a photo must never replace the real bill of lading).
            meta = DocumentUploadMeta(shipment_id=claim.shipment_id)
            document_id = (await self._documents.upload(meta, file)).document.id
        else:
            assert data.document_id is not None
            document_id = await self._linkable(data.document_id)
        duplicate = ConflictError(
            copy.CLAIMS["evidence_duplicate"], details={"code": "evidence_duplicate"}
        )
        if await self._r.claims.evidence_for_document(claim.id, document_id) is not None:
            raise duplicate
        added = await self._r.claims.add_evidence(
            ClaimEvidence(
                id=new_id(),
                tenant_id=self._ctx.tenant_id,
                claim_id=claim.id,
                document_id=document_id,
                kind=data.kind.value,
                note=data.note or None,
                created_by=self._ctx.actor_id,
            )
        )
        if added is None:
            raise duplicate
        evidence = added
        [row] = await self._r.claims.evidence_rows(
            claim.id, evidence_id=evidence.id, hide_cost=not self._costs_visible
        )
        name = row.document.original_filename
        kind_label = copy.CLAIM_EVIDENCE_KIND_LABELS[evidence.kind]
        await self._timeline(
            claim,
            ClaimEventKind.EVIDENCE,
            text=copy.CLAIMS["evidence_added"].format(kind=kind_label, name=name),
        )
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=claim.id,
            summary=copy.CLAIMS["evidence_added_audit"].format(ref=claim.ref, name=name)[:500],
            changes={"evidence": {"from": None, "to": str(evidence.id)}},
        )
        await self._event(
            claim,
            "claim.evidence_added",
            evidence_id=str(evidence.id),
            document_id=str(document_id),
            evidence_kind=evidence.kind,
        )
        return self._evidence_read(row)

    async def remove_evidence(self, claim_id: uuid.UUID, evidence_id: uuid.UUID) -> None:
        """Unlink the evidence; the document stays, it may be used elsewhere."""
        claim = await self._writable(claim_id)
        self._check_evidence_open(claim)
        rows = await self._r.claims.evidence_rows(
            claim.id, evidence_id=evidence_id, hide_cost=not self._costs_visible
        )
        if not rows:
            raise _not_found("evidence_not_found")
        row = rows[0]
        await self._r.claims.remove_evidence(claim.id, evidence_id)
        # A survey that pointed at this report no longer has one.
        if claim.survey and claim.survey.get("report_evidence_id") == str(evidence_id):
            claim.survey = {**claim.survey, "report_evidence_id": None}
            claim.version += 1
            claim.updated_by = self._ctx.actor_id
            await self._r.claims.flush()
            await self._r.audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=SUBJECT,
                subject_id=claim.id,
                summary=copy.CLAIMS["updated"].format(ref=claim.ref),
                changes=_audit_changes(
                    claim, {"survey.report_evidence_id": {"from": str(evidence_id), "to": None}}
                ),
            )
        name = row.document.original_filename
        await self._timeline(
            claim,
            ClaimEventKind.EVIDENCE,
            text=copy.CLAIMS["evidence_removed"].format(name=name),
        )
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=claim.id,
            summary=copy.CLAIMS["evidence_removed_audit"].format(ref=claim.ref, name=name)[:500],
            changes={"evidence": {"from": str(evidence_id), "to": None}},
        )
        await self._event(
            claim,
            "claim.evidence_removed",
            evidence_id=str(evidence_id),
            document_id=str(row.document.id),
        )

    async def _linkable(self, document_id: uuid.UUID) -> uuid.UUID:
        """A current document this reader may see (ADR 0025: a cost document is 404 to those who
        may not see costs, as if it did not exist)."""
        try:
            doc = await self._documents.get(document_id)
        except (NotFoundError, PermissionDeniedError):
            raise _not_found("document_not_found") from None
        if not doc.is_current or doc.archived_at is not None:
            raise ConflictError(
                copy.CLAIMS["document_not_current"], details={"code": "document_not_current"}
            )
        return doc.id

    @staticmethod
    def _check_evidence_open(claim: Claim) -> None:
        if claim.status == ClaimStatus.SETTLED:
            raise ConflictError(
                copy.CLAIMS["claim_closed"].format(status=_label(claim.status)),
                details={"code": "claim_closed", "status": claim.status},
            )

    @staticmethod
    def _evidence_read(row: EvidenceRow) -> ClaimEvidenceRead:
        return ClaimEvidenceRead(
            id=row.evidence.id,
            kind=row.evidence.kind,
            file_name=row.document.original_filename,
            size_bytes=row.document.size_bytes,
            content_type=row.document.mime_type,
            note=row.evidence.note,
            uploaded_at=row.evidence.created_at,
            uploaded_by_name=row.uploader or copy.CLAIMS["former_member"],
            document_id=row.document.id,
        )

    # ================================================================ reads

    async def get(self, claim_id: uuid.UUID) -> ClaimDetail:
        claim = await self._r.claims.get_one(claim_id)
        if claim is None:
            raise _not_found("not_found")
        return await self._detail(claim)

    async def list(
        self,
        *,
        filters: ClaimFilter,
        group_by: ClaimGroupBy | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[ClaimRead] | ClaimBoard:
        ensure_can_see_archived(self._permissions, filters.include_archived)
        if group_by is not None:
            totals, rows = await self._r.claims.board(
                filters,
                group_by,
                per_group=limit or BOARD_ITEMS_DEFAULT,
                received_amounts_visible=self._amounts_visible,
            )
            labels = {
                ClaimGroupBy.STATUS: copy.CLAIM_STATUS_LABELS,
                ClaimGroupBy.KIND: copy.CLAIM_KIND_LABELS,
                ClaimGroupBy.DIRECTION: copy.CLAIM_DIRECTION_LABELS,
            }[group_by]
            return board_groups(group_by, totals, await self._reads(rows), labels)
        rows, next_cursor = await self._r.claims.search(filters, cursor=cursor, limit=limit)
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def _fresh(self, claim: Claim) -> ClaimDetail:
        await self._r.claims.flush()
        await self._r.claims.refresh(claim)
        return await self._detail(claim)

    async def _reads(self, rows: Sequence[Claim]) -> builtins.list[ClaimRead]:
        if not rows:
            return []
        labels = await self._r.claims.labels(rows, hide_cost=not self._costs_visible)
        base = await self._r.claims.base_currency(self._ctx.tenant_id)
        return [self._read(c, labels, base) for c in rows]

    async def _detail(self, claim: Claim) -> ClaimDetail:
        labels = await self._r.claims.labels([claim], hide_cost=not self._costs_visible)
        base = await self._r.claims.base_currency(self._ctx.tenant_id)
        row = self._read(claim, labels, base)
        events = await self._r.claims.events(claim.id)
        names = await self._r.claims.user_names([e.by for e in events if e.by is not None])
        visible = row.amounts_visible
        survey = None
        if claim.survey:
            stored = ClaimSurvey.model_validate(claim.survey)
            loss = stored.assessed_loss
            survey = ClaimSurveyRead(
                surveyor=stored.surveyor,
                appointed_on=stored.appointed_on,
                inspected_on=stored.inspected_on,
                location=stored.location,
                report_evidence_id=stored.report_evidence_id,
                assessed_loss=(
                    MoneyRead(amount=loss.amount, currency=loss.currency)
                    if loss is not None and visible
                    else None
                ),
                findings=stored.findings,
            )
        return ClaimDetail(
            **row.model_dump(),
            description=claim.description,
            quantity_affected=(
                QuantityRead(value=claim.quantity_affected, unit=claim.quantity_unit)
                if claim.quantity_affected is not None and claim.quantity_unit is not None
                else None
            ),
            root_cause=RootCause(claim.root_cause) if claim.root_cause else None,
            corrective_action=claim.corrective_action,
            survey=survey,
            settlement=None,
            recoveries=[],
            evidence=[
                self._evidence_read(row)
                for row in await self._r.claims.evidence_rows(
                    claim.id, hide_cost=not self._costs_visible
                )
            ],
            rejection_reason=claim.rejection_reason,
            withdrawal_reason=claim.withdrawal_reason,
            events=[
                ClaimEventRead(
                    at=e.at,
                    by_name=names.get(e.by) if e.by is not None else None,
                    kind=ClaimEventKind(e.kind),
                    from_=ClaimStatus(e.from_status) if e.from_status else None,
                    to=ClaimStatus(e.to_status) if e.to_status else None,
                    text=e.text,
                )
                for e in events
            ],
        )

    def _read(self, c: Claim, labels: ClaimLabels, base: str) -> ClaimRead:
        visible = self._amounts_visible or c.direction == ClaimDirection.FILED
        cur = c.currency
        shipment = labels.shipments.get(c.shipment_id) if c.shipment_id else None
        order = labels.orders.get(c.sales_order_id) if c.sales_order_id else None
        invoice = labels.invoices.get(c.invoice_id) if c.invoice_id else None
        buyer: str | None = None
        if c.direction == ClaimDirection.RECEIVED and c.counterparty_role == CounterpartyRole.BUYER:
            buyer = c.counterparty_name
        else:
            for linked in (shipment, order, invoice):
                if linked is not None and linked.customer_id in labels.parties:
                    buyer = labels.parties[linked.customer_id]
                    break
        zero = MoneyRead(amount=Decimal(0), currency=cur)
        base_amount = claimed_base(c.claimed_amount, cur, c.fx_rate, base)
        return ClaimRead(
            id=c.id,
            ref=c.ref,
            kind=ClaimKind(c.kind),
            direction=ClaimDirection(c.direction),
            status=ClaimStatus(c.status),
            status_label=copy.CLAIM_STATUS_LABELS[c.status],
            title=c.title,
            counterparty=ClaimCounterpartyRead(
                party_id=c.counterparty_party_id,
                name=c.counterparty_name,
                country=c.counterparty_country,
                role=CounterpartyRole(c.counterparty_role),
            ),
            buyer_name=buyer,
            shipment_id=c.shipment_id,
            shipment_ref=shipment.ref if shipment else None,
            sales_order_id=c.sales_order_id,
            sales_order_ref=order.ref if order else None,
            invoice_id=c.invoice_id,
            invoice_ref=invoice.ref if invoice else None,
            policy_id=c.policy_id,
            policy_no=labels.policies.get(c.policy_id) if c.policy_id else None,
            currency=cur,
            claimed=money(c.claimed_amount, cur) if visible else None,
            assessed=money(c.assessed_amount, cur) if visible else None,
            agreed=money(c.agreed_amount, cur) if visible else None,
            # Settlement and recoveries arrive with the settlement work: none yet.
            settled=None,
            recovered=zero if visible else None,
            net=zero if visible else None,
            claimed_base=money(base_amount, base) if visible else None,
            fx_rate=c.fx_rate if visible else None,
            incident_date=c.incident_date,
            discovered_on=c.discovered_on,
            notified_on=c.notified_on,
            due_date=c.due_date,
            notice_due_on=c.notice_due_on,
            suit_due_on=c.suit_due_on,
            time_bar=time_bar_of(c),
            owner_id=c.owner_id,
            owner_name=labels.users.get(c.owner_id) if c.owner_id else None,
            evidence_count=labels.evidence_counts.get(c.id, 0),
            settlement_pending=False,
            amounts_visible=visible,
            version=c.version,
            archived_at=c.archived_at,
            created_at=c.created_at,
            updated_at=c.updated_at,
        )
