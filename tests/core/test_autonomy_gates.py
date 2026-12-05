"""Autonomy gates (ADR 0210 §5.1, ADR 0213): the table, the gate math, golden-set results, and the
two safety properties of `decide_route` (AC1, AC2). Pure, no database."""

from __future__ import annotations

import json
import uuid
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.core.approval_constants import (
    ACTIONS,
    NEVER_AUTOMATIC,
    SENSITIVE_RECIPIENT_CLASSES,
    TAINTED_TRIGGER_ALLOWED,
    ActionType,
    AutomationKey,
    AutonomyLevel,
    RecipientClass,
)
from app.core.autonomy import ActionView, PolicyView, RecipientView, decide_route
from app.core.autonomy_gates import (
    GATES,
    GOLDEN,
    ApprovalTally,
    GateCheckKey,
    GateEvidence,
    GoldenResult,
    StaticGolden,
    evaluate_gate,
    gate_allows,
    gate_for,
    missing,
)
from app.core.provenance import ContentProvenance, Provenance
from app.core.shadow_metrics import ShadowAgreement, empty_agreement
from app.core.stats import rate
from app.services.automation_readiness_service import FileGolden

PARTY = uuid.UUID("01890000-0000-7000-8000-000000000001")
R, A = ActionType.SEND_REMINDER, ActionType
FWD, SUP, CUS, OTH = (
    RecipientClass.REGULAR_FORWARDER,
    RecipientClass.SUPPLIER,
    RecipientClass.CUSTOMER,
    RecipientClass.OTHER,
)
ASK, UNSURE, TELL = (
    AutonomyLevel.ALWAYS_ASK,
    AutonomyLevel.ASK_IF_UNSURE,
    AutonomyLevel.ACT_THEN_TELL,
)


def shadow(
    action: ActionType, cls: RecipientClass, n: int, ok: int, critical: int = 0
) -> ShadowAgreement:
    return replace(
        empty_agreement(action.value, cls.value),
        samples=n,
        matches=ok,
        rate=rate(ok, n),
        recent=min(n, 200),
        critical_errors_recent=critical,
    )


def evidence(
    action: ActionType = R,
    cls: RecipientClass = FWD,
    *,
    shadow_n: int = 0,
    shadow_ok: int = 0,
    decided: int = 0,
    as_is: int = 0,
    critical: int = 0,
    shadow_critical: int = 0,
    golden: str | None = "1",
) -> GateEvidence:
    return GateEvidence(
        shadow=shadow(action, cls, shadow_n, shadow_ok, shadow_critical),
        approvals=ApprovalTally(
            decided=decided, approved_as_is=as_is, recent=decided, critical_recent=critical
        ),
        golden=GoldenResult("s", "m", Decimal(golden) if golden is not None else None),
    )


# ---------------------------------------------------------------- the table (ADR 0210 §5.1)


def test_gates_are_exactly_the_adr_table() -> None:
    table = {
        key: (
            g.order,
            g.max_level,
            g.min_samples,
            str(g.lower_bound),
            str(g.golden_pass5),
            g.cap_per_day,
            g.stepwise,
        )
        for key, g in GATES.items()
    }
    assert table == {
        (R, FWD): (1, TELL, 30, "0.95", "0.99", 20, False),
        (R, SUP): (2, TELL, 50, "0.95", "0.99", 20, False),
        (R, OTH): (3, TELL, 50, "0.95", "0.99", 20, False),
        (A.SEND_BUYER_UPDATE, CUS): (4, TELL, 100, "0.98", "0.995", 10, True),
        (A.SEND_PAYMENT_REMINDER, CUS): (5, UNSURE, 100, "0.98", "0.995", 10, False),
        (A.SUBMIT_SHIPPING_INSTRUCTIONS, FWD): (6, UNSURE, 100, "0.98", "0.995", 10, False),
        # --- #332 drives: saves to the workspace's own drive (ADR 0418).
        (A.SAVE_TO_DRIVE, RecipientClass.OWN_STORAGE): (7, TELL, 50, "0.92", "0", 50, False),
    }


def test_no_gate_for_never_automatic_sensitive_documents_banks_or_record_changes() -> None:
    for action, cls in GATES:
        assert action not in NEVER_AUTOMATIC
        assert cls not in SENSITIVE_RECIPIENT_CLASSES
    for cls in RecipientClass:
        assert gate_for(A.SEND_DOCUMENT, cls) is None
        assert gate_for(A.APPLY_RECORD_CHANGE, cls) is None
        assert gate_for(A.SEND_MESSAGE, cls) is None
    assert all(cls is not RecipientClass.BANK for _, cls in GATES)


def test_only_template_reminders_allow_an_untrusted_trigger() -> None:
    assert frozenset({R}) == TAINTED_TRIGGER_ALLOWED
    assert [t for t, s in ACTIONS.items() if s.tainted_trigger_allowed] == [R]


def test_gate_allows_levels() -> None:
    assert gate_allows(R, FWD, TELL)
    assert gate_allows(A.SEND_PAYMENT_REMINDER, CUS, UNSURE)
    assert not gate_allows(A.SEND_PAYMENT_REMINDER, CUS, TELL)
    assert not gate_allows(A.SEND_MESSAGE, CUS, UNSURE)
    # always_ask is allowed for every pair, gated or not.
    assert all(gate_allows(t, c, ASK) for t in ActionType for c in RecipientClass)


def test_every_golden_ref_names_an_automation_with_gated_actions() -> None:
    from app.core.approval_constants import AUTOMATION_ACTIONS

    for automation in GOLDEN:
        assert any((a, c) in GATES for a in AUTOMATION_ACTIONS[automation] for c in RecipientClass)


# ---------------------------------------------------------------- gate math


def test_met_with_enough_clean_evidence() -> None:
    result = evaluate_gate(R, FWD, TELL, evidence(shadow_n=80, shadow_ok=80))
    assert result.met
    assert result.unmet == ()
    assert missing(result) == []


def test_always_ask_is_always_met_even_without_a_gate() -> None:
    for t in (R, A.SEND_MESSAGE, A.MOVE_MONEY):
        assert evaluate_gate(t, CUS, ASK, evidence(golden=None)).met


@pytest.mark.parametrize(("n", "met"), [(72, False), (73, True)])
def test_wilson_lower_bound_threshold(n: int, met: bool) -> None:
    # All n approved as is: the Wilson 95% lower bound crosses 0.95 between 72 and 73.
    result = evaluate_gate(R, FWD, TELL, evidence(decided=n, as_is=n))
    assert result.met is met
    assert (GateCheckKey.LOWER_BOUND in result.unmet) is not met


def test_shadow_and_real_samples_add_up() -> None:
    result = evaluate_gate(R, FWD, TELL, evidence(shadow_n=40, shadow_ok=40, decided=40, as_is=40))
    assert result.samples == 80
    assert result.successes == 80
    assert result.met


def test_edits_and_rejections_lower_the_bound() -> None:
    result = evaluate_gate(R, FWD, TELL, evidence(decided=100, as_is=90))
    assert GateCheckKey.LOWER_BOUND in result.unmet


def test_too_few_samples_names_the_count() -> None:
    result = evaluate_gate(R, SUP, TELL, evidence(R, SUP, decided=12, as_is=12))
    assert GateCheckKey.SAMPLES in result.unmet
    assert "samples: 12 of 50" in missing(result)
    lower = next(line for line in missing(result) if line.startswith("lower_bound"))
    assert (
        lower
        == f"lower_bound: {Decimal(str(rate(12, 12).lower)).quantize(Decimal('0.0001'))} < 0.95"
    )


def test_no_evidence_at_all_is_not_met() -> None:
    result = evaluate_gate(R, FWD, TELL, evidence(golden=None))
    assert set(result.unmet) == {
        GateCheckKey.SAMPLES,
        GateCheckKey.LOWER_BOUND,
        GateCheckKey.GOLDEN,
    }
    assert "golden_pass5: not run (needs 0.99)" in missing(result)


@pytest.mark.parametrize("where", ["real", "shadow"])
def test_one_critical_error_in_the_last_200_blocks(where: str) -> None:
    ev = (
        evidence(decided=150, as_is=149, critical=1, shadow_n=100, shadow_ok=100)
        if where == "real"
        else evidence(shadow_n=150, shadow_ok=150, shadow_critical=1)
    )
    result = evaluate_gate(R, FWD, TELL, ev)
    assert result.unmet == (GateCheckKey.CRITICAL_ERRORS,)
    assert "critical_errors: 1 in the last 200" in missing(result)


def test_golden_pass5_below_the_bar_blocks() -> None:
    result = evaluate_gate(R, FWD, TELL, evidence(shadow_n=80, shadow_ok=80, golden="0.98"))
    assert result.unmet == (GateCheckKey.GOLDEN,)
    assert "golden_pass5: 0.9800 < 0.99" in missing(result)


def test_daily_cap_above_the_gate_blocks() -> None:
    ev = evidence(shadow_n=80, shadow_ok=80)
    assert evaluate_gate(R, FWD, TELL, ev, max_auto_per_day=20).met
    result = evaluate_gate(R, FWD, TELL, ev, max_auto_per_day=21)
    assert result.unmet == (GateCheckKey.DAILY_CAP,)
    assert "max_auto_per_day: 21 above 20" in missing(result)


def test_level_above_the_gate_blocks() -> None:
    ev = evidence(A.SEND_PAYMENT_REMINDER, CUS, shadow_n=300, shadow_ok=300)
    assert evaluate_gate(A.SEND_PAYMENT_REMINDER, CUS, UNSURE, ev).met
    result = evaluate_gate(A.SEND_PAYMENT_REMINDER, CUS, TELL, ev)
    assert result.unmet == (GateCheckKey.LEVEL,)
    assert "level: act_then_tell above ask_if_unsure" in missing(result)


def test_buyer_updates_reach_act_then_tell_only_from_ask_if_unsure() -> None:
    ev = evidence(A.SEND_BUYER_UPDATE, CUS, shadow_n=300, shadow_ok=300)
    first = evaluate_gate(A.SEND_BUYER_UPDATE, CUS, TELL, ev, current_level=ASK)
    assert first.unmet == (GateCheckKey.LEVEL,)
    assert "level: act_then_tell only after ask_if_unsure" in missing(first)
    assert evaluate_gate(A.SEND_BUYER_UPDATE, CUS, UNSURE, ev).met
    assert evaluate_gate(A.SEND_BUYER_UPDATE, CUS, TELL, ev, current_level=UNSURE).met


@pytest.mark.parametrize(
    ("action", "cls"),
    [(A.SEND_MESSAGE, CUS), (A.MOVE_MONEY, RecipientClass.BANK), (R, RecipientClass.GOVERNMENT)],
)
def test_ungated_pairs_are_never_met(action: ActionType, cls: RecipientClass) -> None:
    result = evaluate_gate(action, cls, UNSURE, evidence(action, cls, shadow_n=999, shadow_ok=999))
    assert not result.met
    assert result.gate is None
    assert result.unmet == (GateCheckKey.GATE,)
    assert missing(result) == ["gate: none for this action and recipient class"]


# ---------------------------------------------------------------- golden sets


def _results(tmp_path: Path, suites: list[dict[str, Any]]) -> Path:
    path = tmp_path / "latest.json"
    path.write_text(
        json.dumps(
            {
                "format": "eximflow.eval_results.v1",
                "generated_at": "2026-12-02T02:00:00Z",
                "families": {"available": ["anthropic", "openai"], "real_models": True},
                "suites": suites,
            }
        )
    )
    return path


def _suite(name: str, status: str, metrics: dict[str, float]) -> dict[str, Any]:
    passed = status == "passed"
    return {
        "suite": name,
        "level": "L1",
        "jobs": [name],
        "real_models": True,
        "status": status,
        "reason": None if passed else "real-model evals need API keys",
        "started_at": "2026-12-02T02:00:00Z" if passed else None,
        "finished_at": "2026-12-02T02:10:00Z" if passed else None,
        "tests": {"passed": 5 if passed else 0, "failed": 0, "skipped": 0, "errors": 0},
        "metrics": metrics,
        "families": ["anthropic", "openai"] if passed else [],
        "trials": 5 if passed else None,
    }


def test_golden_pass5_read_from_a_passed_suite(tmp_path: Path) -> None:
    path = _results(
        tmp_path,
        [
            _suite("follow_ups", "passed", {"gate_row_actions.pass^5": 0.995}),
            _suite("buyer_updates", "not_run", {}),
        ],
    )
    golden = FileGolden(path)
    found = golden.result(AutomationKey.FOLLOW_UPS)
    assert found.value == Decimal("0.995")
    assert found.measured_at == datetime(2026, 12, 2, 2, 10, tzinfo=UTC)
    # "Not run" is never a pass.
    assert golden.result(AutomationKey.LIVE_TRACKING).value is None
    assert golden.result(AutomationKey.LIVE_TRACKING).reason == "not_run"
    # No suite at all, and an automation without a golden set.
    assert golden.result(AutomationKey.COLLECTIONS).value is None
    assert golden.result(AutomationKey.PURSER).value is None


def test_golden_missing_metric_or_file_reads_not_run(tmp_path: Path) -> None:
    path = _results(tmp_path, [_suite("follow_ups", "passed", {"other.pass^5": 1.0})])
    assert FileGolden(path).result(AutomationKey.FOLLOW_UPS).reason == "no_metric"
    assert FileGolden(tmp_path / "nope.json").result(AutomationKey.FOLLOW_UPS).value is None
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    assert FileGolden(bad).result(AutomationKey.FOLLOW_UPS).reason == "unreadable"


def test_the_committed_results_file_meets_no_gate_yet() -> None:
    from app.services.automation_readiness_service import default_golden

    golden = default_golden()
    for automation in GOLDEN:
        assert golden.result(automation).value is None


def test_static_golden() -> None:
    golden = StaticGolden({AutomationKey.FOLLOW_UPS: Decimal("1")})
    assert golden.result(AutomationKey.FOLLOW_UPS).value == Decimal("1")
    assert golden.result(AutomationKey.COLLECTIONS).value is None


# ---------------------------------------------------------------- AC1, AC2 (properties)


@st.composite
def stored_policy(
    draw: st.DrawFn, action: ActionType, cls: RecipientClass
) -> tuple[ActionView, PolicyView, RecipientView]:
    automation = draw(st.sampled_from(sorted(AutomationKey)))
    view = ActionView(
        automation,
        action,
        draw(st.sampled_from(["email", "whatsapp", None])),
        draw(st.sampled_from([PARTY, None])),
        trigger_provenance=draw(st.none() | st.sampled_from(sorted(Provenance))),
        content_provenance=draw(st.none() | st.sampled_from(sorted(ContentProvenance))),
    )
    # The most permissive policy that could be stored for exactly this action and class.
    policy = PolicyView(
        automation,
        action,
        cls,
        draw(st.sampled_from(sorted(AutonomyLevel))),
        draw(st.none() | st.decimals(min_value=0, max_value=1, places=4)),
        {},
    )
    return view, policy, RecipientView(cls)


@st.composite
def ungated(draw: st.DrawFn) -> tuple[ActionView, PolicyView, RecipientView]:
    if draw(st.booleans()):
        action = draw(st.sampled_from(sorted(NEVER_AUTOMATIC)))
        cls = draw(st.sampled_from(sorted(RecipientClass)))
    else:
        pairs = [(a, c) for a in ActionType for c in RecipientClass if (a, c) not in GATES]
        action, cls = draw(st.sampled_from(pairs))
    return draw(stored_policy(action, cls))


@given(ungated(), st.none() | st.decimals(min_value=0, max_value=1, places=4))
def test_ac1_ungated_never_automatic(
    inputs: tuple[ActionView, PolicyView, RecipientView], confidence: Decimal | None
) -> None:
    view, policy, recipient = inputs
    assert not decide_route(view, policy, confidence, [], recipient).automatic


@st.composite
def untrusted_or_ai_worded(draw: st.DrawFn) -> tuple[ActionView, PolicyView, RecipientView]:
    action, cls = draw(st.sampled_from(sorted(GATES)))
    view, policy, recipient = draw(stored_policy(action, cls))
    case = draw(st.sampled_from(["untrusted", "unstated", "wording"]))
    if case == "untrusted":
        view = replace(view, trigger_provenance=Provenance.AI_UNTRUSTED_INPUT)
    elif case == "unstated":
        view = replace(view, trigger_provenance=None)
    else:
        view = replace(
            view,
            content_provenance=draw(
                st.none()
                | st.sampled_from(
                    [c for c in ContentProvenance if c is not ContentProvenance.TEMPLATE]
                )
            ),
        )
    return view, replace(policy, automation=view.automation), recipient


@given(untrusted_or_ai_worded(), st.none() | st.decimals(min_value=0, max_value=1, places=4))
def test_ac2_untrusted_and_ai_text_never_automatic(
    inputs: tuple[ActionView, PolicyView, RecipientView], confidence: Decimal | None
) -> None:
    view, policy, recipient = inputs
    decision = decide_route(view, policy, confidence, [], recipient)
    if view.trigger_provenance is None:
        assert not decision.automatic  # an unstated trigger always fails closed
    if decision.automatic:
        # Only template wording, a stated trigger, and an outside trigger only where allowed.
        assert view.content_provenance is ContentProvenance.TEMPLATE
        assert view.trigger_provenance is not None
        assert (
            view.trigger_provenance is not Provenance.AI_UNTRUSTED_INPUT
            or view.action_type in TAINTED_TRIGGER_ALLOWED
        )


def test_ac2_a_template_reminder_after_an_outside_trigger_may_run() -> None:
    view = ActionView(
        AutomationKey.FOLLOW_UPS,
        R,
        "email",
        PARTY,
        trigger_provenance=Provenance.AI_UNTRUSTED_INPUT,
        content_provenance=ContentProvenance.TEMPLATE,
    )
    policy = PolicyView(AutomationKey.FOLLOW_UPS, R, FWD, TELL)
    assert decide_route(view, policy, None, [], RecipientView(FWD)).automatic


def test_cap_check_bounds_every_cap_by_the_gate() -> None:
    from app.core.autonomy_gates import cap_check

    assert cap_check(R, FWD, UNSURE, 20).met
    assert cap_check(R, FWD, ASK, 1).met
    over = cap_check(R, FWD, UNSURE, 500)
    assert not over.met
    assert missing(over) == ["max_auto_per_day: 500 above 20"]
    assert missing(cap_check(A.SEND_MESSAGE, CUS, ASK, 5)) == ["max_auto_per_day: 5 above 0"]


def test_shadow_evidence_belongs_to_the_automations_own_jobs() -> None:
    from app.core.autonomy_gates import shadow_jobs
    from app.core.shadow import ShadowJob

    assert shadow_jobs(AutomationKey.FOLLOW_UPS) == {ShadowJob.FOLLOW_UPS}
    assert shadow_jobs(AutomationKey.LIVE_TRACKING) == {ShadowJob.BUYER_UPDATES}
    assert shadow_jobs(AutomationKey.SMART_INBOX) == {
        ShadowJob.INTAKE_LINKING,
        ShadowJob.INTAKE_INTENT,
    }
    assert shadow_jobs(AutomationKey.PURSER) == frozenset()
    # No job is shared: one automation can't borrow another's comparisons.
    seen: set[ShadowJob] = set()
    for automation in AutomationKey:
        jobs = shadow_jobs(automation)
        assert not jobs & seen
        seen |= jobs
