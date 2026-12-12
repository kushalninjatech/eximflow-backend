"""Autonomy gates: what an automation must have shown before it may act on its own (ADR 0213,
ADR 0210 §5.1). Pure: code, changed by review like code.

`GATES` maps an exact (action type, recipient class) to its `Gate`. **A pair with no gate can
never be raised above `always_ask`**, and `decide_route` never runs it automatically, whatever a
stored policy says. No gate exists for `apply_record_change` either: it is applied as the
approving person (ADR 0211), and `PERSON_ONLY` stays its own guard.

A gate is checked, for one workspace, against:

- the sample count over shadow comparisons (ADR 0212) and real human decisions;
- the Wilson 95% lower bound of the approve-as-is (or shadow-match) rate over those samples;
- zero critical errors in the last 200 items (shadow and real);
- pass^5 on the job's golden set (all five trials right), from the nightly eval results;
- a daily cap per policy (`max_auto_per_day`) no higher than the gate's.

`PUT /automations/{key}/policy` and "allow similar" refuse to raise a level above `always_ask`
with 409 `autonomy_gate_not_met` unless `evaluate_gate(...)` is met; `missing(...)` names what is
missing. Lowering is always allowed. (Demotion on a critical error is part 2 of ADR 0213.)
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Final, Protocol

from app.core.approval_constants import (
    LEVEL_LADDER,
    NEVER_AUTOMATIC,
    SENSITIVE_RECIPIENT_CLASSES,
    ActionType,
    AutomationKey,
    AutonomyLevel,
    RecipientClass,
)
from app.core.shadow import JOB_FEATURE, ShadowJob
from app.core.shadow_metrics import DEFAULT_RECENT, ShadowAgreement
from app.core.stats import Rate, rate

# Evidence windows: real decisions and shadow comparisons of the last 90 days; critical errors
# among the last 200 items.
EVIDENCE_WINDOW_DAYS: Final = 90
CRITICAL_WINDOW: Final = DEFAULT_RECENT

# Workspace-wide limits on automatic outward actions (ADR 0210 §5.2): the defaults and bounds of
# `ai_workspace_settings.daily_auto_cap`. Enforced by part 2 of ADR 0213.
DEFAULT_WORKSPACE_DAILY_CAP: Final = 100
MIN_WORKSPACE_DAILY_CAP: Final = 1
MAX_WORKSPACE_DAILY_CAP: Final = 1000


@dataclass(frozen=True)
class Gate:
    """One row of ADR 0210 §5.1."""

    order: int
    action_type: ActionType
    recipient_class: RecipientClass
    # The most permissive level this pair can earn.
    max_level: AutonomyLevel
    min_samples: int
    # Wilson 95% lower bound of the approve-as-is / shadow-match rate.
    lower_bound: Decimal
    # pass^5 on the job's golden set.
    golden_pass5: Decimal
    # The largest `max_auto_per_day` a policy on this pair may have (and its default).
    cap_per_day: int
    # `act_then_tell` only from `ask_if_unsure` (row 4: buyer updates are earned in two steps).
    stepwise: bool = False

    @property
    def key(self) -> tuple[ActionType, RecipientClass]:
        return (self.action_type, self.recipient_class)

    def allows(self, level: AutonomyLevel) -> bool:
        return LEVEL_LADDER.index(level) <= LEVEL_LADDER.index(self.max_level)


def _gate(
    order: int,
    action: ActionType,
    cls: RecipientClass,
    level: AutonomyLevel,
    samples: int,
    bound: str,
    golden: str,
    cap: int,
    *,
    stepwise: bool = False,
) -> Gate:
    return Gate(
        order=order,
        action_type=action,
        recipient_class=cls,
        max_level=level,
        min_samples=samples,
        lower_bound=Decimal(bound),
        golden_pass5=Decimal(golden),
        cap_per_day=cap,
        stepwise=stepwise,
    )


_A, _C = AutonomyLevel.ASK_IF_UNSURE, AutonomyLevel.ACT_THEN_TELL
_ROWS: Final = (
    # SI, VGM, docs cut-off and BL draft chasers to regular forwarders.
    _gate(
        1, ActionType.SEND_REMINDER, RecipientClass.REGULAR_FORWARDER, _C, 30, "0.95", "0.99", 20
    ),
    # Certificates, cargo-ready dates and documents from suppliers.
    _gate(2, ActionType.SEND_REMINDER, RecipientClass.SUPPLIER, _C, 50, "0.95", "0.99", 20),
    # Brokers, lines and truckers, including overdue promises.
    _gate(3, ActionType.SEND_REMINDER, RecipientClass.OTHER, _C, 50, "0.95", "0.99", 20),
    # Departed, arrived, ETA slip: facts only.
    _gate(
        4,
        ActionType.SEND_BUYER_UPDATE,
        RecipientClass.CUSTOMER,
        _C,
        100,
        "0.98",
        "0.995",
        10,
        stepwise=True,
    ),
    # Rungs 1-2, no open complaint or dispute.
    _gate(
        5, ActionType.SEND_PAYMENT_REMINDER, RecipientClass.CUSTOMER, _A, 100, "0.98", "0.995", 10
    ),
    # Generated SI, check passed.
    _gate(
        6,
        ActionType.SUBMIT_SHIPPING_INSTRUCTIONS,
        RecipientClass.REGULAR_FORWARDER,
        _A,
        100,
        "0.98",
        "0.995",
        10,
    ),
    # --- #332 drives: copies of final documents to the workspace's own drive (ADR 0418). No model
    # writes anything, so no golden set applies (`0`: any nightly result passes); the evidence is
    # people approving the saves as proposed.
    _gate(7, ActionType.SAVE_TO_DRIVE, RecipientClass.OWN_STORAGE, _C, 50, "0.92", "0", 50),
)

GATES: Final[dict[tuple[ActionType, RecipientClass], Gate]] = {g.key: g for g in _ROWS}
GATED_ACTIONS: Final = frozenset(g.action_type for g in _ROWS)
# Actions with no gate for any recipient class: never automatic in v1 (quotations and PIs sent as
# documents, anything to a bank, government or new recipient, every decision, record changes).
UNGATED_ACTIONS: Final = frozenset(ActionType) - GATED_ACTIONS


def shadow_jobs(automation: AutomationKey) -> frozenset[ShadowJob]:
    """The shadow jobs whose comparisons count as this automation's evidence: those of its own
    AI feature (feature keys match automation keys). One automation never borrows another's
    evidence for the same action and recipient class."""
    return frozenset(job for job, feature in JOB_FEATURE.items() if feature.value == automation)


def gate_for(action: ActionType, recipient_class: RecipientClass) -> Gate | None:
    return GATES.get((action, recipient_class))


def gate_allows(action: ActionType, recipient_class: RecipientClass, level: AutonomyLevel) -> bool:
    """Whether any policy may sit at `level` for this pair (`always_ask` always may)."""
    if level is AutonomyLevel.ALWAYS_ASK:
        return True
    gate = gate_for(action, recipient_class)
    return gate is not None and gate.allows(level)


# ---------------------------------------------------------------- golden sets


@dataclass(frozen=True)
class GoldenRef:
    """Where the nightly eval results keep a job's pass^5 on its golden set."""

    suite: str
    metric: str


# The golden set each automation's gated actions are measured on (evals/results/latest.json).
# A suite the nightly has not written yet reads "not run", and a gate never passes on it.
GOLDEN: Final[dict[AutomationKey, GoldenRef]] = {
    AutomationKey.FOLLOW_UPS: GoldenRef("follow_ups", "gate_row_actions.pass^5"),
    AutomationKey.LIVE_TRACKING: GoldenRef("buyer_updates", "gate_row_actions.pass^5"),
    AutomationKey.COLLECTIONS: GoldenRef("payment_reminders", "gate_row_actions.pass^5"),
    AutomationKey.DOCUMENT_DRAFTING: GoldenRef("shipping_instructions", "gate_row_actions.pass^5"),
}


@dataclass(frozen=True)
class GoldenResult:
    suite: str | None
    metric: str | None
    # None: not run (no result file, the suite not run or not passed, or no such metric).
    value: Decimal | None
    reason: str | None = None
    measured_at: datetime | None = None


def golden_not_run(ref: GoldenRef | None, reason: str) -> GoldenResult:
    return GoldenResult(
        suite=ref.suite if ref else None,
        metric=ref.metric if ref else None,
        value=None,
        reason=reason,
    )


class GoldenReader(Protocol):
    """The latest golden-set result of an automation's job (deployment-wide, not per tenant)."""

    def result(self, automation: AutomationKey) -> GoldenResult: ...


class StaticGolden:
    """A fixed pass^5 per automation, for tests and for gates built before evals exist."""

    def __init__(self, values: Mapping[AutomationKey, Decimal] | None = None) -> None:
        self._values = dict(values or {})

    def result(self, automation: AutomationKey) -> GoldenResult:
        ref = GOLDEN.get(automation)
        value = self._values.get(automation)
        if value is None:
            return golden_not_run(ref, "not_run")
        return GoldenResult(
            suite=ref.suite if ref else None, metric=ref.metric if ref else None, value=value
        )


# ---------------------------------------------------------------- evidence


@dataclass(frozen=True)
class ApprovalTally:
    """Real approvals of one exact policy key (automation, action type, recipient class)."""

    # Human decisions in the evidence window and how they went.
    decided: int = 0
    approved_as_is: int = 0
    edited: int = 0
    rejected: int = 0
    # The last `CRITICAL_WINDOW` decided items (human or automatic) and the critical errors among
    # them: rejections, undos and "this was wrong" reports with a critical reason code.
    recent: int = 0
    critical_recent: int = 0
    last_critical_at: datetime | None = None


@dataclass(frozen=True)
class GateEvidence:
    shadow: ShadowAgreement
    approvals: ApprovalTally
    golden: GoldenResult


class GateCheckKey(StrEnum):
    GATE = "gate"
    LEVEL = "level"
    SAMPLES = "samples"
    LOWER_BOUND = "lower_bound"
    CRITICAL_ERRORS = "critical_errors"
    GOLDEN = "golden"
    DAILY_CAP = "daily_cap"


@dataclass(frozen=True)
class GateCheck:
    key: GateCheckKey
    met: bool
    actual: str | None = None
    required: str | None = None


@dataclass(frozen=True)
class GateResult:
    gate: Gate | None
    level: AutonomyLevel
    checks: tuple[GateCheck, ...]
    samples: int
    successes: int
    rate: Rate
    critical_errors: int
    golden: GoldenResult | None = None
    unmet: tuple[GateCheckKey, ...] = field(default=())

    @property
    def met(self) -> bool:
        return bool(self.checks) and all(c.met for c in self.checks)


# Checks about the policy itself rather than the evidence: they hold for any level kept above
# `always_ask`, raised or not.
STRUCTURAL_CHECKS: Final = frozenset(
    {GateCheckKey.GATE, GateCheckKey.LEVEL, GateCheckKey.DAILY_CAP}
)


def fmt4(value: Decimal | float) -> str:
    """A rate as the decimal string the API shows (four places)."""
    return f"{Decimal(str(value)).quantize(Decimal('0.0001'))}"


def evaluate_gate(
    action: ActionType,
    recipient_class: RecipientClass,
    level: AutonomyLevel,
    evidence: GateEvidence,
    *,
    current_level: AutonomyLevel = AutonomyLevel.ALWAYS_ASK,
    max_auto_per_day: int | None = None,
) -> GateResult:
    """Whether a policy on this pair may be set to `level` now. `always_ask` always may.

    Samples and successes add the shadow comparisons to the real human decisions of the window;
    critical errors add both sides' recent ones. `max_auto_per_day` None means the gate's cap."""
    shadow, real = evidence.shadow, evidence.approvals
    n = shadow.samples + real.decided
    successes = shadow.matches + real.approved_as_is
    combined = rate(successes, n)
    critical = shadow.critical_errors_recent + real.critical_recent
    gate = gate_for(action, recipient_class)
    if level is AutonomyLevel.ALWAYS_ASK:
        return GateResult(
            gate,
            level,
            (GateCheck(GateCheckKey.LEVEL, True),),
            n,
            successes,
            combined,
            critical,
            evidence.golden,
        )
    if gate is None or action in NEVER_AUTOMATIC or recipient_class in SENSITIVE_RECIPIENT_CLASSES:
        return GateResult(
            None,
            level,
            (GateCheck(GateCheckKey.GATE, False),),
            n,
            successes,
            combined,
            critical,
            evidence.golden,
            unmet=(GateCheckKey.GATE,),
        )
    # Row 4 is earned in two steps: `act_then_tell` only from `ask_if_unsure`.
    stepped = (
        not gate.stepwise
        or level is not AutonomyLevel.ACT_THEN_TELL
        or current_level in (AutonomyLevel.ASK_IF_UNSURE, AutonomyLevel.ACT_THEN_TELL)
    )
    golden = evidence.golden
    cap = gate.cap_per_day if max_auto_per_day is None else max_auto_per_day
    checks = (
        GateCheck(
            GateCheckKey.LEVEL,
            gate.allows(level) and stepped,
            actual=level.value,
            required=gate.max_level.value,
        ),
        GateCheck(GateCheckKey.SAMPLES, n >= gate.min_samples, str(n), str(gate.min_samples)),
        GateCheck(
            GateCheckKey.LOWER_BOUND,
            n > 0 and Decimal(str(combined.lower)) >= gate.lower_bound,
            fmt4(combined.lower),
            str(gate.lower_bound),
        ),
        GateCheck(GateCheckKey.CRITICAL_ERRORS, critical == 0, str(critical), "0"),
        GateCheck(
            GateCheckKey.GOLDEN,
            golden.value is not None and golden.value >= gate.golden_pass5,
            fmt4(golden.value) if golden.value is not None else None,
            str(gate.golden_pass5),
        ),
        GateCheck(
            GateCheckKey.DAILY_CAP, 1 <= cap <= gate.cap_per_day, str(cap), str(gate.cap_per_day)
        ),
    )
    unmet = tuple(c.key for c in checks if not c.met)
    return GateResult(gate, level, checks, n, successes, combined, critical, golden, unmet)


def cap_check(
    action: ActionType, recipient_class: RecipientClass, level: AutonomyLevel, cap: int
) -> GateResult:
    """Only the daily-cap rule: a policy's `max_auto_per_day` is between 1 and its gate's cap
    (a pair with no gate allows none). Checked on every write that sets a cap, lowering too."""
    gate = gate_for(action, recipient_class)
    limit = gate.cap_per_day if gate is not None else 0
    check = GateCheck(GateCheckKey.DAILY_CAP, 1 <= cap <= limit, str(cap), str(limit))
    return GateResult(
        gate,
        level,
        (check,),
        0,
        0,
        rate(0, 0),
        0,
        unmet=() if check.met else (GateCheckKey.DAILY_CAP,),
    )


def missing(result: GateResult) -> list[str]:
    """What a gate still needs, one short line per unmet check (the 409's `missing`), e.g.
    `samples: 12 of 50` or `lower_bound: 0.8100 < 0.95`."""
    out: list[str] = []
    for check in result.checks:
        if check.met:
            continue
        match check.key:
            case GateCheckKey.GATE:
                out.append("gate: none for this action and recipient class")
            case GateCheckKey.LEVEL:
                gate = result.gate
                if gate is not None and gate.allows(result.level):
                    out.append(f"level: {check.actual} only after {AutonomyLevel.ASK_IF_UNSURE}")
                else:
                    out.append(f"level: {check.actual} above {check.required}")
            case GateCheckKey.SAMPLES:
                out.append(f"samples: {check.actual} of {check.required}")
            case GateCheckKey.LOWER_BOUND:
                out.append(f"lower_bound: {check.actual} < {check.required}")
            case GateCheckKey.CRITICAL_ERRORS:
                out.append(f"critical_errors: {check.actual} in the last {CRITICAL_WINDOW}")
            case GateCheckKey.GOLDEN:
                if check.actual is None:
                    out.append(f"golden_pass5: not run (needs {check.required})")
                else:
                    out.append(f"golden_pass5: {check.actual} < {check.required}")
            case GateCheckKey.DAILY_CAP:
                out.append(f"max_auto_per_day: {check.actual} above {check.required}")
    return out


def _check_rows() -> None:
    for gate in _ROWS:
        # The never list and sensitive classes can't have a gate (ADR 0210 §11).
        assert gate.action_type not in NEVER_AUTOMATIC, gate
        assert gate.recipient_class not in SENSITIVE_RECIPIENT_CLASSES, gate
        assert gate.max_level is not AutonomyLevel.ALWAYS_ASK, gate
        assert gate.cap_per_day > 0, gate
    assert len(GATES) == len(_ROWS), "one gate per action and recipient class"


_check_rows()
