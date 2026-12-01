"""Nightly shadow comparison, metrics rollup and retention (ADR 0210 §6, ADR 0212).

- `compare_tenant`: each pending shadow run goes to its job's comparator; a decision becomes a
  `shadow_matches` row and the run is closed. Each run is compared in its own SAVEPOINT, so one
  failure never stops the batch (it is retried the next night).
- `rollup_tenant`: recomputes `ai_job_metrics_daily` for the last `rollup_days` days from runs and
  matches (idempotent upserts; a run compared late still lands on its own day).
- `purge`: deletes runs older than the retention window across tenants (scheduler-owned
  function, a count only). Matches go with their runs; daily metrics are kept.
- `fan_out`: one tenant task per active tenant (the scan can't see which tenants have runs).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from app.clients.queue.base import TaskQueue
from app.core.config import get_settings
from app.core.constants import ActorType
from app.core.logging import get_logger
from app.core.shadow import GRADED_VERDICTS, MetricKey, ShadowJob, ShadowRunStatus, Verdict
from app.core.tenancy import TenantContext
from app.db.field_encryption import get_field_cipher, is_ciphertext, value_aad
from app.db.session import SessionMaker, system_session, tenant_session
from app.models.shadow import ShadowMatch, ShadowRun
from app.repositories.maintenance import MaintenanceRepository
from app.repositories.shadow import MatchTotals, MetricRow, ShadowRepositories
from app.repositories.unit_of_work import UnitOfWork
from app.services.document_field_service import SHADOW_COLUMN, SHADOW_TABLE
from app.services.shadow.comparators import COMPARATORS, Comparator, RunView

log = get_logger("shadow.compare")

COMPARE_TENANT_TASK = "eximflow.shadow.compare_tenant"
ROLLUP_TENANT_TASK = "eximflow.shadow.rollup_tenant"
SIX_DP = Decimal("0.000001")


@dataclass(frozen=True)
class ShadowSettings:
    batch: int = 500
    # Metrics are recomputed for this many days back (the longest observation window + margin).
    rollup_days: int = 40
    retention: timedelta = timedelta(days=180)
    purge_batch: int = 10_000
    purge_rounds: int = 20
    max_tenants: int = 5_000

    @classmethod
    def from_config(cls) -> ShadowSettings:
        return cls(retention=timedelta(days=get_settings().shadow_retention_days))


@dataclass
class CompareReport:
    examined: int = 0
    compared: int = 0
    waiting: int = 0
    errors: list[str] = field(default_factory=list)


def run_view(ctx: TenantContext, run: ShadowRun) -> RunView:
    """The run as comparators see it: sensitive values decrypted (ADR 0067), nothing else."""
    output: dict[str, Any] = dict(run.output)
    if run.job == ShadowJob.DOCUMENT_READING.value:
        output["fields"] = [_plain(ctx, f) for f in output.get("fields", [])]
    return RunView(
        id=run.id,
        job=ShadowJob(run.job),
        created_at=run.created_at,
        observe_until=run.observe_until,
        output=output,
        context=dict(run.context),
        action_type=run.action_type,
        recipient_class=run.recipient_class,
    )


def _plain(ctx: TenantContext, f: Mapping[str, Any]) -> dict[str, Any]:
    if not f.get("sensitive") or not is_ciphertext(f.get("value")):
        return dict(f)
    clear = get_field_cipher().decrypt_json(
        f["value"], aad=value_aad(ctx.tenant_id, SHADOW_TABLE, SHADOW_COLUMN)
    )
    return {**f, "value": clear.get("value"), "normalized": clear.get("normalized")}


class ShadowCompareService:
    def __init__(
        self,
        sessions: SessionMaker,
        settings: ShadowSettings | None = None,
        comparators: Mapping[ShadowJob, Comparator[Any]] | None = None,
    ) -> None:
        self._sessions = sessions
        self._settings = settings or ShadowSettings()
        self._comparators = comparators or COMPARATORS

    # ---------------------------------------------------------------- per tenant

    async def compare_tenant(self, ctx: TenantContext, *, now: datetime) -> CompareReport:
        report = CompareReport()
        async with tenant_session(ctx, self._sessions) as s:
            repos = ShadowRepositories.for_session(s)
            uow = UnitOfWork(s)
            for run in await repos.runs.pending(limit=self._settings.batch):
                report.examined += 1
                try:
                    async with uow.savepoint():
                        done = await self._compare_one(ctx, repos, run, now=now)
                except Exception as exc:  # noqa: BLE001 - one run must not stop the batch
                    report.errors.append(f"{run.id}: {type(exc).__name__}")
                    log.warning(
                        "shadow_compare_failed", run_id=str(run.id), error=type(exc).__name__
                    )
                    continue
                if done:
                    report.compared += 1
                else:
                    report.waiting += 1
        log.info(
            "shadow_compared",
            tenant_id=str(ctx.tenant_id),
            examined=report.examined,
            compared=report.compared,
        )
        return report

    async def _compare_one(
        self, ctx: TenantContext, repos: ShadowRepositories, run: ShadowRun, *, now: datetime
    ) -> bool:
        comparator = self._comparators[ShadowJob(run.job)]
        view = run_view(ctx, run)
        observed = await comparator.observe(repos.observe, view)
        result = comparator.compare(view, observed, now=now)
        if result is None:
            return False
        await repos.matches.add(
            ShadowMatch(
                tenant_id=ctx.tenant_id,
                shadow_run_id=run.id,
                run_created_at=run.created_at,
                job=run.job,
                action_type=run.action_type,
                recipient_class=run.recipient_class,
                verdict=result.verdict.value,
                critical_error=result.critical_error,
                field_scores=dict(result.field_scores),
                fields_scored=result.fields_scored,
                fields_matched=result.fields_matched,
                details=dict(result.details),
                human_action_at=result.human_action_at,
            )
        )
        run.status = ShadowRunStatus.COMPARED.value
        run.compared_at = now
        await repos.runs.flush()
        return True

    async def rollup_tenant(self, ctx: TenantContext, *, now: datetime) -> int:
        first = now.date() - timedelta(days=self._settings.rollup_days)
        since = datetime.combine(first, time(0), tzinfo=UTC)
        until = datetime.combine(now.date() + timedelta(days=1), time(0), tzinfo=UTC)
        async with tenant_session(ctx, self._sessions) as s:
            repos = ShadowRepositories.for_session(s)
            rows = metric_rows(
                await repos.runs.runs_by_day(since=since, until=until),
                await repos.matches.totals_by_day(since=since, until=until),
            )
            return await repos.metrics.upsert(ctx.tenant_id, rows)

    # ---------------------------------------------------------------- cell level

    async def fan_out(self, queue: TaskQueue, task: str) -> int:
        async with system_session(self._sessions) as s:
            tenants = await MaintenanceRepository(s).active_tenant_ids(
                limit=self._settings.max_tenants
            )
        for tenant_id in tenants:
            await queue.enqueue(
                task, TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM), {}
            )
        return len(tenants)

    async def purge(self, *, now: datetime) -> int:
        """Shadow runs (and their matches) older than the retention window, in batches."""
        before = now - self._settings.retention
        total = 0
        for _ in range(self._settings.purge_rounds):
            async with system_session(self._sessions) as s:
                n = await ShadowRepositories.for_session(s).runs.purge(
                    before=before, limit=self._settings.purge_batch
                )
            total += n
            if n < self._settings.purge_batch:
                break
        if total:
            log.info("shadow_runs_purged", count=total)
        return total


# ================================================================ metrics (pure)


def _value(successes: int, n: int) -> Decimal:
    return (Decimal(successes) / Decimal(n)).quantize(SIX_DP) if n else Decimal(0)


def _row(key: tuple[date, str, str, str], metric: MetricKey, successes: int, n: int) -> MetricRow:
    day, job, action, klass = key
    return MetricRow(day, job, action, klass, metric.value, _value(successes, n), n, successes)


def _count(key: tuple[date, str, str, str], metric: MetricKey, n: int) -> MetricRow:
    day, job, action, klass = key
    return MetricRow(day, job, action, klass, metric.value, Decimal(n), n, n)


def metric_rows(
    runs: Iterable[tuple[date, str, str, str, int]], totals: Sequence[MatchTotals]
) -> list[MetricRow]:
    """Daily metrics per (day, job, action type, recipient class): counts of runs and verdicts,
    and the rates gates read (`match_rate`, `critical_error_rate`, `field_accuracy`), each with
    its successes and `n` so a Wilson interval can be computed over any period."""
    created: dict[tuple[date, str, str, str], int] = defaultdict(int)
    for day, job, action, klass, n in runs:
        created[(day, job, action, klass)] += n
    by_key = {(t.day, t.job, t.action_type, t.recipient_class): t for t in totals}
    out: list[MetricRow] = []
    for key in sorted(set(created) | set(by_key)):
        out.append(_count(key, MetricKey.RUNS, created.get(key, 0)))
        t = by_key.get(key)
        verdicts = t.verdicts if t else {}
        compared = sum(verdicts.values())
        out.append(_count(key, MetricKey.COMPARED, compared))
        for verdict in Verdict:
            out.append(_count(key, MetricKey(verdict.value), verdicts.get(verdict.value, 0)))
        critical = t.critical_errors if t else 0
        out.append(_count(key, MetricKey.CRITICAL_ERRORS, critical))
        graded = sum(verdicts.get(v.value, 0) for v in GRADED_VERDICTS)
        out.append(_row(key, MetricKey.MATCH_RATE, verdicts.get(Verdict.MATCH.value, 0), graded))
        out.append(_row(key, MetricKey.CRITICAL_ERROR_RATE, min(critical, graded), graded))
        if t is not None and t.fields_scored:
            out.append(_row(key, MetricKey.FIELD_ACCURACY, t.fields_matched, t.fields_scored))
    return out
