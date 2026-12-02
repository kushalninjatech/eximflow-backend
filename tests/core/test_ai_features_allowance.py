"""The `allowance_exhausted` reason (ADR 0214, amending ADR 0080): checked after the four switch
reasons, named in the 409, and applied by every gate that already calls `decide`."""

from __future__ import annotations

from typing import Any

import pytest

from app.core.ai_features import AIFeature, FeatureReason, decide, disabled_error
from app.core.ai_usage import Meter, features_paused_by
from app.core.tenancy import TenantContext
from app.services.ai_feature_service import AIFeatureService, feature_enabled
from tests.ai_switches import deployment
from tests.services.test_ai_feature_service import FakeRepo, Recorder

PAUSED = features_paused_by([Meter.DOCUMENT_PAGES_READ])


def test_a_paused_feature_is_off_with_its_own_reason() -> None:
    d = decide(AIFeature.DOCUMENT_READING, deployment(), {}, paused=PAUSED)
    assert not d.enabled
    assert d.reason is FeatureReason.ALLOWANCE_EXHAUSTED
    assert d.deployment_enabled
    assert d.workspace_enabled
    other = decide(AIFeature.SMART_INBOX, deployment(), {}, paused=PAUSED)
    assert other.enabled


@pytest.mark.parametrize(
    ("dep", "workspace", "reason"),
    [
        (deployment(ai=False), {}, FeatureReason.AI_OFF_FOR_DEPLOYMENT),
        (
            deployment(off={AIFeature.DOCUMENT_READING}),
            {},
            FeatureReason.FEATURE_OFF_FOR_DEPLOYMENT,
        ),
        (deployment(), {"all": False}, FeatureReason.AI_OFF_FOR_WORKSPACE),
        (deployment(), {"document_reading": False}, FeatureReason.FEATURE_OFF_FOR_WORKSPACE),
    ],
)
def test_switch_reasons_come_before_the_allowance(
    dep: Any, workspace: dict[str, bool], reason: FeatureReason
) -> None:
    assert decide(AIFeature.DOCUMENT_READING, dep, workspace, paused=PAUSED).reason is reason


def test_the_409_says_paused_until_next_month_and_the_manual_way() -> None:
    err = disabled_error(decide(AIFeature.DOCUMENT_READING, deployment(), {}, paused=PAUSED))
    assert err.details == {
        "code": "ai_feature_disabled",
        "feature": "document_reading",
        "reason": "allowance_exhausted",
    }
    assert "paused until next month" in err.message
    assert "allowance" in err.message
    off = disabled_error(decide(AIFeature.DOCUMENT_READING, deployment(), {"all": False}))
    assert "turned off" in off.message


def test_without_paused_features_decide_is_unchanged() -> None:
    assert decide(AIFeature.PURSER, deployment(), {}).reason is FeatureReason.ON


async def test_the_request_gate_reads_the_pause_once_and_shows_it(tenant_a: TenantContext) -> None:
    repo = FakeRepo()
    repo.paused = PAUSED
    svc = AIFeatureService(tenant_a, repo, Recorder(), Recorder(), deployment=deployment())  # type: ignore[arg-type]
    assert not await svc.enabled(AIFeature.DOCUMENT_READING)
    assert await svc.enabled(AIFeature.SMART_INBOX)
    queries = repo.queries
    await svc.enabled(AIFeature.PURSER)
    assert repo.queries == queries  # cached for the request
    view = await svc.overview()
    reading = next(f for f in view.features if f.key is AIFeature.DOCUMENT_READING)
    assert reading.reason is FeatureReason.ALLOWANCE_EXHAUSTED
    assert reading.reason_label.startswith("Paused")
    assert reading.can_enable  # nothing to switch: it clears with the month or the allowance


async def test_a_deployment_without_ai_never_reads_the_pause(tenant_a: TenantContext) -> None:
    repo = FakeRepo()
    svc = AIFeatureService(tenant_a, repo, Recorder(), Recorder(), deployment=deployment(ai=False))  # type: ignore[arg-type]
    await svc.overview()
    assert not await svc.enabled(AIFeature.DOCUMENT_READING)
    assert repo.queries == 0


async def test_timers_and_tracking_see_the_pause() -> None:
    repo = FakeRepo()
    repo.paused = features_paused_by([Meter.TRACKED_CONTAINERS])
    assert not await feature_enabled(repo, AIFeature.LIVE_TRACKING, deployment())  # type: ignore[arg-type]
    assert await feature_enabled(repo, AIFeature.FOLLOW_UPS, deployment())  # type: ignore[arg-type]
