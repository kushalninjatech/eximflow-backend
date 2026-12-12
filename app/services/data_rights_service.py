"""Tenant data rights (ADR 0068, BUILD_PROMPT §12, M12): export the whole workspace, and delete it
on a schedule that respects statutory record retention.

Request side (`DataRightsService`, owner only, in the request transaction): create the request,
audit it, enqueue the export or schedule the deletion. Worker side (`DataRightsJobs`, short tenant
transactions): build the export archive, purge the workspace, purge retained documents when their
retention ends, expire export archives. Every step is idempotent: a task delivered twice re-checks
the request's status first.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import tempfile
import uuid
import zipfile
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Protocol

from app.clients.queue.base import TaskQueue
from app.clients.storage.base import ObjectStorage
from app.core import clock, copy
from app.core.config import Settings
from app.core.constants import DataRequestKind, DataRequestStatus, TaskQueueName, TradeDirection
from app.core.data_rights_constants import (
    DATA_RIGHTS_TASK,
    EXPORT_FORMAT_VERSION,
    EXPORT_PREFIX,
    SUBJECT_TYPE,
    DataRightsPhase,
    DataRightsTimer,
)
from app.core.document_constants import DocumentCategory
from app.core.exceptions import ConflictError, NotFoundError, ValidationFailedError
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.models.data_rights import TenantDataRequest
from app.models.tenant import Tenant
from app.packs.registry import get_pack, record_retention
from app.repositories.data_rights import DataRightsRepositories, DataRightsScope
from app.repositories.owner_channel import UserChannelRepository  # --- #124
from app.repositories.retention import (
    DeclarationDates,
    RetentionRepository,
    RetentionSummaryRow,
    StoredRetention,
)
from app.schemas.data_rights import DataRequestRead, RetentionSummaryItem, WorkspaceDeleteRequest
from app.services.retention import RecordDates, decide, latest, retained_types

log = get_logger("data_rights")

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True)
class DataRightsSettings:
    delete_grace: timedelta
    export_ttl: timedelta  # how long an archive is kept
    download_url_ttl: timedelta


def data_rights_settings(settings: Settings) -> DataRightsSettings:
    return DataRightsSettings(
        delete_grace=timedelta(days=settings.workspace_delete_grace_days),
        export_ttl=timedelta(days=settings.data_export_retention_days),
        download_url_ttl=timedelta(seconds=settings.data_export_url_ttl_s),
    )


class VectorCleaner(Protocol):
    async def delete_tenant(self, ctx: TenantContext) -> None: ...


def _read(row: TenantDataRequest, **extra: Any) -> DataRequestRead:
    return DataRequestRead.model_validate(row).model_copy(update=extra)


# ---------------------------------------------------------------- request side


class DataRightsService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: DataRightsRepositories,
        queue: TaskQueue,
        storage: ObjectStorage,
        settings: DataRightsSettings,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._queue = queue
        self._storage = storage
        self._settings = settings

    async def list(self) -> list[DataRequestRead]:
        return [_read(r) for r in await self._r.requests.list_recent()]

    async def get(self, request_id: uuid.UUID) -> DataRequestRead:
        row = await self._r.requests.get(request_id)
        if row is None:
            raise NotFoundError(copy.DATA_RIGHTS["request_not_found"])
        extra: dict[str, Any] = {}
        if (
            row.kind == DataRequestKind.EXPORT
            and row.status == DataRequestStatus.READY
            and row.storage_key
        ):
            if row.expires_at is not None and row.expires_at <= clock.now():
                raise ConflictError(copy.DATA_RIGHTS["export_expired"])
            day = (row.finished_at or row.created_at).date().isoformat()
            extra["download_url"] = await self._storage.signed_url(
                self._ctx,
                row.storage_key,
                self._settings.download_url_ttl,
                download_name=f"eximflow-export-{day}.zip",
            )
        if row.kind == DataRequestKind.DELETE:
            extra["retention_basis"] = await self._retention_basis()
            extra["retention_summary"] = await self._retention_summary()
        return _read(row, **extra)

    async def request_export(self) -> DataRequestRead:
        if await self._r.requests.active(DataRequestKind.EXPORT) is not None:
            raise ConflictError(copy.DATA_RIGHTS["export_running"])
        row = await self._r.requests.add(
            TenantDataRequest(
                tenant_id=self._ctx.tenant_id,
                kind=DataRequestKind.EXPORT.value,
                status=DataRequestStatus.QUEUED.value,
                requested_by=self._ctx.actor_id,
                summary={},
            )
        )
        await self._r.audit.record(
            self._ctx,
            action="workspace.export_requested",
            subject_type=SUBJECT_TYPE,
            subject_id=row.id,
            summary="Workspace export requested",
        )
        await self._r.events.append(
            self._ctx,
            type="workspace.export_requested",
            subject_type=SUBJECT_TYPE,
            subject_id=row.id,
        )
        await self._r.flush()
        await self._queue.enqueue(
            DATA_RIGHTS_TASK,
            self._ctx,
            {"request_id": str(row.id), "phase": DataRightsPhase.EXPORT.value},
            queue=TaskQueueName.DEFAULT,
        )
        return _read(row)

    async def request_delete(self, body: WorkspaceDeleteRequest) -> DataRequestRead:
        tenant = await self._r.tenant(self._ctx.tenant_id)
        if tenant is None:  # pragma: no cover - the caller is authenticated into it
            raise NotFoundError(copy.DATA_RIGHTS["request_not_found"])
        if body.confirm_name != tenant.name:
            raise ValidationFailedError(
                copy.DATA_RIGHTS["confirmation_mismatch"],
                details={"code": "confirmation_mismatch"},
            )
        return await self._schedule_delete(tenant)

    async def schedule_delete_by_platform(self, reason: str) -> DataRequestRead:
        """Schedule the workspace's deletion on EximFlow's behalf (a declined sign-up, #713):
        the same request, retention decision and purge timer as `request_delete`, without the
        name confirmation and with no member as the requester. `reason` is the operator's and
        stays out of the workspace's audit and events."""
        del reason  # internal: the caller records it in `ops_audit`
        tenant = await self._r.tenant(self._ctx.tenant_id)
        if tenant is None:  # pragma: no cover - the caller found the workspace first
            raise NotFoundError(copy.DATA_RIGHTS["request_not_found"])
        return await self._schedule_delete(tenant)

    async def _schedule_delete(self, tenant: Tenant) -> DataRequestRead:
        if await self._r.requests.active(DataRequestKind.DELETE) is not None:
            raise ConflictError(copy.DATA_RIGHTS["delete_already_scheduled"])
        due = clock.now() + self._settings.delete_grace
        row = await self._r.requests.add(
            TenantDataRequest(
                tenant_id=self._ctx.tenant_id,
                kind=DataRequestKind.DELETE.value,
                status=DataRequestStatus.SCHEDULED.value,
                requested_by=self._ctx.actor_id,
                scheduled_for=due,
                summary={},
            )
        )
        await self._r.timers.schedule(
            tenant_id=self._ctx.tenant_id,
            kind=DataRightsTimer.PURGE.value,
            subject_type=SUBJECT_TYPE,
            subject_id=row.id,
            due_at=due,
            dedupe_key=f"{DataRightsTimer.PURGE.value}:{row.id}",
        )
        # Each statutory document's retention is decided now and stored, so the purge doesn't
        # recompute it against pack data changed in the meantime (ADR 0282).
        await decide_retention(RetentionRepository(self._r.db), tenant, missing_only=False)
        await self._r.audit.record(
            self._ctx,
            action="workspace.delete_scheduled",
            subject_type=SUBJECT_TYPE,
            subject_id=row.id,
            summary=f"Workspace deletion scheduled for {due.date().isoformat()}",
        )
        await self._r.events.append(
            self._ctx,
            type="workspace.delete_scheduled",
            subject_type=SUBJECT_TYPE,
            subject_id=row.id,
            payload={"scheduled_for": due.isoformat()},
        )
        await self._r.flush()
        return _read(
            row,
            retention_basis=await self._retention_basis(),
            retention_summary=await self._retention_summary(),
        )

    async def current_delete(self) -> DataRequestRead:
        """The workspace's open deletion request (scheduled or running); 404 when there is none."""
        row = await self._r.requests.active(DataRequestKind.DELETE)
        if row is None:
            raise NotFoundError(copy.DATA_RIGHTS["delete_not_scheduled"])
        return _read(
            row,
            retention_basis=await self._retention_basis(),
            retention_summary=await self._retention_summary(),
        )

    async def cancel_delete(self) -> DataRequestRead:
        row = await self._r.requests.active(DataRequestKind.DELETE)
        if row is None:
            raise NotFoundError(copy.DATA_RIGHTS["delete_not_scheduled"])
        if row.status != DataRequestStatus.SCHEDULED:
            raise ConflictError(copy.DATA_RIGHTS["nothing_to_cancel"])
        row.status = DataRequestStatus.CANCELLED.value
        row.finished_at = clock.now()
        await self._r.timers.cancel_for_subject(SUBJECT_TYPE, row.id)
        await RetentionRepository(self._r.db).clear()  # a later request decides afresh
        await self._r.audit.record(
            self._ctx,
            action="workspace.delete_cancelled",
            subject_type=SUBJECT_TYPE,
            subject_id=row.id,
            summary="Workspace deletion cancelled",
        )
        await self._r.events.append(
            self._ctx,
            type="workspace.delete_cancelled",
            subject_type=SUBJECT_TYPE,
            subject_id=row.id,
        )
        await self._r.flush()
        return _read(row)

    async def _retention_basis(self) -> str:
        tenant = await self._r.tenant(self._ctx.tenant_id)
        return record_retention(tenant.country if tenant else None).basis

    async def _retention_summary(self) -> RetentionSummary:
        rows = await RetentionRepository(self._r.db).summary(clock.now().date())
        return retention_summary(rows)


# ---------------------------------------------------------------- worker side


def _safe_filename(name: str) -> str:
    cleaned = _SAFE_NAME.sub("_", name).strip("._") or "file"
    return cleaned[:120]


class DataRightsJobs:
    def __init__(
        self,
        scope: DataRightsScope,
        storage: ObjectStorage,
        vectors: VectorCleaner,
        settings: DataRightsSettings,
        *,
        today: Callable[[], date] = lambda: clock.now().date(),
    ) -> None:
        self._scope = scope
        self._storage = storage
        self._vectors = vectors
        self._settings = settings
        self._today = today

    async def run(self, ctx: TenantContext, request_id: uuid.UUID, phase: DataRightsPhase) -> str:
        match phase:
            case DataRightsPhase.EXPORT:
                return await self.export(ctx, request_id)
            case DataRightsPhase.PURGE:
                return await self.purge(ctx, request_id)
            case DataRightsPhase.RETENTION_PURGE:
                return await self.retention_purge(ctx, request_id)
            case DataRightsPhase.EXPIRE_EXPORT:
                return await self.expire_export(ctx, request_id)

    # ------------------------------------------------------------ export

    async def export(self, ctx: TenantContext, request_id: uuid.UUID) -> str:
        async with self._scope(ctx) as r:
            row = await r.requests.get_for_update(request_id)
            if row is None or row.kind != DataRequestKind.EXPORT:
                return "missing"
            if row.status not in (DataRequestStatus.QUEUED, DataRequestStatus.RUNNING):
                return row.status
            row.status = DataRequestStatus.RUNNING.value
            row.started_at = clock.now()
        try:
            key, size, digest, summary = await self._build_archive(ctx, request_id)
        except Exception as exc:
            log.error(
                "workspace_export_failed", request_id=str(request_id), error_type=type(exc).__name__
            )
            async with self._scope(ctx) as r:
                row = await r.requests.get_for_update(request_id)
                if row is not None:
                    row.status = DataRequestStatus.FAILED.value
                    row.error = type(exc).__name__
                    row.finished_at = clock.now()
            raise
        now = clock.now()
        expires = now + self._settings.export_ttl
        async with self._scope(ctx) as r:
            row = await r.requests.get_for_update(request_id)
            assert row is not None
            row.status = DataRequestStatus.READY.value
            row.storage_key, row.size_bytes, row.sha256 = key, size, digest
            row.summary, row.finished_at, row.expires_at = summary, now, expires
            await r.timers.schedule(
                tenant_id=ctx.tenant_id,
                kind=DataRightsTimer.EXPORT_EXPIRE.value,
                subject_type=SUBJECT_TYPE,
                subject_id=request_id,
                due_at=expires,
                dedupe_key=f"{DataRightsTimer.EXPORT_EXPIRE.value}:{request_id}",
            )
            await r.audit.record(
                ctx,
                action="workspace.export_ready",
                subject_type=SUBJECT_TYPE,
                subject_id=request_id,
                summary=f"Workspace export ready ({summary['rows']} records, "
                f"{summary['documents']} files)",
            )
            await r.events.append(
                ctx, type="workspace.export_ready", subject_type=SUBJECT_TYPE, subject_id=request_id
            )
        log.info("workspace_export_ready", request_id=str(request_id), size_bytes=size)
        return DataRequestStatus.READY.value

    async def _build_archive(
        self, ctx: TenantContext, request_id: uuid.UUID
    ) -> tuple[str, int, str, dict[str, Any]]:
        tables: dict[str, int] = {}
        missing: list[str] = []
        with tempfile.SpooledTemporaryFile(max_size=64 * 2**20) as spool:
            with zipfile.ZipFile(spool, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                async with self._scope(ctx) as r:
                    workspace = await r.export.workspace(ctx)
                    members = await r.export.members()
                    # Tables arrive one after another; a zip takes one open entry at a time.
                    handle: io.TextIOWrapper | None = None
                    current: str | None = None
                    try:
                        async for dump in r.export.tables(ctx):
                            if dump.table != current:
                                if handle is not None:
                                    handle.close()
                                raw = archive.open(
                                    f"tables/{dump.table}.jsonl", "w", force_zip64=True
                                )
                                handle = io.TextIOWrapper(raw, encoding="utf-8")
                                current = dump.table
                                tables[dump.table] = 0
                            assert handle is not None
                            for record in dump.rows:
                                handle.write(
                                    json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
                                )
                            tables[dump.table] += len(dump.rows)
                    finally:
                        if handle is not None:
                            handle.close()
                    documents = await r.export.documents()
                archive.writestr("workspace.json", json.dumps(workspace, indent=2, sort_keys=True))
                archive.writestr("members.json", json.dumps(members, indent=2, sort_keys=True))
                stored = 0
                for doc in documents:
                    try:
                        data = await self._storage.get(ctx, doc.storage_key)
                    except Exception:  # noqa: BLE001 - a missing file is listed, not fatal
                        missing.append(str(doc.id))
                        continue
                    archive.writestr(f"documents/{doc.id}/{_safe_filename(doc.filename)}", data)
                    stored += 1
                summary: dict[str, Any] = {
                    "format_version": EXPORT_FORMAT_VERSION,
                    "tables": tables,
                    "rows": sum(tables.values()),
                    "documents": stored,
                    "documents_missing": missing,
                }
                manifest = {
                    **summary,
                    "tenant_id": str(ctx.tenant_id),
                    "request_id": str(request_id),
                    "created_at": clock.now().isoformat(),
                    "notes": [
                        "tables/<table>.jsonl: one JSON object per row, columns as stored; ids and "
                        "timestamps are strings, money is a decimal string with its currency.",
                        "Bank details are exported decrypted (ADR 0067).",
                        "documents/<document id>/<file name>: the original files.",
                    ],
                }
                archive.writestr("manifest.json", json.dumps(manifest, indent=2, sort_keys=True))
            spool.seek(0)
            # TODO(verify): multipart upload through the storage port for very large workspaces.
            payload = spool.read()
        key = f"{EXPORT_PREFIX}{request_id}.zip"
        await self._storage.put(ctx, key, payload, "application/zip")
        return key, len(payload), hashlib.sha256(payload).hexdigest(), summary

    async def expire_export(self, ctx: TenantContext, request_id: uuid.UUID) -> str:
        async with self._scope(ctx) as r:
            row = await r.requests.get_for_update(request_id)
            if row is None or row.kind != DataRequestKind.EXPORT:
                return "missing"
            if row.status != DataRequestStatus.READY:
                return row.status
            key = row.storage_key
        if key:
            await self._storage.delete(ctx, [key])
        async with self._scope(ctx) as r:
            row = await r.requests.get_for_update(request_id)
            assert row is not None
            row.status = DataRequestStatus.EXPIRED.value
            row.storage_key = None
        return DataRequestStatus.EXPIRED.value

    # ------------------------------------------------------------ deletion

    async def purge(self, ctx: TenantContext, request_id: uuid.UUID) -> str:
        """Delete the workspace. Safe to run again: every step only removes what is left."""
        today = self._today()
        async with self._scope(ctx) as r:
            row = await r.requests.get_for_update(request_id)
            if row is None or row.kind != DataRequestKind.DELETE:
                return "missing"
            if row.status == DataRequestStatus.SCHEDULED:
                if row.scheduled_for is not None and row.scheduled_for > clock.now():
                    return "not_due"
            elif row.status != DataRequestStatus.RUNNING:
                return row.status
            row.status = DataRequestStatus.RUNNING.value
            row.started_at = row.started_at or clock.now()

        async with self._scope(ctx) as r:
            tenant = await r.tenant(ctx.tenant_id)
            rule = record_retention(tenant.country if tenant else None)
            await r.purge.allow_frozen_deletes(ctx)
            # Documents added since the request get their retention now (ADR 0282).
            retention = RetentionRepository(r.db)
            await decide_retention(retention, tenant, missing_only=True)
            retained = await retention.keep(today)
            deleted = await r.purge.delete_rows(ctx, keep_documents=[d.id for d in retained])
            await r.purge.tombstone_tenant(ctx)
            # --- #124 owner WhatsApp: no linked number keeps the purged workspace as its own.
            await UserChannelRepository(r.db).release_tenant(ctx.tenant_id)
            keep_keys = await r.purge.retained_keys()

        # Files and vectors after the rows: a crash here leaves the request RUNNING and the task
        # (or the runbook) runs again; deleting is idempotent.
        keys = await self._storage.list_keys(ctx)
        await self._storage.delete(ctx, [k for k in keys if k not in keep_keys])
        await self._vectors.delete_tenant(ctx)

        async with self._scope(ctx) as r:
            count, until = await r.purge.remaining_retained()
            row = await r.requests.get_for_update(request_id)
            assert row is not None
            row.summary = {
                "rows_deleted": sum(deleted.values()),
                "tables": deleted,
                "files_deleted": len(keys) - len(keep_keys & set(keys)),
                "documents_retained": count,
                "retained_until": until.isoformat() if until else None,
                "retention_basis": rule.basis,
            }
            row.finished_at = clock.now()
            if count:
                row.status = DataRequestStatus.RETAINING.value
                assert until is not None
                await r.timers.schedule(
                    tenant_id=ctx.tenant_id,
                    kind=DataRightsTimer.RETENTION_PURGE.value,
                    subject_type=SUBJECT_TYPE,
                    subject_id=request_id,
                    due_at=_retention_due(until),
                    dedupe_key=f"{DataRightsTimer.RETENTION_PURGE.value}:{request_id}",
                )
            else:
                row.status = DataRequestStatus.COMPLETED.value
        log.info(
            "workspace_deleted",
            request_id=str(request_id),
            rows_deleted=sum(deleted.values()),
            documents_retained=count,
        )
        return DataRequestStatus.RETAINING.value if count else DataRequestStatus.COMPLETED.value

    async def retention_purge(self, ctx: TenantContext, request_id: uuid.UUID) -> str:
        """Remove retained documents whose retention has ended; reschedule for the rest."""
        today = self._today()
        async with self._scope(ctx) as r:
            row = await r.requests.get(request_id)
            if row is None or row.status != DataRequestStatus.RETAINING:
                return row.status if row else "missing"
            retention = RetentionRepository(r.db)
            expired = await retention.expired(today)
            # A file is shared by every document with the same content: keep it while any
            # document using it is still retained.
            still_kept = await retention.kept_keys(today)
        if expired:
            keys = {d.storage_key for d in expired} - still_kept
            await self._storage.delete(ctx, sorted(keys))
        async with self._scope(ctx) as r:
            await r.purge.delete_documents([d.id for d in expired])
            count, until = await r.purge.remaining_retained()
            row = await r.requests.get_for_update(request_id)
            assert row is not None
            row.summary = {
                **row.summary,
                "documents_retained": count,
                "retained_until": until.isoformat() if until else None,
            }
            if count and until is not None:
                await r.timers.schedule(
                    tenant_id=ctx.tenant_id,
                    kind=DataRightsTimer.RETENTION_PURGE.value,
                    subject_type=SUBJECT_TYPE,
                    subject_id=request_id,
                    due_at=_retention_due(until),
                    dedupe_key=f"{DataRightsTimer.RETENTION_PURGE.value}:{request_id}",
                )
                return DataRequestStatus.RETAINING.value
            # Nothing is retained any more: clear what is left (the timers that got us here).
            await r.purge.allow_frozen_deletes(ctx)
            await r.purge.delete_rows(ctx, keep_documents=[])
            row.status = DataRequestStatus.COMPLETED.value
            row.finished_at = clock.now()
        return DataRequestStatus.COMPLETED.value


# --- #73 retention per record type (ADR 0282)


def _retention_due(until: date) -> datetime:
    """A document is kept through its `retain_until`; it goes the day after."""
    return datetime.combine(
        until + timedelta(days=1), datetime.min.time(), tzinfo=clock.now().tzinfo
    )


def _latest(days: Sequence[date | None]) -> date | None:
    held = [d for d in days if d is not None]
    return max(held) if held else None


def _direction(value: str | None) -> TradeDirection | None:
    return TradeDirection(value) if value in {d.value for d in TradeDirection} else None


async def decide_retention(
    repo: RetentionRepository, tenant: Tenant | None, *, missing_only: bool
) -> int:
    """Decides and stores the retention of every current statutory document (or only those
    without a decision). The packs are the legal entity's (its shipment's or order's, else the
    workspace's default entity's, else the workspace's country) and, for customs records, those
    of the countries of the shipment's customs declarations (any direction: the document may be
    either). Returns how many were decided."""
    records = await repo.records(missing_only=missing_only)
    if not records:
        return 0
    fallback = await repo.default_entity()
    if fallback is None:
        fallback = (tenant.country, tenant.fiscal_year_start_month) if tenant else ("", 1)
    shipments = sorted({r.shipment_id for r in records if r.shipment_id is not None})
    by_shipment: dict[uuid.UUID, list[DeclarationDates]] = defaultdict(list)
    for declaration in await repo.declarations(shipments):
        by_shipment[declaration.shipment_id].append(declaration)
    on_board = await repo.on_board_dates(shipments)
    decisions: list[StoredRetention] = []
    for record in records:
        direction = _direction(record.direction)
        declarations = by_shipment[record.shipment_id] if record.shipment_id else []
        own = [get_pack(record.entity_country or fallback[0])]
        customs = [get_pack(d.country) for d in declarations]
        if record.category != DocumentCategory.CUSTOMS:
            customs = []
        if record.document_type not in retained_types([*own, *customs]):
            continue
        exits = [d.exited_on for d in declarations if d.direction == TradeDirection.EXPORT]
        if direction is TradeDirection.EXPORT and record.shipment_id is not None:
            exits = exits or [on_board.get(record.shipment_id)]
        imports = [d.declared_on for d in declarations if d.direction == TradeDirection.IMPORT]
        facts = RecordDates(
            fiscal_year_start_month=record.fiscal_year_start_month or fallback[1],
            exported_on=_latest(exits),
            import_entry_on=_latest(imports),
            cleared_on=_latest([d.cleared_on for d in declarations]),
            declaration_accepted_on=_latest([d.declared_on for d in declarations]),
        )
        # The entity's own decision (its rule, else the default) is the floor: a declaration
        # country's rule can only keep a customs record longer, never shorter.
        decision = decide(record.document_type, direction, record.record_date, own, facts)
        if customs:
            decision = latest(
                decision,
                decide(
                    record.document_type, direction, record.record_date, [*own, *customs], facts
                ),
            )
        decisions.append(
            StoredRetention(
                record.id, decision.retain_until, decision.basis, decision.start_assumed
            )
        )
    await repo.store(decisions)
    return len(decisions)


type RetentionSummary = list[RetentionSummaryItem]


def retention_summary(rows: Sequence[RetentionSummaryRow]) -> RetentionSummary:
    """One line per document type: how many are kept, until when, and the basis of the one kept
    longest."""
    by_type: dict[str, list[RetentionSummaryRow]] = defaultdict(list)
    for row in rows:
        by_type[row.document_type].append(row)
    out: list[RetentionSummaryItem] = []
    for document_type in sorted(by_type):
        group = by_type[document_type]
        longest = min(group, key=lambda r: (-r.retain_until_max.toordinal(), r.basis))
        out.append(
            RetentionSummaryItem(
                document_type=document_type,
                count=sum(r.count for r in group),
                retain_until_max=longest.retain_until_max,
                basis=longest.basis,
                start_assumed=any(r.start_assumed for r in group),
            )
        )
    return out


# --- end #73
