"""`run_extraction` closes a queued run when Document reading is off (#716): EximFlow's override
is recorded by name (`platform_override`), as the usage pauses are; other "off" reasons stay the
generic `ai_feature_disabled`."""

from __future__ import annotations

import uuid
from typing import Any, Literal

import pytest

from app.core.ai_features import AIFeature, FeatureDecision, decide
from app.core.extraction_constants import ExtractionStatus
from app.core.tenancy import TenantContext
from app.services.ai_feature_service import AIFeatureGate
from app.workers import extraction
from tests.ai_switches import deployment


class _Runner:
    def __init__(self) -> None:
        self.skipped: list[tuple[uuid.UUID, str]] = []
        self.ran = False

    async def skip(self, ctx: TenantContext, run_id: uuid.UUID, *, reason: str) -> bool:
        self.skipped.append((run_id, reason))
        return True

    async def run(self, ctx: TenantContext, run_id: uuid.UUID, **kw: Any) -> ExtractionStatus:
        self.ran = True
        return ExtractionStatus.SUCCEEDED


class _Gate:
    def __init__(self, decision: FeatureDecision) -> None:
        self._decision = decision

    async def decision(self, ctx: TenantContext, feature: AIFeature) -> FeatureDecision:
        return self._decision


def _wire(monkeypatch: pytest.MonkeyPatch, decision: FeatureDecision) -> _Runner:
    runner = _Runner()
    monkeypatch.setattr(extraction, "session_factory", lambda: object())
    monkeypatch.setattr(extraction, "build_runner", lambda sessions: runner)
    monkeypatch.setattr(AIFeatureGate, "on", classmethod(lambda cls, s: _Gate(decision)))
    return runner


READING = AIFeature.DOCUMENT_READING
ALL: Literal["all"] = "all"


@pytest.mark.parametrize(
    ("decision", "reason"),
    [
        (decide(READING, deployment(), {}, platform_off=ALL), "platform_override"),
        (
            decide(READING, deployment(), {}, platform_off=frozenset({READING.value})),
            "platform_override",
        ),
        (decide(READING, deployment(), {}, credits_exhausted=True), "credits_exhausted"),
        (decide(READING, deployment(), {READING.value: False}), "ai_feature_disabled"),
    ],
)
async def test_skipped_run_records_the_reason(
    monkeypatch: pytest.MonkeyPatch,
    tenant_a: TenantContext,
    decision: FeatureDecision,
    reason: str,
) -> None:
    runner = _wire(monkeypatch, decision)
    run_id = uuid.uuid4()
    status = await extraction.run_extraction(tenant_a, run_id)
    assert status is ExtractionStatus.SKIPPED
    assert runner.skipped == [(run_id, reason)]
    assert runner.ran is False


async def test_an_override_on_another_feature_does_not_skip(
    monkeypatch: pytest.MonkeyPatch, tenant_a: TenantContext
) -> None:
    decision = decide(READING, deployment(), {}, platform_off=frozenset({"purser"}))
    runner = _wire(monkeypatch, decision)
    assert await extraction.run_extraction(tenant_a, uuid.uuid4()) is ExtractionStatus.SUCCEEDED
    assert runner.skipped == []
    assert runner.ran is True
