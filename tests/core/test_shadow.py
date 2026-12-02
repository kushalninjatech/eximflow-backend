"""Shadow vocabulary and the shadow scope (ADR 0212)."""

from __future__ import annotations

import asyncio

from app.core import copy
from app.core.ai_features import AIFeature
from app.core.shadow import (
    GRADED_VERDICTS,
    JOB_FEATURE,
    OBSERVE_WINDOW,
    MetricKey,
    ShadowJob,
    Verdict,
    current_shadow,
    in_shadow,
    shadow_scope,
)


def test_every_job_has_a_feature_a_window_and_copy() -> None:
    assert set(JOB_FEATURE) == set(ShadowJob)
    assert set(OBSERVE_WINDOW) == set(ShadowJob)
    assert all(w.total_seconds() > 0 for w in OBSERVE_WINDOW.values())
    assert set(copy.SHADOW_JOB_NAMES) == {j.value for j in ShadowJob}
    assert set(copy.SHADOW_JOB_DESCRIPTIONS) == {j.value for j in ShadowJob}
    assert set(copy.SHADOW_VERDICT_LABELS) == {v.value for v in Verdict}
    texts = [
        *copy.SHADOW_JOB_NAMES.values(),
        *copy.SHADOW_JOB_DESCRIPTIONS.values(),
        *copy.SHADOW_VERDICT_LABELS.values(),
        *copy.SHADOW.values(),
    ]
    assert not [t for t in texts if "agent" in t.lower()]


def test_no_human_action_is_never_graded() -> None:
    assert Verdict.NO_HUMAN_ACTION not in GRADED_VERDICTS
    assert GRADED_VERDICTS | {Verdict.NO_HUMAN_ACTION} == set(Verdict)


def test_verdict_counts_are_metrics() -> None:
    assert {v.value for v in Verdict} <= {m.value for m in MetricKey}


def test_scope_allows_only_its_own_feature_and_is_undone() -> None:
    assert current_shadow() is None
    with shadow_scope(ShadowJob.INTAKE_INTENT) as scope:
        assert scope.feature is AIFeature.SMART_INBOX
        assert in_shadow(AIFeature.SMART_INBOX)
        assert not in_shadow(AIFeature.DOCUMENT_READING)
        assert current_shadow() == scope
    assert current_shadow() is None
    assert not in_shadow(AIFeature.SMART_INBOX)


def test_scope_does_not_leak_into_other_tasks() -> None:
    seen: list[bool] = []

    async def other() -> None:
        seen.append(in_shadow(AIFeature.SMART_INBOX))

    async def main() -> None:
        task = asyncio.create_task(other())
        await task
        with shadow_scope(ShadowJob.INTAKE_LINKING):
            inner = asyncio.create_task(other())  # inherits the scope (copied context)
            await inner

    asyncio.run(main())
    assert seen == [False, True]


def test_scope_is_reset_on_error() -> None:
    try:
        with shadow_scope(ShadowJob.FOLLOW_UPS):
            raise RuntimeError("boom")
    except RuntimeError:
        pass
    assert current_shadow() is None
