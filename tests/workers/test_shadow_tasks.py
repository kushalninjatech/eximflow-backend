"""Shadow mode's Celery tasks and beat entries are registered (ADR 0212)."""

from __future__ import annotations

import app.workers.tasks  # noqa: F401 - registers every task module
from app.core.shadow import SHADOW_FREIGHT_QUOTE_TASK, SHADOW_PAYMENT_ADVICE_TASK
from app.services.shadow.compare import COMPARE_TENANT_TASK, ROLLUP_TENANT_TASK
from app.workers.celery_app import celery_app
from app.workers.shadow import COMPARE_TASK, RETENTION_TASK, ROLLUP_TASK


def test_tasks_are_registered() -> None:
    for name in (
        COMPARE_TASK,
        COMPARE_TENANT_TASK,
        ROLLUP_TASK,
        ROLLUP_TENANT_TASK,
        RETENTION_TASK,
        SHADOW_PAYMENT_ADVICE_TASK,
        SHADOW_FREIGHT_QUOTE_TASK,
    ):
        assert name in celery_app.tasks, name


def test_nightly_beat_entries() -> None:
    schedule = celery_app.conf.beat_schedule
    assert schedule["shadow-compare"]["task"] == COMPARE_TASK
    assert schedule["shadow-rollup"]["task"] == ROLLUP_TASK
    assert schedule["shadow-retention"]["task"] == RETENTION_TASK
    # Compare first, roll up after (the tenant compare task rolls up too).
    assert schedule["shadow-compare"]["schedule"].hour == {1}
    assert schedule["shadow-rollup"]["schedule"].hour == {4}
