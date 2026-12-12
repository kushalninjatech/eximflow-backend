"""What the Windows Tally bridge calls (ADR 0115-0116): authenticate its key, register the
machine, lease work and record per-item results.

Authentication runs before any tenant is known: the key's public id finds its workspace through a
SECURITY DEFINER lookup that returns a tenant id only; the token's hash is then compared inside
that workspace's own transaction (RLS on). A revoked key, a key past its rotation overlap and a key
of another workspace all look the same from outside: 401.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.core import bridge_keys, clock, copy
from app.core.constants import ActorType, AuditAction
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    UnauthorizedError,
    UnprocessableError,
)
from app.core.logging import get_logger
from app.core.platform_ops_constants import PlatformHold
from app.core.tally_constants import (
    MASTERS_REFRESH_HOURS,
    BridgeKeyStatus,
    ItemOutcome,
    JobStatus,
    SyncKind,
    TallySyncStatus,
    TallyTimer,
)
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, system_session, tenant_session
from app.models.tally import TallyBridge, TallyJob, TallySettings, TallySyncItem
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.identity import TenantRepository
from app.repositories.reliability import TimerRepository
from app.repositories.tally import TallyBridgeKeyRepository, TallyRepositories
from app.repositories.tally_parking import ParkedResultRepository
from app.schemas.tally import (
    BridgeItem,
    BridgeRegister,
    BridgeRegistered,
    ItemStatus,
    JobResult,
    JobResultRead,
    LeasedJob,
    LeaseResponse,
)
from app.services.tally.engine import ResolvedError, TallySyncEngine, WaitForError
from app.services.tally.outcomes import lease_expired
from app.services.tally.vouchers import BuildProblemError
from app.services.workspace_hold_service import current_hold

log = get_logger("tally.bridge")

SUBJECT = "tally_bridge"
JOB_SUBJECT = "tally_job"
# Re-register at least this often for the bridge's company list to be fresh.
MASTERS_STALE = timedelta(hours=24)
# Candidates looked at per lease, per item leased (some wait for others or need a mapping).
CANDIDATE_FACTOR = 4
# A held workspace's bridge is told to come back late (ADR 0761); after release it asks again soon
# while parked results are still waiting for their timer.
HELD_POLL_S = 300
PARKED_WAIT_POLL_S = 10


@dataclass(frozen=True)
class BridgeIdentity:
    tenant_id: uuid.UUID
    key_row_id: uuid.UUID
    key_id: str
    bridge_id: uuid.UUID | None
    # tenants.platform_hold at authentication (ADR 0704, 0761).
    hold: PlatformHold | None = None

    def context(self, request_id: str | None = None) -> TenantContext:
        return TenantContext(
            tenant_id=self.tenant_id, actor_type=ActorType.SYSTEM, request_id=request_id
        )


@dataclass(frozen=True)
class BridgeSettings:
    lease_s: int = 600
    max_items: int = 25
    poll_s: int = 30


# --- #675 tally read-back
def _masters_due(settings: TallySettings | None, now: datetime) -> bool:
    synced = settings.masters_synced_at if settings else None
    return synced is None or now - synced > timedelta(hours=MASTERS_REFRESH_HOURS)


# --- end #675


class BridgeAuthenticator:
    """Turns a bearer token into a workspace and key, in short transactions of its own."""

    def __init__(self, sessions: SessionMaker) -> None:
        self._sessions = sessions

    async def authenticate(self, token: str, *, ip: str | None) -> BridgeIdentity:
        parsed = bridge_keys.parse(token)
        if parsed is None:
            raise UnauthorizedError(copy.TALLY["key_unauthorized"])
        async with system_session(self._sessions) as s:
            tenant_id = await TallyBridgeKeyRepository(s).tenant_for_key(parsed.key_id)
        if tenant_id is None:
            raise UnauthorizedError(copy.TALLY["key_unauthorized"])
        ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
        now = clock.now()
        async with tenant_session(ctx, self._sessions) as s:
            keys = TallyBridgeKeyRepository(s)
            key = await keys.by_key_id(parsed.key_id)
            usable = (
                key is not None
                and key.status == BridgeKeyStatus.ACTIVE.value
                and (key.expires_at is None or key.expires_at > now)
                and bridge_keys.matches(parsed.token, key.secret_hash)
            )
            if not usable or key is None:
                raise UnauthorizedError(copy.TALLY["key_unauthorized"])
            await keys.touch(key, now=now, ip=ip)
            tenant = await TenantRepository(s).get(tenant_id)
            hold = current_hold(tenant) if tenant is not None else None
            return BridgeIdentity(tenant_id, key.id, key.key_id, key.bridge_id, hold=hold)


def result_digest(result: JobResult) -> str:
    body = json.dumps(result.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()


class TallyBridgeService:
    def __init__(
        self,
        ctx: TenantContext,
        identity: BridgeIdentity,
        repos: TallyRepositories,
        audit: AuditRepository,
        events: EventRepository,
        *,
        settings: BridgeSettings,
        ip: str | None = None,
    ) -> None:
        self._ctx = ctx
        self._id = identity
        self._r = repos
        self._audit = audit
        self._events = events
        self._settings = settings
        self._ip = ip
        self._engine = TallySyncEngine(ctx, repos)

    # ============================================================ register

    async def register(self, data: BridgeRegister) -> BridgeRegistered:
        now = clock.now()
        bridge = await self._r.bridges.by_machine(data.machine_name, lock=True)
        companies = sorted(dict.fromkeys(data.companies))
        changed = bridge is None
        if bridge is None:
            bridge = await self._r.bridges.add(
                TallyBridge(
                    tenant_id=self._ctx.tenant_id,
                    machine_name=data.machine_name,
                    bridge_version=data.bridge_version,
                    tally_version=data.tally_version,
                    companies=companies,
                    registered_at=now,
                    last_seen_at=now,
                    last_ip=self._ip,
                )
            )
        else:
            changed = (bridge.bridge_version, bridge.tally_version, list(bridge.companies)) != (
                data.bridge_version,
                data.tally_version,
                companies,
            )
            bridge.bridge_version = data.bridge_version
            bridge.tally_version = data.tally_version
            bridge.companies = companies
            bridge.registered_at = now
            bridge.last_seen_at = now
            bridge.last_ip = self._ip
        key = await self._r.keys.get_one(self._id.key_row_id, lock=True)
        if key is not None and key.bridge_id != bridge.id:
            key.bridge_id = bridge.id
            changed = True
        await self._r.bridges.flush()
        if changed:
            summary = copy.TALLY["bridge_registered"].format(machine=data.machine_name)
            await self._audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=SUBJECT,
                subject_id=bridge.id,
                summary=summary,
                changes={
                    "bridge_version": data.bridge_version,
                    "tally_version": data.tally_version,
                    "companies": companies,
                    "key": f"eftb_{self._id.key_id}",
                },
            )
            await self._events.append(
                self._ctx,
                type="tally.bridge_registered",
                subject_type=SUBJECT,
                subject_id=bridge.id,
                payload={"machine_name": data.machine_name, "companies": companies},
            )
        settings = await self._r.settings.current()
        enabled = bool(settings and settings.enabled and settings.company_name)
        synced = settings.masters_synced_at if settings else None
        # Tally's names are read as soon as a bridge is there, so ledgers can be mapped before
        # sync is turned on; then once a day.
        if synced is None or now - synced > MASTERS_STALE:
            await self._engine.ensure_export()
        return BridgeRegistered(
            bridge_id=bridge.id,
            machine_name=bridge.machine_name,
            company=settings.company_name if settings else None,
            sync_enabled=enabled,
            poll_after_s=self._settings.poll_s,
        )

    async def _bridge(self) -> TallyBridge:
        """The machine the key registered; a key must register before it leases."""
        key = await self._r.keys.get_one(self._id.key_row_id)
        bridge_id = key.bridge_id if key else None
        bridge = await self._r.bridges.get(bridge_id) if bridge_id else None
        if bridge is None:
            raise ConflictError(
                copy.TALLY["bridge_not_registered"], details={"code": "bridge_not_registered"}
            )
        await self._r.bridges.seen(bridge.id, now=clock.now(), ip=self._ip)
        return bridge

    # ============================================================ lease

    async def expire_leases(self) -> int:
        """Leases that ran out go back to the queue (or fail after every attempt)."""
        now = clock.now()
        count = 0
        for job in await self._r.jobs.expired(now):
            for item in await self._r.items.for_job(job.id, lock=True):
                if item.status != TallySyncStatus.LEASED.value:
                    continue
                step = lease_expired(item.attempts, now)
                item.status = step.status.value
                item.error_code = step.error_code
                item.error_message = step.error_message
                if step.next_attempt_at is not None:
                    item.next_attempt_at = step.next_attempt_at
                count += 1
            job.status = JobStatus.EXPIRED.value
        await self._r.items.flush()
        return count

    async def lease(self, limit: int | None = None) -> LeaseResponse:
        """Work for the bridge. While sync is off only name exports are handed out, so the
        mapping screen can offer Tally's ledgers before anything is posted."""
        bridge = await self._bridge()
        if self._id.hold is not None:
            return LeaseResponse(jobs=[], poll_after_s=HELD_POLL_S)
        # A result parked while held may not be applied yet: leasing now could post it twice.
        # Only a pending timer blocks: a dead-lettered (status `parked`) one re-enables leasing.
        if await ParkedResultRepository(self._r.jobs.db).any_pending():
            return LeaseResponse(jobs=[], poll_after_s=PARKED_WAIT_POLL_S)
        mapping = await self._engine.mapping()
        settings = await self._r.settings.current()
        company = settings.company_name if settings and settings.company_name else None
        await self.expire_leases()
        # --- #675 tally read-back: names are re-read once a day while sync is on (an open export
        # is reused, so asking on every poll is harmless). Before `now` is taken, so the export
        # just queued is already due when candidates are claimed.
        if mapping is not None and await self._export_due(settings):
            await self._engine.ensure_export()
        # --- end #675
        now = clock.now()
        size = min(limit or self._settings.max_items, self._settings.max_items)
        kinds = None if mapping is not None else [SyncKind.EXPORT_MASTERS.value]
        candidates = await self._r.items.claim_candidates(
            now, limit=size * CANDIDATE_FACTOR, kinds=kinds
        )
        batch: dict[uuid.UUID, TallySyncItem] = {}
        built: list[BridgeItem] = []
        for item in candidates:
            if len(built) >= size:
                break
            try:
                bridge_item = await self._engine.build(item, batch, mapping)
            except WaitForError as wait:
                item.depends_on_id = wait.item.id
                continue
            except ResolvedError as resolved:
                item.status = resolved.status.value
                item.error_code = resolved.code
                item.error_message = resolved.message
                if resolved.status is TallySyncStatus.SUCCEEDED:
                    item.succeeded_at = now
                continue
            except BuildProblemError as problem:
                item.status = TallySyncStatus.NEEDS_ATTENTION.value
                item.error_code = problem.code
                item.error_message = problem.message[:500]
                continue
            batch[item.id] = item
            built.append(bridge_item)
        if not built:
            await self._r.items.flush()
            idle = self._settings.poll_s if mapping is not None else self._settings.poll_s * 2
            waiting = mapping is not None and await self._r.items.has_pending(now)
            return LeaseResponse(jobs=[], poll_after_s=10 if waiting else idle)
        expires = now + timedelta(seconds=self._settings.lease_s)
        job = await self._r.jobs.add(
            TallyJob(
                tenant_id=self._ctx.tenant_id,
                bridge_id=bridge.id,
                key_id=self._id.key_row_id,
                status=JobStatus.LEASED.value,
                company_name=company or "",
                leased_at=now,
                lease_expires_at=expires,
                item_count=len(built),
            )
        )
        for item in batch.values():
            item.status = TallySyncStatus.LEASED.value
            item.job_id = job.id
            item.attempts += 1
            item.last_attempt_at = now
            item.error_code = None
            item.error_message = None
        await self._r.items.flush()
        more = mapping is not None and await self._r.items.has_pending(now)
        return LeaseResponse(
            jobs=[
                LeasedJob(
                    id=job.id,
                    company=company,
                    lease_expires_at=expires,
                    items=built,
                )
            ],
            poll_after_s=1 if more else self._settings.poll_s,
        )

    # ============================================================ results

    async def _park(self, job: TallyJob, result: JobResult, digest: str) -> JobResultRead:
        """Hold the result until the workspace is released (ADR 0761): a timer due now, which the
        scheduler's claim skips while the hold lasts. Nothing else is written."""
        dedupe_key = f"{TallyTimer.PARKED_RESULT.value}:{job.id}"
        db = self._r.jobs.db
        parking = ParkedResultRepository(db)
        existing = await parking.pending_for_job(job.id)
        if existing is not None:
            if existing.payload.get("digest") != digest:
                raise ConflictError(
                    copy.TALLY["job_already_reported"], details={"code": "job_already_reported"}
                )
        else:
            payload = {
                "key_row_id": str(self._id.key_row_id),
                "key_id": self._id.key_id,
                "bridge_id": str(self._id.bridge_id),
                "digest": digest,
                "result": result.model_dump(mode="json"),
            }
            due_at = clock.now()
            # An earlier parked result may have been dropped as stale (timer fired): a new hold
            # brings that timer back instead of silently keeping the old, finished one.
            if not await parking.rearm_finished(job.id, due_at=due_at, payload=payload):
                await TimerRepository(db).schedule(
                    tenant_id=self._ctx.tenant_id,
                    kind=TallyTimer.PARKED_RESULT.value,
                    subject_type=JOB_SUBJECT,
                    subject_id=job.id,
                    due_at=due_at,
                    payload=payload,
                    dedupe_key=dedupe_key,
                )
        return JobResultRead(
            job_id=job.id,
            items=[ItemStatus(id=r.id, status=TallySyncStatus.LEASED) for r in result.items],
            released=[],
            parked=True,
        )

    # --- #675 tally read-back
    async def _export_due(self, settings: TallySettings | None) -> bool:
        """Due when the last export is older than a day AND none was queued within that day,
        whatever became of it: a rejected or unanswered export waits out the window instead of
        being asked for again on every poll."""
        now = clock.now()
        if not _masters_due(settings, now):
            return False
        since = now - timedelta(hours=MASTERS_REFRESH_HOURS)
        return not await self._r.master_store.export_requested_since(since)

    async def _record_readback(self) -> None:
        """Audit rows and events for what a names export changed (renames, matches, new reviews)."""
        for change in self._engine.readback_changes:
            await self._audit.record(
                self._ctx,
                action=change.audit_action,
                subject_type=change.subject_type,
                subject_id=change.subject_id,
                summary=change.summary,
                changes=change.changes,
            )
            await self._events.append(
                self._ctx,
                type=change.event,
                subject_type=change.subject_type,
                subject_id=change.subject_id,
                payload=change.payload,
            )
        self._engine.readback_changes.clear()

    # --- end #675

    async def report(self, job_id: uuid.UUID, result: JobResult) -> JobResultRead:
        job = await self._r.jobs.get_one(job_id, lock=True)
        if job is None or job.bridge_id != self._id.bridge_id:
            raise NotFoundError(copy.TALLY["job_not_found"])
        digest = result_digest(result)
        if job.status == JobStatus.COMPLETED.value:
            if job.result_digest == digest and job.result_summary is not None:
                return JobResultRead.model_validate(job.result_summary)
            raise ConflictError(
                copy.TALLY["job_already_reported"], details={"code": "job_already_reported"}
            )
        if self._id.hold is not None:
            return await self._park(job, result, digest)
        items = {i.id: i for i in await self._r.items.for_job(job.id, lock=True)}
        for r in result.items:
            item = items.get(r.id)
            if item is None and job.status == JobStatus.EXPIRED.value:
                # A late answer for a lease that ran out: the item may be with another job now.
                item = await self._r.items.get_one(r.id, lock=True)
                if item is not None:
                    items[item.id] = item
            if item is None:
                raise UnprocessableError(
                    copy.TALLY["item_not_in_job"].format(id=r.id),
                    details={"code": "item_not_in_job", "item_id": str(r.id)},
                )
            export = item.kind == SyncKind.EXPORT_MASTERS.value
            if (r.outcome is ItemOutcome.EXPORTED) != export and r.outcome in (
                ItemOutcome.EXPORTED,
                ItemOutcome.CREATED,
                ItemOutcome.ALTERED,
                ItemOutcome.CANCELLED,
            ):
                raise UnprocessableError(
                    copy.TALLY["outcome_mismatch"].format(id=r.id, outcome=r.outcome.value),
                    details={"code": "outcome_mismatch", "item_id": str(r.id)},
                )
            if r.outcome is ItemOutcome.EXPORTED and r.masters is None:
                raise UnprocessableError(
                    copy.TALLY["masters_missing"].format(id=r.id),
                    details={"code": "masters_missing", "item_id": str(r.id)},
                )
        now = clock.now()
        statuses: list[ItemStatus] = []
        done = failed = 0
        reported = {r.id for r in result.items}
        for r in result.items:
            item = items[r.id]
            # Only the job that holds the item may settle it (an expired job's late answer still
            # counts until the item was leased again).
            if item.job_id == job.id and item.status in (
                TallySyncStatus.LEASED.value,
                TallySyncStatus.PENDING.value,
            ):
                await self._engine.apply_result(item, r, now=now)
            if item.status == TallySyncStatus.SUCCEEDED.value:
                done += 1
            elif item.status != TallySyncStatus.PENDING.value:
                failed += 1
            statuses.append(ItemStatus(id=item.id, status=TallySyncStatus(item.status)))
        await self._record_readback()
        released: list[uuid.UUID] = []
        for item in items.values():
            mine = item.job_id == job.id
            if mine and item.id not in reported and item.status == TallySyncStatus.LEASED.value:
                item.status = TallySyncStatus.PENDING.value
                item.next_attempt_at = now
                released.append(item.id)
        summary = JobResultRead(job_id=job.id, items=statuses, released=released)
        job.status = JobStatus.COMPLETED.value
        job.completed_at = now
        job.result_digest = digest
        job.result_summary = summary.model_dump(mode="json")
        await self._r.jobs.flush()
        await self._r.bridges.seen(job.bridge_id, now=now, ip=self._ip)
        text = copy.TALLY["job_reported"].format(done=done, failed=failed)
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=JOB_SUBJECT,
            subject_id=job.id,
            summary=text,
            changes={"done": done, "failed": failed, "released": len(released)},
        )
        await self._events.append(
            self._ctx,
            type="tally.job_reported",
            subject_type=JOB_SUBJECT,
            subject_id=job.id,
            payload={"done": done, "failed": failed, "released": len(released)},
        )
        log.info(
            "tally_job_reported",
            job_id=str(job.id),
            done=done,
            failed=failed,
            released=len(released),
        )
        return summary
