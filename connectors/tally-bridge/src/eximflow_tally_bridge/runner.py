"""The run loop: lease → carry out each item against Tally, in order → report the outcomes.

Outcomes (the result contract, docs/plans/C7-tally.md):

| outcome | meaning |
|---|---|
| created / altered / cancelled / exported | Tally did it (`tally_id` = its master id when given) |
| rejected | Tally refused it (`line_errors`, `message`), or the bridge refused to send it |
| unreachable | it never reached Tally; EximFlow retries it later |
| in_doubt | it may have reached Tally but no answer came back; a person checks Tally |

Items are processed one at a time in the order EximFlow sent them (a party ledger before its
vouchers). A voucher is still sent when its ledger was refused in the same job: Tally's answer says
what's missing, and that's what the person needs to read.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from eximflow_tally_bridge.api import (
    ApiError,
    ApiRejectedError,
    AuthRejectedError,
    EximFlowApi,
    RateLimitedError,
)
from eximflow_tally_bridge.backoff import Backoff
from eximflow_tally_bridge.config import BridgeConfig
from eximflow_tally_bridge.joblog import JobLog, LogEntry
from eximflow_tally_bridge.jobs import (
    CancelVoucher,
    Job,
    JobItem,
    Ledger,
    MastersExport,
    Voucher,
)
from eximflow_tally_bridge.tally import (
    TallyClient,
    TallyError,
    TallyInDoubtError,
    TallyUnreachableError,
)
from eximflow_tally_bridge.xml_build import (
    UnbalancedVoucherError,
    cancel_request,
    companies_request,
    export_request,
    ledger_request,
    voucher_request,
)
from eximflow_tally_bridge.xml_parse import (
    TallyResponseError,
    classify,
    parse_collection,
    parse_import_response,
)

log = logging.getLogger("eximflow_tally_bridge.runner")

REGISTER_EVERY = timedelta(hours=6)
PRUNE_EVERY = timedelta(days=1)
AUTH_PAUSE_S = 900.0


def _utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class ItemOutcome:
    id: str
    outcome: str
    tally_id: str | None = None
    counters: dict[str, int] | None = None
    line_errors: tuple[str, ...] = ()
    message: str | None = None
    masters: dict[str, list[dict[str, str | None]]] | None = None

    def to_json(self) -> dict[str, Any]:
        """The result item; empty fields are left out."""
        out: dict[str, Any] = {"id": self.id, "outcome": self.outcome}
        if self.tally_id:
            out["tally_id"] = self.tally_id
        if self.counters is not None:
            out["counters"] = dict(self.counters)
        if self.line_errors:
            out["line_errors"] = list(self.line_errors)
        if self.message:
            out["message"] = self.message
        if self.masters is not None:
            out["masters"] = self.masters
        return out


@dataclass
class CycleReport:
    jobs: int = 0
    items: int = 0
    reported: int = 0
    outcomes: Counter[str] = field(default_factory=Counter)
    poll_after_s: float | None = None


class Bridge:
    def __init__(
        self,
        config: BridgeConfig,
        *,
        api: EximFlowApi,
        tally: TallyClient,
        job_log: JobLog,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._config = config
        self._api = api
        self._tally = tally
        self._log = job_log
        self._clock = clock
        self._registered_at: datetime | None = None
        self._pruned_at: datetime | None = None
        self._stop: asyncio.Event | None = None

    @classmethod
    def from_config(cls, config: BridgeConfig) -> Bridge:
        return cls(
            config,
            api=EximFlowApi(
                config.api_url,
                config.api_key,
                timeout_s=config.http_timeout_s,
                max_backoff_s=config.max_backoff_s,
            ),
            tally=TallyClient(
                config.tally_url,
                encoding=config.tally_encoding,
                timeout_s=config.tally_timeout_s,
            ),
            job_log=JobLog(config.job_log_path),
        )

    async def aclose(self) -> None:
        await self._api.aclose()
        await self._tally.aclose()
        self._log.close()

    # ------------------------------------------------------------ register

    async def companies(self) -> list[str]:
        """The companies to report: the configured ones, else the ones open in Tally."""
        if self._config.companies:
            return list(self._config.companies)
        try:
            raw = await self._tally.post(companies_request())
            return [m.name for m in parse_collection(raw)][:50]
        except (TallyError, TallyResponseError) as exc:
            log.warning("tally_companies_unavailable reason=%s", exc)
            return []

    async def register(self) -> None:
        await self._api.register(
            machine_name=self._config.machine_name,
            tally_version=self._config.tally_version,
            companies=await self.companies(),
        )
        self._registered_at = self._clock()
        log.info("registered machine=%s", self._config.machine_name)

    # ------------------------------------------------------------ one cycle

    async def run_once(self) -> CycleReport:
        """Register when due, lease once, carry out and report every leased job."""
        now = self._clock()
        if self._registered_at is None or now - self._registered_at >= REGISTER_EVERY:
            await self.register()
        self._maybe_prune(now)
        lease = await self._api.lease(self._config.lease_limit)
        report = CycleReport(jobs=len(lease.jobs), poll_after_s=lease.poll_after_s)
        if lease.skipped:
            log.warning("lease_jobs_unreadable count=%d", lease.skipped)
        for job in lease.jobs:
            outcomes = await self.process_job(job)
            if not outcomes:
                continue
            report.items += len(outcomes)
            report.outcomes.update(o.outcome for o in outcomes)
            try:
                await self._api.report(job.id, {"items": [o.to_json() for o in outcomes]})
                report.reported += 1
            except ApiRejectedError as exc:
                # The job is no longer ours (lease expired and re-leased, or already reported
                # differently). The job log answers the item when it comes back.
                log.warning("report_refused job=%s status=%d code=%s", job.id, exc.status, exc.code)
            log.info(
                "job_done job=%s items=%d outcomes=%s",
                job.id,
                len(outcomes),
                dict(Counter(o.outcome for o in outcomes)),
            )
        return report

    async def process_job(self, job: Job) -> list[ItemOutcome]:
        """Carry out the items in order. When the service is stopping, the items not started yet
        are left out of the report; EximFlow leases them again once the lease runs out."""
        outcomes: list[ItemOutcome] = []
        for item in job.items:
            if self._stop is not None and self._stop.is_set():
                log.info(
                    "stopping job=%s done=%d left=%d",
                    job.id,
                    len(outcomes),
                    len(job.items) - len(outcomes),
                )
                break
            outcomes.append(await self._process(job, item))
        return outcomes

    async def _process(self, job: Job, item: JobItem) -> ItemOutcome:
        if item.problem is not None or item.body is None:
            outcome = ItemOutcome(item.id, "rejected", message=item.problem or "Unreadable item.")
            self._finish(job, item, outcome)
            return outcome
        if isinstance(item.body, MastersExport):
            return await self._export(job, item, item.body)
        prior = self._log.lookup(item.id)
        if prior is not None and prior.succeeded:
            log.info("item_already_done item=%s outcome=%s", item.id, prior.outcome)
            return _from_log(prior)
        if prior is not None and prior.state == "sending":
            outcome = ItemOutcome(
                item.id,
                "in_doubt",
                message=(
                    "The bridge stopped after sending this to Tally and before hearing back. "
                    "Check Tally before retrying."
                ),
            )
            self._finish(job, item, outcome, generation=prior.generation)
            return outcome
        if (
            prior is not None
            and prior.outcome == "in_doubt"
            and item.generation <= prior.generation
        ):
            # Reported in doubt before; only a person's Retry (a higher generation) re-sends it.
            return _from_log(prior)
        try:
            xml = _request_for(item.body, job.company)
        except UnbalancedVoucherError as exc:
            outcome = ItemOutcome(item.id, "rejected", message=f"Not sent: {exc}.")
            self._finish(job, item, outcome)
            return outcome
        self._log.begin(item.id, job.id, item.op, generation=item.generation)
        outcome = await self._send(item, xml)
        self._finish(job, item, outcome)
        return outcome

    async def _send(self, item: JobItem, xml: str) -> ItemOutcome:
        try:
            raw = await self._tally.post(xml)
        except TallyUnreachableError as exc:
            return ItemOutcome(item.id, "unreachable", message=str(exc))
        except TallyInDoubtError as exc:
            return ItemOutcome(item.id, "in_doubt", message=f"{exc} Check Tally before retrying.")
        try:
            result = parse_import_response(raw)
        except TallyResponseError as exc:
            return ItemOutcome(item.id, "in_doubt", message=f"{exc} Check Tally before retrying.")
        verdict = classify(result, item.op)
        return ItemOutcome(
            item.id,
            verdict.outcome,
            tally_id=verdict.tally_id,
            counters=result.counters(),
            line_errors=verdict.line_errors,
            message=verdict.message,
        )

    async def _export(self, job: Job, item: JobItem, export: MastersExport) -> ItemOutcome:
        """Read-only: any failure is `unreachable` (safe to repeat)."""
        masters: dict[str, list[dict[str, str | None]]] = {}
        for kind in export.kinds:
            try:
                raw = await self._tally.post(export_request(kind, job.company))
                names = parse_collection(raw)
            except (TallyError, TallyResponseError) as exc:
                outcome = ItemOutcome(item.id, "unreachable", message=str(exc))
                self._finish(job, item, outcome)
                return outcome
            masters[kind.value] = [
                {"name": n.name, "parent": n.parent, **({"guid": n.guid} if n.guid else {})}
                for n in names
            ]
        outcome = ItemOutcome(item.id, "exported", masters=masters)
        self._finish(job, item, outcome)
        return outcome

    def _finish(
        self, job: Job, item: JobItem, outcome: ItemOutcome, *, generation: int | None = None
    ) -> None:
        self._log.finish(
            item.id,
            job_id=job.id,
            op=item.op or "unknown",
            outcome=outcome.outcome,
            generation=item.generation if generation is None else generation,
            tally_id=outcome.tally_id,
            counters=outcome.counters,
            message=outcome.message,
        )

    def _maybe_prune(self, now: datetime) -> None:
        if self._pruned_at is not None and now - self._pruned_at < PRUNE_EVERY:
            return
        removed = self._log.prune(now - timedelta(days=self._config.job_log_retention_days))
        self._pruned_at = now
        if removed:
            log.info("job_log_pruned items=%d", removed)

    # ------------------------------------------------------------ forever

    async def run_forever(self, stop: asyncio.Event, *, backoff: Backoff | None = None) -> None:
        """Poll until `stop` is set. Work is fetched again at once while there is some; otherwise
        the server's `poll_after_s` (or the configured interval) is waited. Errors back off."""
        backoff = backoff or Backoff(
            base_s=min(self._config.poll_interval_s, 30.0), cap_s=self._config.max_backoff_s
        )
        self._stop = stop
        while not stop.is_set():
            delay: float
            try:
                report = await self.run_once()
            except AuthRejectedError:
                self._registered_at = None
                delay = max(AUTH_PAUSE_S, self._config.poll_interval_s)
            except RateLimitedError as exc:
                delay = exc.retry_after_s
            except ApiError as exc:
                delay = backoff.next_delay()
                log.warning("cycle_failed reason=%s retry_in_s=%.0f", exc, delay)
            except Exception:  # the service must keep running; logged without data
                delay = backoff.next_delay()
                log.exception("cycle_crashed retry_in_s=%.0f", delay)
            else:
                backoff.reset()
                # More work may be waiting: ask again at once; else wait the server's hint.
                delay = 0.0 if report.jobs else report.poll_after_s or self._config.poll_interval_s
            if delay > 0:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=delay)


def _request_for(body: Ledger | Voucher | CancelVoucher, company: str | None) -> str:
    if isinstance(body, Ledger):
        return ledger_request(body, company)
    if isinstance(body, Voucher):
        return voucher_request(body, company)
    return cancel_request(body, company)


def _from_log(entry: LogEntry) -> ItemOutcome:
    return ItemOutcome(
        entry.item_id,
        entry.outcome or "in_doubt",
        tally_id=entry.tally_id,
        counters=entry.counters or None,
        message=entry.message,
    )


__all__ = ["Bridge", "CycleReport", "ItemOutcome"]
