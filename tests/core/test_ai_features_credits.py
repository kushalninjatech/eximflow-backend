"""AI credits pause AI (#709, ADR 0702, ADR 0760): the `credits_exhausted` and
`credits_cap_reached` reasons in `decide`, their 409 copy, and `credit_pause`, which reads the
workspace's account and effective credit policy (at-zero mode, runaway cap)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest

from app.core import copy
from app.core.ai_credit_policy import DEFAULT_CREDIT_POLICY, AtZeroMode, CreditPolicy
from app.core.ai_credits import FREE_FEATURES
from app.core.ai_features import (
    CREDIT_PAUSABLE,
    PAUSE_REASONS,
    AIFeature,
    AIMode,
    CreditPause,
    FeatureReason,
    decide,
    disabled_error,
)
from app.core.ai_usage import Meter, features_paused_by
from app.core.tenancy import TenantContext
from app.models.ai_credits import AICreditAccount
from app.services import ai_feature_service
from app.services.ai_feature_service import AIFeatureService, credit_pause
from tests.ai_switches import deployment
from tests.services.test_ai_feature_service import FakeRepo, Recorder

D = Decimal
ZERO = Decimal(0)
CYCLE = datetime(2026, 12, 1, tzinfo=UTC)
PAUSE: CreditPolicy = CreditPolicy(
    monthly_grant=D(1500),
    rollover=False,
    at_zero=AtZeroMode.PAUSE,
    runaway_multiple=D(5),
    low_ratio=D("0.2"),
)


# ---------------------------------------------------------------- AC1 decide


def test_credits_pause_metered_features() -> None:
    assert AIFeature.FORM_DRAFTS.value in CREDIT_PAUSABLE
    assert AIFeature.PURSER.value in CREDIT_PAUSABLE
    for key in CREDIT_PAUSABLE:
        d = decide(AIFeature(key), deployment(), {}, credits_exhausted=True)
        assert (d.mode, d.enabled, d.reason) == (
            AIMode.OFF,
            False,
            FeatureReason.CREDITS_EXHAUSTED,
        ), key
        assert d.workspace_enabled
        assert d.deployment_enabled
        cap = decide(AIFeature(key), deployment(), {}, credits_cap_reached=True)
        assert (cap.mode, cap.reason) == (AIMode.OFF, FeatureReason.CREDITS_CAP_REACHED), key
    # Without either flag nothing changes.
    assert decide(AIFeature.PURSER, deployment(), {}).reason is FeatureReason.ON


def test_unmetered_feature_not_paused() -> None:
    assert features_paused_by(Meter) - FREE_FEATURES == CREDIT_PAUSABLE
    assert AIFeature.ONBOARDING_IMPORT.value not in CREDIT_PAUSABLE
    unmetered = [f for f in AIFeature if f.value not in CREDIT_PAUSABLE]
    assert AIFeature.ONBOARDING_IMPORT in unmetered
    for feature in unmetered:
        for flags in ({"credits_exhausted": True}, {"credits_cap_reached": True}):
            d = decide(feature, deployment(), {}, **flags)
            assert d.reason is FeatureReason.ON, (feature, flags)
            assert d.enabled


@pytest.mark.parametrize(
    ("dep", "workspace", "modes", "reason"),
    [
        (deployment(ai=False), {}, {}, FeatureReason.AI_OFF_FOR_DEPLOYMENT),
        (deployment(off={AIFeature.PURSER}), {}, {}, FeatureReason.FEATURE_OFF_FOR_DEPLOYMENT),
        (deployment(), {"all": False}, {}, FeatureReason.AI_OFF_FOR_WORKSPACE),
        (deployment(), {"purser": False}, {}, FeatureReason.FEATURE_OFF_FOR_WORKSPACE),
        (deployment(), {}, {"all": AIMode.SHADOW}, FeatureReason.SHADOW_UNSUPPORTED),
    ],
)
def test_switch_and_shadow_reasons_win(
    dep: Any, workspace: dict[str, bool], modes: dict[str, AIMode], reason: FeatureReason
) -> None:
    for flags in ({"credits_exhausted": True}, {"credits_cap_reached": True}):
        d = decide(AIFeature.PURSER, dep, workspace, modes=modes, **flags)
        assert d.reason is reason, flags


def test_shadow_is_never_paused_by_credits() -> None:
    # Document reading can run in shadow (ADR 0212): shadow records no usage, so it stays shadow.
    d = decide(
        AIFeature.DOCUMENT_READING,
        deployment(),
        {},
        modes={"document_reading": AIMode.SHADOW},
        credits_exhausted=True,
        credits_cap_reached=True,
    )
    assert (d.mode, d.reason) == (AIMode.SHADOW, FeatureReason.SHADOW_FOR_WORKSPACE)


def test_reason_order_exhausted_then_cap_then_allowance() -> None:
    paused = features_paused_by([Meter.ASSISTANT_QUESTIONS])
    both = decide(
        AIFeature.PURSER,
        deployment(),
        {},
        paused=paused,
        credits_exhausted=True,
        credits_cap_reached=True,
    )
    assert both.reason is FeatureReason.CREDITS_EXHAUSTED
    cap = decide(AIFeature.PURSER, deployment(), {}, paused=paused, credits_cap_reached=True)
    assert cap.reason is FeatureReason.CREDITS_CAP_REACHED
    allowance = decide(AIFeature.PURSER, deployment(), {}, paused=paused)
    assert allowance.reason is FeatureReason.ALLOWANCE_EXHAUSTED
    assert {
        FeatureReason.ALLOWANCE_EXHAUSTED,
        FeatureReason.CREDITS_EXHAUSTED,
        FeatureReason.CREDITS_CAP_REACHED,
    } == PAUSE_REASONS


def test_409_copy_names_the_reason_and_the_manual_way() -> None:
    err = disabled_error(decide(AIFeature.FORM_DRAFTS, deployment(), {}, credits_exhausted=True))
    assert err.details == {
        "code": "ai_feature_disabled",
        "feature": "form_drafts",
        "reason": "credits_exhausted",
    }
    assert err.message == (
        "Draft with AI is paused: this month's AI credits are used up. "
        + copy.AI_FEATURE_MANUAL["form_drafts"]
    )
    cap = disabled_error(decide(AIFeature.PURSER, deployment(), {}, credits_cap_reached=True))
    assert cap.details["reason"] == "credits_cap_reached"
    assert "safety limit" in cap.message
    assert copy.AI_FEATURE_MANUAL["purser"] in cap.message
    assert copy.AI_FEATURE_REASONS["credits_exhausted"] == "Paused: AI credits used up"
    assert copy.AI_FEATURE_REASONS["credits_cap_reached"]
    for text in (
        cap.message,
        err.message,
        *(copy.AI_CREDIT_ALERTS.values()),
        copy.AI_FEATURE_REASONS["credits_cap_reached"],
    ):
        assert "agent" not in text.lower()


# ---------------------------------------------------------------- credit_pause


class CreditRepo(FakeRepo):
    """`FakeRepo` with an AI credit account and this cycle's usage."""

    def __init__(
        self,
        balance: Decimal | None,
        *,
        credited: Decimal = ZERO,
        used: Decimal = ZERO,
    ) -> None:
        super().__init__()
        self.account = (
            None
            if balance is None
            else AICreditAccount(
                id=uuid.uuid4(),
                tenant_id=uuid.uuid4(),
                balance=balance,
                cycle_started_at=CYCLE,
                cycle_credited=credited,
            )
        )
        self.used = used
        self.db = object()
        self.usage_reads: list[datetime] = []

    async def credit_account(self) -> AICreditAccount | None:  # type: ignore[override]
        return self.account

    async def cycle_credit_usage(self, since: datetime) -> Decimal:
        self.usage_reads.append(since)
        return self.used


@pytest.fixture
def policy(monkeypatch: pytest.MonkeyPatch) -> dict[str, CreditPolicy]:
    """The effective policy `credit_pause` reads (no database: the service's loader stubbed)."""
    current = {"policy": DEFAULT_CREDIT_POLICY}

    async def load(session: object) -> CreditPolicy:
        return current["policy"]

    monkeypatch.setattr(ai_feature_service, "load_effective_policy", load)
    return current


async def test_no_account_never_pauses(policy: dict[str, CreditPolicy]) -> None:
    policy["policy"] = PAUSE
    assert await credit_pause(CreditRepo(None)) == CreditPause()  # type: ignore[arg-type]


async def test_continue_mode_at_zero_does_not_pause(policy: dict[str, CreditPolicy]) -> None:
    repo = CreditRepo(D(0), credited=D(100), used=D(150))
    assert await credit_pause(repo) == CreditPause()  # type: ignore[arg-type]
    # The cap was checked: 5 x max(1500, 100) = 7500 > 150.
    assert repo.usage_reads == [CYCLE]


async def test_pause_mode_at_zero_pauses(policy: dict[str, CreditPolicy]) -> None:
    policy["policy"] = PAUSE
    repo = CreditRepo(D(0), credited=D(100), used=D(100))
    assert await credit_pause(repo) == CreditPause(exhausted=True)  # type: ignore[arg-type]
    assert repo.usage_reads == []  # exhausted wins: no sum needed
    # Above 0 (even a sliver) it is not exhausted.
    sliver = CreditRepo(D("0.0001"), credited=D(100), used=D(100))
    assert await credit_pause(sliver) == CreditPause()  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("grant", "credited", "multiple", "used", "reached"),
    [
        # 5 x max(1500, 100) = 7500
        (D(1500), D(100), D(5), D(7499.9999), False),
        (D(1500), D(100), D(5), D(7500), True),
        # credits beyond the grant raise the base: 2 x max(10, 300) = 600
        (D(10), D(300), D(2), D(599), False),
        (D(10), D(300), D(2), D(600), True),
        # no grant, credits only: 1 x 50
        (D(0), D(50), D(1), D(50), True),
    ],
)
async def test_runaway_cap(
    policy: dict[str, CreditPolicy],
    grant: Decimal,
    credited: Decimal,
    multiple: Decimal,
    used: Decimal,
    reached: bool,
) -> None:
    # In both modes: a balance above 0 in pause mode still hits the cap.
    for mode in AtZeroMode:
        policy["policy"] = CreditPolicy(
            monthly_grant=grant,
            rollover=False,
            at_zero=mode,
            runaway_multiple=multiple,
            low_ratio=D("0.2"),
        )
        repo = CreditRepo(D(1), credited=credited, used=used)
        assert await credit_pause(repo) == CreditPause(cap_reached=reached)  # type: ignore[arg-type]


async def test_cap_off_without_grant_or_credits(policy: dict[str, CreditPolicy]) -> None:
    policy["policy"] = CreditPolicy(
        monthly_grant=D(0),
        rollover=False,
        at_zero=AtZeroMode.CONTINUE_AND_ALERT,
        runaway_multiple=D(1),
        low_ratio=D("0.2"),
    )
    repo = CreditRepo(D(0), credited=D(0), used=D(10_000))
    assert await credit_pause(repo) == CreditPause()  # type: ignore[arg-type]
    assert repo.usage_reads == []  # no cap, no sum


async def test_service_reads_credits_once_and_shows_the_reason(
    policy: dict[str, CreditPolicy], tenant_a: TenantContext
) -> None:
    policy["policy"] = PAUSE
    repo = CreditRepo(D(0), credited=D(10))
    svc = AIFeatureService(tenant_a, repo, Recorder(), Recorder(), deployment=deployment())  # type: ignore[arg-type]
    assert not await svc.enabled(AIFeature.PURSER)
    assert await svc.enabled(AIFeature.FOLLOW_UPS)  # no meter pauses it
    overview = await svc.overview()
    purser = next(f for f in overview.features if f.key is AIFeature.PURSER)
    assert (purser.enabled, purser.reason) == (False, FeatureReason.CREDITS_EXHAUSTED)
    assert purser.reason_label == "Paused: AI credits used up"
    assert purser.workspace_enabled is True
    onboarding = next(f for f in overview.features if f.key is AIFeature.ONBOARDING_IMPORT)
    assert onboarding.reason is not FeatureReason.CREDITS_EXHAUSTED
    # A top-up is read by the next service (the next request): no restart.
    assert repo.account is not None
    repo.account.balance = D(5)
    fresh = AIFeatureService(tenant_a, repo, Recorder(), Recorder(), deployment=deployment())  # type: ignore[arg-type]
    assert await fresh.enabled(AIFeature.PURSER)


def test_credit_pause_reason_follows_decide() -> None:
    """#1030: the credit status's `paused_reason` is `decide`'s reason for a pausable feature."""
    from app.core.ai_features import credit_pause_reason

    assert credit_pause_reason(CreditPause(), frozenset()) is None
    assert (
        credit_pause_reason(CreditPause(exhausted=True), frozenset())
        is FeatureReason.CREDITS_EXHAUSTED
    )
    assert (
        credit_pause_reason(CreditPause(cap_reached=True), frozenset({"purser"}))
        is FeatureReason.CREDITS_CAP_REACHED
    )
    assert (
        credit_pause_reason(CreditPause(), frozenset({"purser"}))
        is FeatureReason.ALLOWANCE_EXHAUSTED
    )
    # Not an AI feature key: ignored, never a crash.
    assert credit_pause_reason(CreditPause(), frozenset({"nope"})) is None
