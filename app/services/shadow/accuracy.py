"""The accuracy dashboard (screen AI-12; ADR 0210 §6, ADR 0212).

`GET /ai/accuracy`: per shadow job over a period, counts and rates from `ai_job_metrics_daily`
(every rate with its n and Wilson interval), plus the runs still waiting and the job's mode now.
`GET /ai/accuracy/{job}/samples`: shadow runs with what the AI would have done and, once compared,
what the person did. Bank details are never shown (masked); costs follow the reader's visibility.

Both read history only: they work with AI switched off (accuracy stays readable).
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from pydantic import JsonValue

from app.core import clock, copy
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.core.shadow import JOB_FEATURE, MetricKey, ShadowJob, ShadowRunStatus, Verdict
from app.core.stats import DEFAULT_CONFIDENCE, rate
from app.core.tenancy import TenantContext
from app.models.shadow import ShadowMatch, ShadowRun
from app.repositories.activity import AuditRepository
from app.repositories.cost_documents import CostDocumentRepository
from app.repositories.shadow import MetricRow, SampleFilters, ShadowRepositories
from app.schemas.shadow import (
    AccuracyJobRead,
    AccuracyRead,
    AccuracySliceRead,
    RateRead,
    SampleVerdictFilter,
    ShadowMatchRead,
    ShadowSamplePage,
    ShadowSampleRead,
    VerdictCounts,
)
from app.services.ai_feature_service import AIFeatureService

MAX_PERIOD_DAYS = 366
DEFAULT_PERIOD_DAYS = 30
MASK = "••••"


def rate_read(successes: int, n: int, confidence: float) -> RateRead:
    r = rate(successes, n, confidence=confidence)
    return RateRead(
        value=round(r.value, 6) if r.value is not None else None,
        n=r.n,
        successes=r.successes,
        lower=round(r.lower, 6),
        upper=round(r.upper, 6),
    )


@dataclass
class _Sums:
    runs: int = 0
    compared: int = 0
    critical: int = 0
    graded: int = 0
    matches: int = 0
    fields_scored: int = 0
    fields_matched: int = 0

    def __post_init__(self) -> None:
        self.verdicts: dict[str, int] = defaultdict(int)

    def add(self, row: MetricRow) -> None:
        metric = MetricKey(row.metric)
        if metric is MetricKey.RUNS:
            self.runs += row.n
        elif metric is MetricKey.COMPARED:
            self.compared += row.n
        elif metric is MetricKey.CRITICAL_ERRORS:
            self.critical += row.n
        elif metric is MetricKey.MATCH_RATE:
            self.graded += row.n
            self.matches += row.successes
        elif metric is MetricKey.FIELD_ACCURACY:
            self.fields_scored += row.n
            self.fields_matched += row.successes
        elif metric.value in Verdict._value2member_map_:
            self.verdicts[metric.value] += row.n

    def counts(self) -> VerdictCounts:
        return VerdictCounts(**{v.value: self.verdicts.get(v.value, 0) for v in Verdict})


class AccuracyService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: ShadowRepositories,
        features: AIFeatureService,
        *,
        cost_documents: CostDocumentRepository | None = None,
        audit: AuditRepository | None = None,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._features = features
        # Set for readers who may not see supplier-cost documents (ADR 0145): what the AI read
        # from such a document, and what the person did with it, stay out of the samples.
        self._cost_documents = cost_documents
        self._audit = audit

    async def overview(
        self,
        *,
        date_from: date | None = None,
        date_to: date | None = None,
        job: ShadowJob | None = None,
        confidence: float = DEFAULT_CONFIDENCE,
    ) -> AccuracyRead:
        end = date_to or clock.now().date()
        start = date_from or end - timedelta(days=DEFAULT_PERIOD_DAYS - 1)
        if start > end:
            raise BadRequestError(
                copy.SHADOW["bad_period"], details={"code": "accuracy_bad_period"}
            )
        if (end - start).days >= MAX_PERIOD_DAYS:
            raise BadRequestError(
                copy.SHADOW["period_too_long"].format(days=MAX_PERIOD_DAYS),
                details={"code": "accuracy_period_too_long"},
            )
        jobs = [job] if job is not None else list(ShadowJob)
        rows = await self._r.metrics.between(day_from=start, day_to=end, jobs=jobs)
        since = datetime.combine(start, time(0), tzinfo=UTC)
        until = datetime.combine(end + timedelta(days=1), time(0), tzinfo=UTC)
        return AccuracyRead(
            date_from=start,
            date_to=end,
            confidence=confidence,
            jobs=[
                await self._job(j, rows, since=since, until=until, confidence=confidence)
                for j in jobs
            ],
            method=copy.SHADOW["method"],
        )

    async def _job(
        self,
        job: ShadowJob,
        rows: Iterable[MetricRow],
        *,
        since: datetime,
        until: datetime,
        confidence: float,
    ) -> AccuracyJobRead:
        total = _Sums()
        slices: dict[tuple[str, str], _Sums] = defaultdict(_Sums)
        for row in rows:
            if row.job != job.value:
                continue
            total.add(row)
            if row.action_type or row.recipient_class:
                slices[(row.action_type, row.recipient_class)].add(row)
        feature = JOB_FEATURE[job]
        mode = await self._features.mode(feature)
        return AccuracyJobRead(
            job=job,
            name=copy.SHADOW_JOB_NAMES[job.value],
            description=copy.SHADOW_JOB_DESCRIPTIONS[job.value],
            feature=feature.value,
            mode=mode,
            mode_label=copy.AI_MODE_LABELS[mode.value],
            runs=total.runs,
            compared=total.compared,
            pending=await self._r.runs.count_pending(job, since=since, until=until),
            verdicts=total.counts(),
            match_rate=rate_read(total.matches, total.graded, confidence),
            field_accuracy=rate_read(total.fields_matched, total.fields_scored, confidence)
            if job is ShadowJob.DOCUMENT_READING
            else None,
            critical_errors=total.critical,
            critical_error_rate=rate_read(
                min(total.critical, total.graded), total.graded, confidence
            ),
            slices=[
                AccuracySliceRead(
                    action_type=action or None,
                    recipient_class=klass or None,
                    runs=s.runs,
                    compared=s.compared,
                    verdicts=s.counts(),
                    match_rate=rate_read(s.matches, s.graded, confidence),
                    critical_errors=s.critical,
                )
                for (action, klass), s in sorted(slices.items())
            ],
            last_run_at=await self._r.runs.last_run_at(job),
        )

    # ---------------------------------------------------------------- samples

    async def samples(
        self,
        job: ShadowJob,
        *,
        verdict: SampleVerdictFilter | None = None,
        critical_only: bool = False,
        action_type: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        reviewed: bool | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> ShadowSamplePage:
        filters = SampleFilters(
            job=job,
            verdict=Verdict(verdict) if verdict and verdict != "pending" else None,
            pending=verdict == "pending",
            critical_only=critical_only,
            action_type=action_type,
            reviewed=reviewed,
            created_from=datetime.combine(date_from, time(0), tzinfo=UTC) if date_from else None,
            created_to=datetime.combine(date_to + timedelta(days=1), time(0), tzinfo=UTC)
            if date_to
            else None,
        )
        runs, next_cursor = await self._r.runs.samples(filters, cursor=cursor, limit=limit)
        matches = await self._r.matches.for_runs(r.id for r in runs)
        hidden: set[uuid.UUID] = set()
        if self._cost_documents is not None:
            hidden = await self._cost_documents.cost_bearing(
                r.subject_id for r in runs if r.subject_type == "document"
            )
        items = []
        for r in runs:
            read = sample_read(r, matches.get(r.id))
            if r.subject_type == "document" and r.subject_id in hidden:
                read = read.model_copy(update={"output": {}, "match": None})
            items.append(read)
        return ShadowSamplePage(items=items, next_cursor=next_cursor)

    async def review(self, sample_id: uuid.UUID, note: str) -> ShadowSampleRead:
        """Note why a compared sample came out as it did. The verdict, the critical flag and the
        metrics are untouched (ADR 0212); a second review replaces the note, and the audit log
        keeps what it replaced."""
        if self._audit is None:  # pragma: no cover - wiring error, not a request error
            raise RuntimeError("AccuracyService.review needs an audit repository")
        run = await self._r.runs.get_run(sample_id)
        if run is None or await self._hidden(run):
            raise NotFoundError(
                copy.SHADOW["sample_not_found"], details={"code": "accuracy_sample_not_found"}
            )
        match = await self._r.matches.for_run_for_update(run.id)
        if match is None:
            raise ConflictError(
                copy.SHADOW["sample_not_compared"],
                details={"code": "accuracy_sample_not_compared"},
            )
        prior_note, prior_at = match.review_note, match.reviewed_at
        match.review_note = note
        match.reviewed_at = clock.now()
        match.reviewed_by = self._ctx.actor_id
        await self._audit.record(
            self._ctx,
            action="shadow.sample_reviewed",
            subject_type="shadow_run",
            subject_id=run.id,
            summary=copy.SHADOW["sample_reviewed"],
            changes={
                "review_note": {"from": prior_note, "to": note},
                "reviewed_at": {
                    "from": prior_at.isoformat() if prior_at else None,
                    "to": match.reviewed_at.isoformat(),
                },
            },
        )
        return sample_read(run, match)

    async def _hidden(self, run: ShadowRun) -> bool:
        """Samples the reader may not see (supplier-cost documents) don't exist for them."""
        if self._cost_documents is None or run.subject_type != "document":
            return False
        return run.subject_id in await self._cost_documents.cost_bearing([run.subject_id])


def _masked(output: dict[str, Any]) -> dict[str, JsonValue]:
    """Bank details stay hidden in samples (ADR 0067): only that there was a value."""
    fields = output.get("fields")
    if not isinstance(fields, list):
        return output
    shown: list[JsonValue] = []
    for f in fields:
        if isinstance(f, dict) and f.get("sensitive"):
            shown.append({**f, "value": MASK if f.get("value") else None, "normalized": None})
        else:
            shown.append(f)
    return {**output, "fields": shown}


def sample_read(run: ShadowRun, match: ShadowMatch | None) -> ShadowSampleRead:
    return ShadowSampleRead(
        id=run.id,
        job=ShadowJob(run.job),
        created_at=run.created_at,
        subject_type=run.subject_type,
        subject_id=run.subject_id,
        action_type=run.action_type,
        recipient_class=run.recipient_class,
        output=_masked(dict(run.output)),
        confidence=run.confidence,
        model=run.model,
        prompt_version=run.prompt_version,
        status=ShadowRunStatus(run.status),
        observe_until=run.observe_until,
        match=_match_read(run, match) if match is not None else None,
        reviewed=match is not None and match.reviewed_at is not None,
        review_note=match.review_note if match is not None else None,
        reviewed_at=match.reviewed_at if match is not None else None,
        reviewed_by=match.reviewed_by if match is not None else None,
    )


def _match_read(run: ShadowRun, match: ShadowMatch) -> ShadowMatchRead:
    details: dict[str, JsonValue] = dict(match.details)
    return ShadowMatchRead(
        verdict=Verdict(match.verdict),
        verdict_label=copy.SHADOW_VERDICT_LABELS[match.verdict],
        critical_error=match.critical_error,
        field_scores=dict(match.field_scores),
        fields_scored=match.fields_scored,
        fields_matched=match.fields_matched,
        details=details,
        human_action_at=match.human_action_at,
        compared_at=run.compared_at or match.created_at,
    )


def job_param(value: str) -> ShadowJob:
    try:
        return ShadowJob(value)
    except ValueError:
        raise BadRequestError(
            copy.SHADOW["unknown_job"].format(job=value[:40]),
            details={"code": "accuracy_unknown_job", "jobs": [j.value for j in ShadowJob]},
        ) from None


__all__: Sequence[str] = ["AccuracyService", "job_param", "rate_read", "sample_read"]
