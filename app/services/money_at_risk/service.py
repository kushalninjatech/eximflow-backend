"""Money at risk (#661, ADR 0701, HOM-04): the money the business is about to lose or has left
unclaimed, one line per record, with totals per kind, a grand total in the base currency at the
listed rates, and the money that was flagged and later came in (`recovered`).

Deterministic only: every line is an alert-feed rule's `RawAlert` with its amount (the feed's
functions are reused, never copied), plus the two kinds this ticket adds to the feed. AI ordering
and sentences (#671) sit on top; with AI off this list is what the member sees.

A member reads the kinds whose feed source they may read; entity scope is applied inside the
sources' queries (ADR 0130). The nightly snapshot (and `POST /money-at-risk/refresh`) runs every
kind workspace-wide, upserts one row per live item, and resolves the rows whose item is no longer
produced by looking at the record: `recovered`, `lost` or `cleared`.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Awaitable, Callable, Collection, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Final

from app.clients.queue.base import TaskQueue
from app.core import clock
from app.core.access_policy import AccessPolicy
from app.core.alert_constants import MAX_PER_SOURCE, AlertKind
from app.core.constants import ActorType, AuditAction
from app.core.copy.money_at_risk import (
    MONEY_AT_RISK_ACTION_LABELS,
    MONEY_AT_RISK_EXPLANATIONS,
    MONEY_AT_RISK_KIND_LABELS,
    MONEY_AT_RISK_TEXT,
)
from app.core.fx_constants import FxContractStatus
from app.core.money_at_risk_constants import (
    MONEY_AT_RISK_MAX_ITEMS,
    MONEY_AT_RISK_REFRESHED,
    MONEY_AT_RISK_SUBJECT,
    MONEY_AT_RISK_TENANT_TASK,
    NO_FEED_KINDS,
    MoneyAtRiskKind,
    MoneyAtRiskResolution,
    SuggestedActionCode,
    money_key,
)
from app.core.money_constants import DashboardPeriod
from app.core.payment_constants import IncentiveStatus, InvoiceStatus, RealisationStatus
from app.core.permissions import Permission
from app.core.rules_constants import LCStatus
from app.core.tenancy import TenantContext
from app.db.entities import entity_scope, set_entity_scope
from app.db.session import DbSession, SessionMaker, system_session, tenant_session
from app.models.money_at_risk import MoneyAtRiskItem
from app.models.scrip import ScripStatus
from app.models.tenant import Tenant
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.identity import TenantRepository
from app.repositories.maintenance import MaintenanceRepository
from app.repositories.money_at_risk import (
    MoneyAtRiskItemRepository,
    SnapshotItem,
    SubjectState,
)
from app.repositories.payments import PaymentRepositories
from app.schemas.alerts import AlertSubject
from app.schemas.dashboard import MoneyAtRiskBlock
from app.schemas.money import FxRateUsed
from app.schemas.money_at_risk import (
    MoneyAtRisk,
    MoneyAtRiskAction,
    MoneyAtRiskKindTotal,
    MoneyAtRiskLine,
)
from app.services.alerts.registry import AlertContext, RawAlert, source_for
from app.services.alerts.sources.lc import lc_presentations
from app.services.alerts.sources.money import (
    day_text,
    ebrc_missing,
    forward_cover,
    incentive_shortfalls,
    when_text,
)
from app.services.alerts.sources.money_at_risk import incentives_unclaimed, scrips_expiring
from app.services.alerts.sources.proceeds import ProceedsAlertSource
from app.services.money_at_risk.refunds_and_charges import (  # --- #672
    BANK_OVERCHARGE_FEED_KIND,
    REFUND_HELD_FEED_KIND,
    Direct,
    DirectItem,
    collect_bank_overcharges,
    collect_refunds_held,
    overcharge_recovered,  # --- #876
    resolve_bank_overcharge,
    resolve_refund_held,
)
from app.services.money_figures import Amount, Figures, listed_rates
from app.services.money_support import rate_used
from app.services.owner_dashboard_service import period_start
from app.services.payments.realised_fx import BaseRate
from app.services.payments_support import tenant_today

type Rule = Callable[[DbSession, AlertContext], Awaitable[list[RawAlert]]]
# --- #672 a kind computed from records directly (no feed alert behind it)
type DirectRule = Callable[[DbSession, AlertContext], Awaitable[Direct]]

_PROCEEDS = ProceedsAlertSource()

# Per money kind: the feed kind whose source decides who may read it, and the rule function.
RULES: Final[dict[MoneyAtRiskKind, tuple[AlertKind, Rule | DirectRule]]] = {
    MoneyAtRiskKind.INCENTIVE_UNCLAIMED: (AlertKind.INCENTIVE_UNCLAIMED, incentives_unclaimed),
    MoneyAtRiskKind.INCENTIVE_NOT_CREDITED: (
        AlertKind.INCENTIVE_NOT_CREDITED,
        incentive_shortfalls,
    ),
    MoneyAtRiskKind.SCRIP_EXPIRING: (AlertKind.SCRIP_EXPIRING, scrips_expiring),
    MoneyAtRiskKind.PROCEEDS_DEADLINE: (AlertKind.PROCEEDS_DEADLINE_PASSED, _PROCEEDS.collect),
    MoneyAtRiskKind.EBRC_MISSING: (AlertKind.EBRC_MISSING, ebrc_missing),
    MoneyAtRiskKind.FORWARD_COVER_UNUSED: (AlertKind.FORWARD_COVER_MATURING, forward_cover),
    MoneyAtRiskKind.LC_PRESENTATION_CLOSING: (AlertKind.LC_PRESENTATION_CLOSING, lc_presentations),
    # --- #672 refunds held and bank charges: the feed kind only decides who may read them
    MoneyAtRiskKind.REFUND_HELD: (REFUND_HELD_FEED_KIND, collect_refunds_held),
    MoneyAtRiskKind.BANK_OVERCHARGE: (BANK_OVERCHARGE_FEED_KIND, collect_bank_overcharges),
}

# The feed kind a raw alert carries → the money kind.
MONEY_KIND_OF: Final[dict[AlertKind, MoneyAtRiskKind]] = {
    AlertKind.INCENTIVE_UNCLAIMED: MoneyAtRiskKind.INCENTIVE_UNCLAIMED,
    AlertKind.INCENTIVE_NOT_CREDITED: MoneyAtRiskKind.INCENTIVE_NOT_CREDITED,
    AlertKind.SCRIP_EXPIRING: MoneyAtRiskKind.SCRIP_EXPIRING,
    AlertKind.PROCEEDS_DEADLINE_PASSED: MoneyAtRiskKind.PROCEEDS_DEADLINE,
    AlertKind.PROCEEDS_DEADLINE_NEAR: MoneyAtRiskKind.PROCEEDS_DEADLINE,
    AlertKind.EBRC_MISSING: MoneyAtRiskKind.EBRC_MISSING,
    AlertKind.FORWARD_COVER_MATURING: MoneyAtRiskKind.FORWARD_COVER_UNUSED,
    AlertKind.LC_PRESENTATION_CLOSING: MoneyAtRiskKind.LC_PRESENTATION_CLOSING,
}

_ACTION: Final[dict[MoneyAtRiskKind, SuggestedActionCode]] = {
    MoneyAtRiskKind.INCENTIVE_UNCLAIMED: SuggestedActionCode.FILE_CLAIM,
    MoneyAtRiskKind.INCENTIVE_NOT_CREDITED: SuggestedActionCode.FOLLOW_UP_CLAIM,
    MoneyAtRiskKind.SCRIP_EXPIRING: SuggestedActionCode.USE_OR_TRANSFER_SCRIP,
    MoneyAtRiskKind.PROCEEDS_DEADLINE: SuggestedActionCode.CHASE_BUYER,
    MoneyAtRiskKind.EBRC_MISSING: SuggestedActionCode.CHASE_BANK_CERTIFICATE,
    MoneyAtRiskKind.FORWARD_COVER_UNUSED: SuggestedActionCode.USE_OR_ROLL_OVER_COVER,
    MoneyAtRiskKind.LC_PRESENTATION_CLOSING: SuggestedActionCode.PRESENT_DOCUMENTS,
}

ALL_KINDS: Final = tuple(MoneyAtRiskKind)


# ---------------------------------------------------------------- pure rules (hermetic tests)


@dataclass(frozen=True)
class RiskItem:
    """One record's money at risk, before rates."""

    key: str
    kind: MoneyAtRiskKind
    raw: RawAlert
    currency: str
    amount: Decimal
    action: SuggestedActionCode
    passed: bool


def risk_item(raw: RawAlert, today: date) -> RiskItem | None:
    """The money-at-risk item of a feed alert; `None` for a kind that is not money at risk, an
    alert without an amount, or an amount of 0."""
    kind = MONEY_KIND_OF.get(raw.kind)
    if kind is None or raw.amount is None:
        return None
    currency, amount = raw.amount
    if not currency or amount <= 0:
        return None
    passed = raw.due_on is not None and raw.due_on < today
    action = _ACTION[kind]
    if kind is MoneyAtRiskKind.INCENTIVE_UNCLAIMED and (
        raw.params.get("status") == IncentiveStatus.BLOCKED.value
    ):
        action = SuggestedActionCode.CLEAR_BLOCKER
    if kind is MoneyAtRiskKind.PROCEEDS_DEADLINE and passed:
        action = SuggestedActionCode.REQUEST_EXTENSION
    return RiskItem(
        key=money_key(kind, raw.subject_type, raw.subject_id),
        kind=kind,
        raw=raw,
        currency=currency,
        amount=amount,
        action=action,
        passed=passed,
    )


def direct_item(item: DirectItem, today: date) -> RiskItem | None:
    """--- #672 the item of a kind computed without the feed; `None` for an amount of 0."""
    if item.amount <= 0:
        return None
    raw = item.raw
    return RiskItem(
        key=money_key(item.kind, raw.subject_type, raw.subject_id),
        kind=item.kind,
        raw=raw,
        currency=item.currency,
        amount=item.amount,
        action=item.action,
        passed=raw.due_on is not None and raw.due_on < today,
    )


# --- #672 one item per claim: a held refund replaces the claim's incentive item.
CLAIM_KINDS: Final = frozenset(
    {MoneyAtRiskKind.INCENTIVE_UNCLAIMED, MoneyAtRiskKind.INCENTIVE_NOT_CREDITED}
)


def one_item_per_claim(items: Sequence[RiskItem]) -> builtins.list[RiskItem]:
    """--- #672 drop the incentive items of claims listed as `refund_held`."""
    held = {i.raw.subject_id for i in items if i.kind is MoneyAtRiskKind.REFUND_HELD}
    return [i for i in items if not (i.kind in CLAIM_KINDS and i.raw.subject_id in held)]


def order_key(item: RiskItem, base_amount: Decimal | None) -> tuple[int, Decimal, int, int, str]:
    """Base amount, largest first; items without one after those with one (largest original
    amount first); then the earliest due date (none last); then the key."""
    due = item.raw.due_on
    return (
        0 if base_amount is not None else 1,
        -(base_amount if base_amount is not None else item.amount),
        1 if due is None else 0,
        0 if due is None else due.toordinal(),
        item.key,
    )


class _Params(dict[str, str]):
    def __missing__(self, key: str) -> str:
        return ""


def explanation(item: RiskItem, today: date) -> str:
    raw = item.raw
    due = raw.due_on
    template_key = item.kind.value
    if item.kind is MoneyAtRiskKind.PROCEEDS_DEADLINE and item.passed:
        template_key = "proceeds_deadline_passed"
    elif item.action is SuggestedActionCode.CLEAR_BLOCKER:
        template_key = "incentive_unclaimed_blocked"
    params = _Params(
        amount=f"{item.currency} {item.amount:,.2f}",
        ref=raw.subject_ref or MONEY_AT_RISK_TEXT["no_ref"],
        date=day_text(due) if due is not None else MONEY_AT_RISK_TEXT["no_date"],
        when=when_text((due - today).days) if due is not None else MONEY_AT_RISK_TEXT["no_date"],
        customer=raw.params.get("customer") or MONEY_AT_RISK_TEXT["no_customer"],
    )
    if item.kind in NO_FEED_KINDS:  # --- #672 their own params (programme, bank, date, ...)
        params.update(raw.params)
    return MONEY_AT_RISK_EXPLANATIONS[template_key].format_map(params)


def resolution_for(
    kind: MoneyAtRiskKind, subject_type: str, state: SubjectState | None
) -> MoneyAtRiskResolution:
    """How an item that is no longer produced ended, from its record now."""
    # --- #672 the two kinds without a feed alert resolve by their own rules
    if kind is MoneyAtRiskKind.REFUND_HELD:
        return resolve_refund_held(state if subject_type == "incentive_claim" else None)
    if kind is MoneyAtRiskKind.BANK_OVERCHARGE:
        return resolve_bank_overcharge(state)
    cleared = MoneyAtRiskResolution.CLEARED
    if state is None:
        return cleared
    status = state.status
    if subject_type == "incentive_claim":
        if state.received_in_full:
            return MoneyAtRiskResolution.RECOVERED
        if status in (IncentiveStatus.REJECTED.value, IncentiveStatus.EXPIRED.value):
            return MoneyAtRiskResolution.LOST
        # Claimed or sanctioned: an unclaimed item moved into "not credited" (counted there).
        return cleared
    if subject_type == "scrip":
        if status in (ScripStatus.USED.value, ScripStatus.TRANSFERRED.value):
            return MoneyAtRiskResolution.RECOVERED
        if status == ScripStatus.EXPIRED.value:
            return MoneyAtRiskResolution.LOST
        return cleared
    if subject_type == "invoice":
        if status == InvoiceStatus.PAID.value:
            return MoneyAtRiskResolution.RECOVERED
        return cleared
    if subject_type == "realisation":
        if status == RealisationStatus.COMPLETE.value or (
            state.certificate_linked and status != RealisationStatus.CANCELLED.value
        ):
            return MoneyAtRiskResolution.RECOVERED
        return cleared
    if subject_type == "fx_contract":
        if state.archived:
            return cleared
        if status == FxContractStatus.UTILISED.value:
            return MoneyAtRiskResolution.RECOVERED
        if status in (FxContractStatus.EXPIRED.value, FxContractStatus.CANCELLED.value):
            return MoneyAtRiskResolution.LOST
        return cleared
    if subject_type == "letter_of_credit":
        if state.lodged:
            return MoneyAtRiskResolution.RECOVERED
        if status in (LCStatus.EXPIRED.value, LCStatus.CLOSED.value, LCStatus.CANCELLED.value):
            return MoneyAtRiskResolution.LOST
        return cleared
    return cleared


def one_recovery_per_money(
    subject_type: str,
    resolution: MoneyAtRiskResolution,
    state: SubjectState | None,
    recovered_invoices: Collection[uuid.UUID],
) -> MoneyAtRiskResolution:
    """A paid invoice was already counted `recovered`; the realisation record opened for the same
    money is then `cleared`, so the money counts once."""
    if (
        subject_type == "realisation"
        and resolution is MoneyAtRiskResolution.RECOVERED
        and state is not None
        and state.invoice_id is not None
        and state.invoice_id in recovered_invoices
    ):
        return MoneyAtRiskResolution.CLEARED
    return resolution


def to_resolve(
    rows: Sequence[MoneyAtRiskItem], capped: Collection[MoneyAtRiskKind]
) -> builtins.list[MoneyAtRiskItem]:
    """Rows no longer produced that may be resolved: never those of a kind whose rule hit its cap
    (an item past the cap is still there, just not read this time); they stay open."""
    return [r for r in rows if MoneyAtRiskKind(r.kind) not in capped]


# ---------------------------------------------------------------- collection


@dataclass(frozen=True)
class Collected:
    items: builtins.list[RiskItem]
    # Kinds whose rule returned as many records as it reads (more may exist).
    capped: frozenset[MoneyAtRiskKind]


def system_context(tenant: Tenant | None, now: datetime) -> AlertContext:
    """Every permission, every amount: the snapshot's view of the workspace."""
    return AlertContext(
        today=tenant_today(tenant),
        now=now,
        base_currency=tenant.base_currency if tenant is not None else "USD",
        amounts_visible=True,
        tenant=tenant,
        policy=AccessPolicy.build(Permission),
        user_id=None,
    )


async def collect(
    db: DbSession,
    actx: AlertContext,
    permissions: Collection[Permission] | None,
    kinds: Collection[MoneyAtRiskKind] = ALL_KINDS,
) -> Collected:
    """The live items of `kinds` a member with `permissions` may read (None: every kind), one
    per key, and the kinds whose rule hit its cap (`MAX_PER_SOURCE`)."""
    out: dict[str, RiskItem] = {}
    capped: set[MoneyAtRiskKind] = set()
    # --- #672 the incentive kinds need the held refunds, to list each claim once
    run = set(kinds)
    if run & CLAIM_KINDS:
        run.add(MoneyAtRiskKind.REFUND_HELD)
    for kind in ALL_KINDS:
        if kind not in run:
            continue
        feed_kind, rule = RULES[kind]
        source = source_for(feed_kind)
        if source is None:
            continue
        if permissions is not None and source.read_permission not in permissions:
            continue
        result = await rule(db, actx)
        # --- #672 a kind without a feed alert returns its items directly
        if isinstance(result, Direct):
            if result.capped:
                capped.add(kind)
            for direct in result.items:
                found = direct_item(direct, actx.today)
                if found is not None and found.kind is kind:
                    out.setdefault(found.key, found)
            continue
        raws = result
        if len(raws) >= MAX_PER_SOURCE:
            capped.add(kind)
        for raw in raws:
            item = risk_item(raw, actx.today)
            if item is not None and item.kind is kind:
                out.setdefault(item.key, item)
    # --- #672 one item per claim, then only the kinds asked for
    items = [i for i in one_item_per_claim(list(out.values())) if i.kind in kinds]
    return Collected(items, frozenset(c for c in capped if c in kinds))


@contextmanager
def _workspace_wide(db: DbSession) -> Iterator[None]:
    """Lift a restricted member's entity filter for the snapshot (RLS still applies: the tenant's
    session is unchanged), and put it back afterwards."""
    session = db.sync_session
    scope = entity_scope(session)
    set_entity_scope(session, None)
    try:
        yield
    finally:
        set_entity_scope(session, scope)


@dataclass(frozen=True)
class SnapshotReport:
    items: int
    recovered: int
    lost: int
    cleared: int
    changed: int


async def run_snapshot(db: DbSession, tenant: Tenant, now: datetime) -> SnapshotReport:
    """Upsert every live item and resolve the rows whose item is no longer produced. Idempotent:
    a second run the same day with the same records changes nothing."""
    actx = system_context(tenant, now)
    today = actx.today
    repo = MoneyAtRiskItemRepository(db)
    with _workspace_wide(db):
        collected = await collect(db, actx, None)
        items = collected.items
        changed = await repo.upsert(
            tenant.id,
            [
                SnapshotItem(
                    key=i.key,
                    kind=i.kind.value,
                    subject_type=i.raw.subject_type,
                    subject_id=i.raw.subject_id,
                    currency=i.currency,
                    amount=i.amount,
                )
                for i in items
            ],
            today,
        )
        gone = to_resolve(await repo.open_rows({i.key for i in items}), collected.capped)
        ids_by_type: dict[str, set[uuid.UUID]] = {}
        for row in gone:
            ids_by_type.setdefault(row.subject_type, set()).add(row.subject_id)
        states = await repo.subject_states(ids_by_type)
        decided: dict[uuid.UUID, MoneyAtRiskResolution] = {}
        for row in gone:
            decided[row.id] = resolution_for(
                MoneyAtRiskKind(row.kind),
                row.subject_type,
                states.get((row.subject_type, row.subject_id)),
            )
        # One recovery per money: invoices recovered before or in this run.
        source_invoices = {
            st.invoice_id
            for (subject_type, _), st in states.items()
            if subject_type == "realisation" and st.invoice_id is not None
        }
        recovered_invoices = await repo.recovered_invoices(source_invoices) | {
            row.subject_id
            for row in gone
            if row.subject_type == "invoice" and decided[row.id] is MoneyAtRiskResolution.RECOVERED
        }
        by_resolution: dict[MoneyAtRiskResolution, builtins.list[uuid.UUID]] = {
            r: [] for r in MoneyAtRiskResolution
        }
        for row in gone:
            resolution = one_recovery_per_money(
                row.subject_type,
                decided[row.id],
                states.get((row.subject_type, row.subject_id)),
                recovered_invoices,
            )
            by_resolution[resolution].append(row.id)
        for resolution, ids in by_resolution.items():
            await repo.resolve_many(ids, resolution, today)
        counts = {r: len(ids) for r, ids in by_resolution.items()}
        # --- #876 (a) a refunded overcharge recovers the refund, capped at the overcharge
        amounts: dict[uuid.UUID, Decimal] = {}
        recovered_ids = set(by_resolution[MoneyAtRiskResolution.RECOVERED])
        for row in gone:
            if row.kind == MoneyAtRiskKind.BANK_OVERCHARGE.value and row.id in recovered_ids:
                state = states.get((row.subject_type, row.subject_id))
                amount = overcharge_recovered(state, row.last_amount)
                if amount is not None:
                    amounts[row.id] = amount
        # --- #876 (b) late and withdrawn answers re-resolve rows already resolved
        late = await late_bank_answers(
            repo,
            {i.key for i in items if i.kind is MoneyAtRiskKind.BANK_OVERCHARGE},
            {r.id for r in gone},
            collected.capped,
            today,
        )
        amounts.update(late.amounts)
        await repo.set_recovered_amounts(amounts)
        for resolution, count in late.counts.items():
            counts[resolution] += count
    return SnapshotReport(
        items=len(items),
        recovered=counts[MoneyAtRiskResolution.RECOVERED],
        lost=counts[MoneyAtRiskResolution.LOST],
        cleared=counts[MoneyAtRiskResolution.CLEARED],
        changed=changed + len(gone) + sum(late.counts.values()),
    )


# --- #876 bank charge disputes: answers recorded after the row was resolved
@dataclass(frozen=True)
class LateAnswers:
    counts: dict[MoneyAtRiskResolution, int]
    # Row id -> recovered amount, for the rows re-resolved `recovered`.
    amounts: dict[uuid.UUID, Decimal]


async def late_bank_answers(
    repo: MoneyAtRiskItemRepository,
    live_keys: Collection[str],
    just_resolved: Collection[uuid.UUID],
    capped: Collection[MoneyAtRiskKind],
    today: date,
) -> LateAnswers:
    """`live_keys`: the `bank_overcharge` keys produced this run.

    Every resolved `bank_overcharge` row whose item is not produced is re-checked against
    the receipt's live answer; one that ends differently now (resolution or recovered amount) is
    re-resolved today. Rows still produced are left to the upsert (it reopens them); none when the
    kind hit its cap (a row past the cap may still be live)."""
    kind = MoneyAtRiskKind.BANK_OVERCHARGE
    counts = {r: 0 for r in MoneyAtRiskResolution}
    if kind in capped:
        return LateAnswers(counts, {})
    rows = [r for r in await repo.resolved_rows(kind.value, live_keys) if r.id not in just_resolved]
    if not rows:
        return LateAnswers(counts, {})
    states = await repo.subject_states({"payment": {r.subject_id for r in rows}})
    groups: dict[MoneyAtRiskResolution, builtins.list[uuid.UUID]] = {
        r: [] for r in MoneyAtRiskResolution
    }
    amounts: dict[uuid.UUID, Decimal] = {}
    for row in rows:
        state = states.get((row.subject_type, row.subject_id))
        resolution = resolve_bank_overcharge(state)
        amount = (
            overcharge_recovered(state, row.last_amount)
            if resolution is MoneyAtRiskResolution.RECOVERED
            else None
        )
        if row.resolution == resolution.value and row.recovered_amount == amount:
            continue
        groups[resolution].append(row.id)
        if amount is not None:
            amounts[row.id] = amount
    for resolution, ids in groups.items():
        await repo.resolve_many(ids, resolution, today)
        counts[resolution] = len(ids)
    return LateAnswers(counts, amounts)


def refreshed_payload(report: SnapshotReport) -> dict[str, int]:
    return {"items": report.items, "recovered": report.recovered, "lost": report.lost}


# ---------------------------------------------------------------- the member's view


@dataclass(frozen=True)
class MoneyAtRiskParts:
    """What the list needs before rates: the live items and the recovered sums."""

    tenant: Tenant | None
    actx: AlertContext
    items: builtins.list[RiskItem]
    recovered: builtins.list[Amount] | None
    recovered_since: date
    capped: frozenset[MoneyAtRiskKind] = frozenset()

    @property
    def currencies(self) -> set[str]:
        return {i.currency for i in self.items} | {a.currency for a in self.recovered or []}


class MoneyAtRiskService:
    def __init__(
        self,
        ctx: TenantContext,
        db: DbSession,
        repos: PaymentRepositories,
        *,
        permissions: Collection[Permission],
        policy: AccessPolicy,
        user_id: uuid.UUID | None,
    ) -> None:
        self._ctx = ctx
        self._db = db
        self._repos = repos
        self._permissions = frozenset(permissions)
        self._policy = policy
        self._user_id = user_id
        self._items = MoneyAtRiskItemRepository(db)
        self._audit = AuditRepository(db)
        self._events = EventRepository(db)

    async def list(self, kinds: Sequence[MoneyAtRiskKind] = ()) -> MoneyAtRisk:
        parts = await self.parts(kinds=kinds or ALL_KINDS)
        base = parts.actx.base_currency
        rates = await listed_rates(self._repos, parts.currencies - {base}, base, parts.actx.today)
        return await self._build(parts, Figures(base, rates), rates_list(rates))

    async def lines(self) -> MoneyAtRiskLines:
        """Every line (no 200 cap), in the list's order, with the rates it used (#866: the
        government view totals over every line). `first_seen_on` is today on these lines (the
        snapshot table is not read); the list's own lines carry the real date."""
        parts = await self.parts(kinds=ALL_KINDS)
        base = parts.actx.base_currency
        rates = await listed_rates(self._repos, parts.currencies - {base}, base, parts.actx.today)
        fig = Figures(base, rates)
        return MoneyAtRiskLines(
            generated_at=parts.actx.now,
            as_of=parts.actx.today,
            base_currency=base,
            rates=rates_list(rates),
            missing_rates=missing_of(parts, rates_list(rates)),
            lines=lines_of(parts, fig),
            fig=fig,
            capped=bool(parts.capped),
        )

    async def refresh(self, kinds: Sequence[MoneyAtRiskKind] = ()) -> MoneyAtRisk:
        tenant = await TenantRepository(self._db).get(self._ctx.tenant_id)
        if tenant is None:  # pragma: no cover - the request resolved its workspace
            return await self.list(kinds)
        report = await run_snapshot(self._db, tenant, clock.now())
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=MONEY_AT_RISK_SUBJECT,
            subject_id=self._ctx.tenant_id,
            summary=MONEY_AT_RISK_TEXT["refreshed"].format(**refreshed_payload(report)),
            changes={"snapshot": {"from": None, "to": refreshed_payload(report)}},
        )
        await self._events.append(
            self._ctx,
            type=MONEY_AT_RISK_REFRESHED,
            subject_type=MONEY_AT_RISK_SUBJECT,
            subject_id=self._ctx.tenant_id,
            payload=refreshed_payload(report),
        )
        return await self.list(kinds)

    async def parts(
        self,
        *,
        kinds: Collection[MoneyAtRiskKind] = ALL_KINDS,
        tenant: Tenant | None = None,
    ) -> MoneyAtRiskParts:
        if tenant is None:
            tenant = await TenantRepository(self._db).get(self._ctx.tenant_id)
        actx = AlertContext(
            today=tenant_today(tenant),
            now=clock.now(),
            base_currency=tenant.base_currency if tenant is not None else "USD",
            amounts_visible=Permission.FINANCE_READ in self._permissions,
            tenant=tenant,
            policy=self._policy,
            user_id=self._user_id,
        )
        collected = await collect(self._db, actx, self._permissions, kinds)
        items = collected.items
        fiscal_month = tenant.fiscal_year_start_month if tenant is not None else 1
        since = period_start(actx.today, DashboardPeriod.YEAR, fiscal_month)
        recovered = None
        if self._ctx.entity_scope is None and entity_scope(self._db.sync_session) is None:
            recovered = [
                Amount(r.currency, r.amount, r.count)
                for r in await self._items.recovered(since, [k.value for k in kinds])
            ]
        return MoneyAtRiskParts(tenant, actx, items, recovered, since, collected.capped)

    def block(self, parts: MoneyAtRiskParts, fig: Figures) -> MoneyAtRiskBlock:
        """The owner dashboard's figure, at the dashboard's rates (the same listed rates)."""
        return MoneyAtRiskBlock(
            total=fig.make(Amount(i.currency, i.amount, 1) for i in parts.items),
            recovered=fig.make(parts.recovered) if parts.recovered is not None else None,
            count=len(parts.items),
            href="/money-at-risk",
        )

    async def _build(
        self, parts: MoneyAtRiskParts, fig: Figures, rates: builtins.list[FxRateUsed]
    ) -> MoneyAtRisk:
        today = parts.actx.today
        based = [(i, fig.make([Amount(i.currency, i.amount, 1)]).base) for i in parts.items]
        based.sort(key=lambda pair: order_key(pair[0], pair[1]))
        shown = based[:MONEY_AT_RISK_MAX_ITEMS]
        first_seen = await self._items.first_seen([i.key for i, _ in shown])
        total = fig.make(Amount(i.currency, i.amount, 1) for i in parts.items)
        return MoneyAtRisk(
            generated_at=parts.actx.now,
            as_of=today,
            base_currency=parts.actx.base_currency,
            rates=rates,
            missing_rates=sorted(
                {c for c in parts.currencies if c != parts.actx.base_currency}
                - {r.currency for r in rates}
            ),
            total=total,
            recovered=fig.make(parts.recovered) if parts.recovered is not None else None,
            recovered_since=parts.recovered_since,
            kinds=[
                MoneyAtRiskKindTotal(
                    kind=kind,
                    label=MONEY_AT_RISK_KIND_LABELS[kind.value],
                    count=sum(1 for i in parts.items if i.kind is kind),
                    total=fig.make(
                        Amount(i.currency, i.amount, 1) for i in parts.items if i.kind is kind
                    ),
                )
                for kind in ALL_KINDS
            ],
            items=[_line(i, base, today, first_seen.get(i.key, today)) for i, base in shown],
            # More lines than shown, or a rule read as many records as it reads (more may exist).
            truncated=len(based) > len(shown) or bool(parts.capped),
        )


@dataclass(frozen=True)
class MoneyAtRiskLines:
    """Every money-at-risk line before the list's cap, with the figures' rates (#866)."""

    generated_at: datetime
    as_of: date
    base_currency: str
    rates: builtins.list[FxRateUsed]
    missing_rates: builtins.list[str]
    lines: builtins.list[MoneyAtRiskLine]
    fig: Figures
    # A rule read as many records as it reads: more may exist.
    capped: bool = False


def missing_of(parts: MoneyAtRiskParts, rates: builtins.list[FxRateUsed]) -> builtins.list[str]:
    return sorted(
        {c for c in parts.currencies if c != parts.actx.base_currency} - {r.currency for r in rates}
    )


def lines_of(parts: MoneyAtRiskParts, fig: Figures) -> builtins.list[MoneyAtRiskLine]:
    """All lines in the list's order (largest base amount first), uncapped."""
    today = parts.actx.today
    based = [(i, fig.make([Amount(i.currency, i.amount, 1)]).base) for i in parts.items]
    based.sort(key=lambda pair: order_key(pair[0], pair[1]))
    return [_line(i, base, today, today) for i, base in based]


def rates_list(rates: dict[str, BaseRate]) -> builtins.list[FxRateUsed]:
    return sorted((rate_used(r) for r in rates.values()), key=lambda r: r.currency)


def _line(item: RiskItem, base: Decimal | None, today: date, first_seen: date) -> MoneyAtRiskLine:
    raw = item.raw
    return MoneyAtRiskLine(
        key=item.key,
        kind=item.kind,
        kind_label=MONEY_AT_RISK_KIND_LABELS[item.kind.value],
        currency=item.currency,
        amount=item.amount,
        base_amount=base,
        due_on=raw.due_on,
        days_left=(raw.due_on - today).days if raw.due_on is not None else None,
        subject=AlertSubject(
            type=raw.subject_type, id=raw.subject_id, ref=raw.subject_ref, href=raw.href
        ),
        explanation=explanation(item, today),
        suggested_action=MoneyAtRiskAction(
            code=item.action, label=MONEY_AT_RISK_ACTION_LABELS[item.action.value]
        ),
        first_seen_on=first_seen,
    )


# ---------------------------------------------------------------- nightly


class MoneyAtRiskSnapshot:
    """Beat fans out one task per active workspace each night; each runs the snapshot in its own
    tenant transaction (system actor, every permission, no entity scope) and appends one
    `money_at_risk.refreshed` event. No audit rows: this is system bookkeeping."""

    def __init__(self, sessions: SessionMaker, *, max_tenants: int = 5000) -> None:
        self._sessions = sessions
        self._max_tenants = max_tenants

    async def fan_out(self, queue: TaskQueue) -> int:
        async with system_session(self._sessions) as s:
            tenants = await MaintenanceRepository(s).active_tenant_ids(limit=self._max_tenants)
        for tenant_id in tenants:
            ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
            await queue.enqueue(MONEY_AT_RISK_TENANT_TASK, ctx, {})
        return len(tenants)

    async def snapshot_tenant(self, ctx: TenantContext, *, now: datetime) -> SnapshotReport:
        system = TenantContext(tenant_id=ctx.tenant_id, actor_type=ActorType.SYSTEM)
        async with tenant_session(system, self._sessions) as db:
            tenant = await TenantRepository(db).get(ctx.tenant_id)
            if tenant is None:
                return SnapshotReport(items=0, recovered=0, lost=0, cleared=0, changed=0)
            report = await run_snapshot(db, tenant, now)
            await EventRepository(db).append(
                system,
                type=MONEY_AT_RISK_REFRESHED,
                subject_type=MONEY_AT_RISK_SUBJECT,
                subject_id=ctx.tenant_id,
                payload=refreshed_payload(report),
            )
            return report
