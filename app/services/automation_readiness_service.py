"""Autonomy gate evidence and the readiness screen (ADR 0213, ADR 0210 §5.1 and §5.4).

- `GateEvidenceSource` gathers, for one workspace, what `evaluate_gate` checks: shadow comparisons
  and real human decisions of the last 90 days, critical errors among the last 200 items, and the
  job's golden-set pass^5 from the nightly eval results. `DbGateEvidence` reads them in the
  caller's tenant transaction (RLS scopes every query), grouped per (action type, recipient class)
  so the readiness screen costs a fixed number of queries.
- `require_gate` is what raising a level calls (`PUT /automations/{key}/policy`, "allow
  similar"): 409 `autonomy_gate_not_met` naming what is missing.
- `AutomationReadinessService` builds `GET /automations/{key}/readiness`. It only reads: no model
  is called, so it works the same with every AI feature off.
"""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal, Protocol

from app.ai.evals.results import EvalResults, ResultsFileError, SuiteStatus, load_results
from app.core import clock, copy
from app.core.approval_constants import (
    AUTOMATION_ACTIONS,
    ActionType,
    ApprovalStatus,
    AutomationKey,
    AutonomyLevel,
    RecipientClass,
    RejectReasonCode,
)
from app.core.autonomy_gates import (
    CRITICAL_WINDOW,
    EVIDENCE_WINDOW_DAYS,
    GOLDEN,
    ApprovalTally,
    Gate,
    GateEvidence,
    GateResult,
    GoldenReader,
    GoldenResult,
    evaluate_gate,
    gate_for,
    golden_not_run,
    missing,
    shadow_jobs,
)
from app.core.exceptions import ConflictError, NotFoundError
from app.core.shadow import GRADED_VERDICTS, MetricKey
from app.core.shadow_metrics import ShadowAgreement
from app.core.stats import Rate, rate
from app.core.tenancy import TenantContext
from app.repositories.approval import (
    ApprovalKeyCounts,
    ApprovalRepositories,
    AutonomyEvidenceRepository,
    DecisionExample,
    PairKey,
    RecentCritical,
)
from app.repositories.shadow import AIJobMetricRepository, MetricRow
from app.schemas.automation import (
    AutomationReadinessRead,
    GateEvidenceRead,
    GateRead,
    MeasuredRate,
    ReadinessExampleRead,
    ReadinessRowRead,
)

GATE_NOT_MET = "autonomy_gate_not_met"
# The nightly eval results (plan §7). Deployment-wide, not per tenant.
RESULTS_PATH = Path(__file__).resolve().parents[2] / "evals" / "results" / "latest.json"
VOLUME_WINDOW = timedelta(days=30)
MAX_EXAMPLES = 5

_OUTCOMES: dict[str, Literal["approved", "edited", "rejected"]] = {
    ApprovalStatus.APPROVED.value: "approved",
    ApprovalStatus.EDITED_AND_APPROVED.value: "edited",
    ApprovalStatus.REJECTED.value: "rejected",
}


class AutonomyGateNotMetError(ConflictError):
    """Raising a policy above `always_ask` without a met gate (ADR 0210 §5.1). `details.code` is
    `autonomy_gate_not_met`, with the action, recipient class and what is missing."""

    def __init__(self, result: GateResult, action: ActionType, cls: RecipientClass) -> None:
        lines = missing(result)
        super().__init__(
            copy.AUTONOMY_GATE_ERRORS["not_met"].format(missing="; ".join(lines)),
            context={"action_type": action.value, "recipient_class": cls.value},
            details={
                "code": GATE_NOT_MET,
                "action_type": action.value,
                "recipient_class": cls.value,
                "missing": lines,
            },
        )


# ---------------------------------------------------------------- golden sets


class FileGolden:
    """pass^5 from the nightly results file. Anything short of a passed suite with the metric
    reads "not run", and a gate never passes on "not run"."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def result(self, automation: AutomationKey) -> GoldenResult:
        ref = GOLDEN.get(automation)
        if ref is None:
            return golden_not_run(None, "no_golden_set")
        try:
            results = _cached_results(self._path)
        except (OSError, ResultsFileError):
            return golden_not_run(ref, "unreadable")
        if results is None:
            return golden_not_run(ref, "no_results")
        suite = results.suite(ref.suite)
        if suite is None or suite.status is not SuiteStatus.PASSED:
            return golden_not_run(ref, "not_run" if suite is None else suite.status.value)
        value = suite.metrics.get(ref.metric)
        if value is None:
            return golden_not_run(ref, "no_metric")
        return GoldenResult(
            suite=ref.suite,
            metric=ref.metric,
            value=Decimal(str(value)),
            measured_at=suite.finished_at,
        )


# The parsed results file, re-read only when it changes (the nightly rewrites it once a day).
_RESULTS_CACHE: dict[Path, tuple[tuple[int, int], EvalResults | None]] = {}


def _cached_results(path: Path) -> EvalResults | None:
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    key = (stat.st_mtime_ns, stat.st_size)
    cached = _RESULTS_CACHE.get(path)
    if cached is not None and cached[0] == key:
        return cached[1]
    results = load_results(path)
    _RESULTS_CACHE[path] = (key, results)
    return results


def default_golden() -> GoldenReader:
    return FileGolden(RESULTS_PATH)


# ---------------------------------------------------------------- evidence


@dataclass(frozen=True)
class PairEvidence:
    """Everything the readiness screen shows for one pair; `gate` is what `evaluate_gate` reads."""

    gate: GateEvidence
    counts: ApprovalKeyCounts
    rejects_by_reason: Mapping[str, int]
    examples: Sequence[DecisionExample]


class GateEvidenceSource(Protocol):
    async def evidence(
        self, automation: AutomationKey, action: ActionType, cls: RecipientClass
    ) -> GateEvidence: ...


class DbGateEvidence:
    """Gate evidence from this tenant's approvals, shadow matches and daily metrics."""

    def __init__(
        self,
        evidence: AutonomyEvidenceRepository,
        metrics: AIJobMetricRepository,
        golden: GoldenReader,
    ) -> None:
        self._e = evidence
        self._m = metrics
        self._golden = golden

    @classmethod
    def on(cls, repos: ApprovalRepositories, golden: GoldenReader | None = None) -> DbGateEvidence:
        return cls(
            AutonomyEvidenceRepository(repos.session),
            AIJobMetricRepository(repos.session),
            golden or default_golden(),
        )

    async def evidence(
        self, automation: AutomationKey, action: ActionType, cls: RecipientClass
    ) -> GateEvidence:
        pairs = await self.for_automation(automation, action=action, cls=cls, examples=False)
        return pairs[(action.value, cls.value)].gate

    async def for_automation(
        self,
        automation: AutomationKey,
        *,
        action: ActionType | None = None,
        cls: RecipientClass | None = None,
        examples: bool = True,
    ) -> dict[PairKey, PairEvidence]:
        """Evidence for every (action, class) of the automation, or the one given."""
        now = clock.now()
        since = now - timedelta(days=EVIDENCE_WINDOW_DAYS)
        actions = [action] if action else sorted(AUTOMATION_ACTIONS[automation])
        classes = [cls] if cls else list(RecipientClass)
        a = action.value if action else None
        c = cls.value if cls else None
        counts = await self._e.counts(
            automation.value,
            decided_from=since,
            volume_from=now - VOLUME_WINDOW,
            action_type=a,
            recipient_class=c,
        )
        reasons = await self._e.rejects_by_reason(
            automation.value, decided_from=since, action_type=a, recipient_class=c
        )
        critical = await self._e.recent_critical(
            automation.value, recent=CRITICAL_WINDOW, action_type=a, recipient_class=c
        )
        # Only this automation's own shadow jobs count (an automation never borrows another's).
        jobs = sorted(shadow_jobs(automation))
        shadow_critical = await self._e.shadow_recent_critical(
            [x.value for x in actions],
            jobs=[j.value for j in jobs],
            recent=CRITICAL_WINDOW,
            verdicts=[v.value for v in GRADED_VERDICTS],
            recipient_class=c,
        )
        metrics = (
            await self._m.between(day_from=since.date(), day_to=now.date(), jobs=jobs)
            if jobs
            else []
        )
        shown = (
            await self._e.examples(automation.value, per_pair=MAX_EXAMPLES, decided_from=since)
            if examples
            else {}
        )
        golden = self._golden.result(automation)
        out: dict[PairKey, PairEvidence] = {}
        for act in actions:
            for rc in classes:
                key = (act.value, rc.value)
                real = counts.get(key, ApprovalKeyCounts())
                recent = critical.get(key, RecentCritical())
                tally = ApprovalTally(
                    decided=real.decided,
                    approved_as_is=real.approved_as_is,
                    edited=real.edited,
                    rejected=real.rejected,
                    recent=recent.recent,
                    critical_recent=recent.critical,
                    last_critical_at=recent.last_critical_at,
                )
                shadow = _agreement(key, metrics, shadow_critical.get(key, RecentCritical()))
                out[key] = PairEvidence(
                    gate=GateEvidence(shadow=shadow, approvals=tally, golden=golden),
                    counts=real,
                    rejects_by_reason=reasons.get(key, {}),
                    examples=shown.get(key, []),
                )
        return out


def _agreement(
    key: PairKey, metrics: Sequence[MetricRow], critical: RecentCritical
) -> ShadowAgreement:
    """Sum the window's daily match-rate rows of one pair (the automation's own jobs only)."""
    samples = matches = silent = 0
    for row in metrics:
        if (row.action_type, row.recipient_class) != key:
            continue
        if row.metric == MetricKey.MATCH_RATE.value:
            samples += row.n
            matches += row.successes
        elif row.metric == MetricKey.NO_HUMAN_ACTION.value:
            silent += row.n
    return ShadowAgreement(
        action_type=key[0],
        recipient_class=key[1],
        window_days=EVIDENCE_WINDOW_DAYS,
        samples=samples,
        matches=matches,
        rate=rate(matches, samples),
        no_human_action=silent,
        recent=critical.recent,
        critical_errors_recent=critical.critical,
        last_critical_at=critical.last_critical_at,
    )


async def require_gate(
    source: GateEvidenceSource,
    automation: AutomationKey,
    action: ActionType,
    cls: RecipientClass,
    level: AutonomyLevel,
    *,
    current_level: AutonomyLevel,
    max_auto_per_day: int | None,
) -> GateResult:
    """The gate result for raising this exact policy to `level`; 409 when it isn't met."""
    result = evaluate_gate(
        action,
        cls,
        level,
        await source.evidence(automation, action, cls),
        current_level=current_level,
        max_auto_per_day=max_auto_per_day,
    )
    if not result.met:
        raise AutonomyGateNotMetError(result, action, cls)
    return result


# ---------------------------------------------------------------- readiness


def _d4(value: float | Decimal) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.0001"))


def measured(r: Rate) -> MeasuredRate:
    if r.n == 0 or r.value is None:
        return MeasuredRate(value=None, n=0, lower=None, upper=None)
    return MeasuredRate(value=_d4(r.value), n=r.n, lower=_d4(r.lower), upper=_d4(r.upper))


def gate_read(gate: Gate) -> GateRead:
    return GateRead(
        order=gate.order,
        max_level=gate.max_level,
        min_samples=gate.min_samples,
        min_lower_bound=gate.lower_bound,
        min_golden=gate.golden_pass5,
        cap_per_day=gate.cap_per_day,
    )


def _later(a: datetime | None, b: datetime | None) -> datetime | None:
    if a is None or b is None:
        return a or b
    return max(a, b)


def _row(
    action: ActionType, cls: RecipientClass, level: AutonomyLevel, ev: PairEvidence
) -> ReadinessRowRead:
    shadow, real = ev.gate.shadow, ev.gate.approvals
    samples = shadow.samples + real.decided
    combined = rate(shadow.matches + real.approved_as_is, samples)
    gate = gate_for(action, cls)
    golden = ev.gate.golden.value
    return ReadinessRowRead(
        action_type=action,
        recipient_class=cls,
        level=level,
        gate=gate_read(gate) if gate else None,
        evidence=GateEvidenceRead(
            samples=samples,
            lower_bound=_d4(combined.lower) if samples else None,
            critical_errors=shadow.critical_errors_recent + real.critical_recent,
            last_critical_at=_later(shadow.last_critical_at, real.last_critical_at),
            golden_pass5=_d4(golden) if golden is not None else None,
        ),
        volume_30d=ev.counts.volume,
        approve_as_is=measured(rate(real.approved_as_is, real.decided)),
        edit_rate=measured(rate(real.edited, real.decided)),
        reject_rate=measured(rate(real.rejected, real.decided)),
        rejects_by_reason={RejectReasonCode(k): v for k, v in ev.rejects_by_reason.items()},
        undo_count=ev.counts.undone,
        shadow_agreement=measured(shadow.rate),
        examples=[
            ReadinessExampleRead(
                id=e.approval_id,
                at=e.at,
                summary=e.summary,
                outcome=_OUTCOMES[e.status],
                approval_id=e.approval_id,
            )
            for e in ev.examples[:MAX_EXAMPLES]
        ],
    )


class AutomationReadinessService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: ApprovalRepositories,
        *,
        evidence: DbGateEvidence | None = None,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._evidence = evidence or DbGateEvidence.on(repos)

    async def readiness(self, key: str) -> AutomationReadinessRead:
        try:
            automation = AutomationKey(key)
        except ValueError:
            raise NotFoundError(copy.APPROVAL_ERRORS["automation_unknown"]) from None
        levels = {
            (p.action_type, p.recipient_class): AutonomyLevel(p.level)
            for p in await self._r.policies.all()
            if p.automation == automation.value
        }
        pairs = await self._evidence.for_automation(automation)
        rows: builtins.list[ReadinessRowRead] = []
        for action in sorted(AUTOMATION_ACTIONS[automation]):
            for cls in RecipientClass:
                level = levels.get((action.value, cls.value), AutonomyLevel.ALWAYS_ASK)
                rows.append(_row(action, cls, level, pairs[(action.value, cls.value)]))
        return AutomationReadinessRead(automation=automation, as_of=clock.now(), rows=rows)
