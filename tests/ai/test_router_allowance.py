"""The router's `FeatureGate` refuses a task whose feature a used-up `pause` allowance stopped,
with reason `allowance_exhausted` (ADR 0214): no provider call and no `ai_runs` row. The real gate
(`AIRunService.feature_decision`) reads the pause from the workspace's repositories."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import pytest

from app.core.ai_features import AIFeature, FeatureReason
from app.core.exceptions import AIFeatureDisabledError
from app.core.tenancy import TenantContext
from app.services.ai_run_service import AIRunService
from tests.ai.conftest import VALID_INTENT, MakeHarness
from tests.ai.test_router_feature_gate import gated, provider_calls, run
from tests.ai_switches import StubFeatures


async def test_a_paused_feature_is_refused_with_allowance_exhausted(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    h.a.push("intake_classify", VALID_INTENT)
    router = gated(h, StubFeatures(paused={AIFeature.SMART_INBOX}))
    with pytest.raises(AIFeatureDisabledError) as caught:
        await run(router, tenant_a)
    assert caught.value.reason == "allowance_exhausted"
    assert provider_calls(h) == 0
    assert h.recorder.runs == {}


async def test_another_meters_pause_changes_nothing(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness()
    h.a.push("intake_classify", VALID_INTENT)
    assert (await run(gated(h, StubFeatures(paused={AIFeature.PURSER})), tenant_a)).ok


@dataclass
class _Features:
    stored: dict[str, bool]
    paused: frozenset[str]
    asked_at: list[datetime]

    async def switches(self) -> dict[str, bool]:
        return self.stored

    async def state(self) -> tuple[dict[str, bool], dict[str, Any]]:
        """Switches and modes (ADR 0212): no workspace mode set."""
        return self.stored, {}

    async def paused_features(self, at: datetime) -> frozenset[str]:
        self.asked_at.append(at)
        return self.paused

    async def credit_account(self) -> None:
        """Not on AI credits (#709): nothing pauses on credits."""
        return None

    async def platform_off(self) -> frozenset[str]:
        """No EximFlow override (#716)."""
        return frozenset()


@dataclass
class _Repos:
    features: Any


async def test_the_run_service_gate_reads_the_pause(tenant_a: TenantContext) -> None:
    features = _Features({}, frozenset({"document_reading"}), [])

    @asynccontextmanager
    async def scope(ctx: TenantContext) -> AsyncIterator[_Repos]:
        yield _Repos(features)

    service = AIRunService(scope)  # type: ignore[arg-type]
    paused = await service.feature_decision(tenant_a, AIFeature.DOCUMENT_READING)
    assert paused.reason is FeatureReason.ALLOWANCE_EXHAUSTED
    assert (await service.feature_decision(tenant_a, AIFeature.PURSER)).enabled
    assert len(features.asked_at) == 2

    @asynccontextmanager
    async def bare(ctx: TenantContext) -> AsyncIterator[_Repos]:
        yield _Repos(None)

    assert (await AIRunService(bare).feature_decision(tenant_a, AIFeature.DOCUMENT_READING)).enabled  # type: ignore[arg-type]
