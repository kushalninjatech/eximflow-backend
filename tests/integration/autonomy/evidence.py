"""Synthetic autonomy-gate evidence for tests (ADR 0213). Never real data.

- `MetEvidence`: a fixed source that meets every gate (for helpers that only need a raised
  policy to test routing; pass it to `AutomationService(..., evidence=...)`).
- `seed_shadow(ws, ...)`: daily shadow match-rate rows in the workspace (what `DbGateEvidence`
  reads), so evidence is measured through the real queries.
- `golden_passed(monkeypatch, tmp_path)`: points the nightly results file at one whose golden suites
  pass every gate's pass^5 bar.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.core import clock
from app.core.approval_constants import ActionType, AutomationKey, RecipientClass
from app.core.autonomy_gates import GOLDEN, ApprovalTally, GateEvidence, GoldenResult
from app.core.constants import ActorType
from app.core.shadow import MetricKey
from app.core.shadow_metrics import empty_agreement
from app.core.stats import rate
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.approval import Approval
from app.repositories.shadow import AIJobMetricRepository, MetricRow
from app.services import automation_readiness_service
from tests.integration.conftest import Workspace

# Enough clean shadow comparisons for any gate: the Wilson lower bound of 200/200 is 0.981.
ENOUGH = 200


class MetEvidence:
    """Evidence that meets every gate: 200 clean shadow matches and pass^5 = 1."""

    async def evidence(
        self, automation: AutomationKey, action: ActionType, cls: RecipientClass
    ) -> GateEvidence:
        shadow = replace(
            empty_agreement(action.value, cls.value),
            samples=ENOUGH,
            matches=ENOUGH,
            rate=rate(ENOUGH, ENOUGH),
            recent=ENOUGH,
        )
        return GateEvidence(
            shadow=shadow,
            approvals=ApprovalTally(),
            golden=GoldenResult("synthetic", "pass^5", Decimal("1")),
        )


async def seed_shadow(
    ws: Workspace,
    action: ActionType,
    cls: RecipientClass,
    *,
    n: int = ENOUGH,
    matches: int | None = None,
    job: str = "follow_ups",
    day: date | None = None,
) -> None:
    """One day of shadow comparisons for this pair (`ai_job_metrics_daily`, as the rollup writes)."""
    ok = n if matches is None else matches
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        await AIJobMetricRepository(s).upsert(
            ws.tenant_id,
            [
                MetricRow(
                    day=day or clock.now().date(),
                    job=job,
                    action_type=action.value,
                    recipient_class=cls.value,
                    metric=MetricKey.MATCH_RATE.value,
                    value=Decimal(ok) / Decimal(n) if n else Decimal(0),
                    n=n,
                    successes=ok,
                )
            ],
        )


def _suite(name: str, value: float) -> dict[str, Any]:
    return {
        "suite": name,
        "level": "L1",
        "jobs": [name],
        "real_models": True,
        "status": "passed",
        "reason": None,
        "started_at": "2026-11-30T02:00:00Z",
        "finished_at": "2026-11-30T02:30:00Z",
        "tests": {"passed": 10, "failed": 0, "skipped": 0, "errors": 0},
        "metrics": {"gate_row_actions.pass^5": value},
        "families": ["anthropic", "openai"],
        "trials": 5,
    }


def golden_passed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, value: float = 1.0) -> Path:
    """A synthetic nightly results file where every golden suite passed with `value`."""
    path = tmp_path / f"latest-{uuid.uuid4().hex}.json"  # a new file: never a cached read
    path.write_text(
        json.dumps(
            {
                "format": "eximflow.eval_results.v1",
                "generated_at": "2026-11-30T03:00:00Z",
                "families": {"available": ["anthropic", "openai"], "real_models": True},
                "suites": [_suite(ref.suite, value) for ref in GOLDEN.values()],
            }
        )
    )
    monkeypatch.setattr(automation_readiness_service, "RESULTS_PATH", path)
    return path


async def seed_gate_evidence(
    ws: Workspace,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    action: ActionType = ActionType.SEND_REMINDER,
    cls: RecipientClass = RecipientClass.REGULAR_FORWARDER,
    *,
    job: str = "follow_ups",
) -> None:
    """Evidence that meets the gate of (action, class) in this workspace, through the database:
    shadow comparisons of `job` (count only for the automation that owns that job)."""
    golden_passed(monkeypatch, tmp_path)
    await seed_shadow(ws, action, cls, job=job)


async def insert_decided(
    ws: Workspace,
    *,
    count: int,
    status: str,
    start: datetime,
    reason_code: str | None = None,
    automation: str = "follow_ups",
    action: ActionType = ActionType.SEND_REMINDER,
    cls: RecipientClass = RecipientClass.REGULAR_FORWARDER,
    step: timedelta = timedelta(minutes=1),
) -> list[uuid.UUID]:
    """`count` approvals a person decided, one `step` apart from `start` (synthetic history)."""
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    ids: list[uuid.UUID] = []
    async with tenant_session(ctx, ws.sessions) as s:
        for i in range(count):
            at = start + step * i
            row = Approval(
                tenant_id=ws.tenant_id,
                automation=automation,
                action_type=action.value,
                summary=f"Synthetic reminder {i}",
                payload={"subject": "SI", "body": "Synthetic"},
                recipient_class=cls.value,
                route="require_approval",
                route_reason="no_policy",
                status=status,
                decided_by=ws.owner_id,
                decided_at=at,
                reject_reason="synthetic" if status == "rejected" else None,
                reject_reason_code=reason_code,
                trigger_provenance="deterministic",
                content_provenance="template",
            )
            s.add(row)
            await s.flush()
            ids.append(row.id)
    return ids
