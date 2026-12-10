"""Onboarding import batches (IMX-05, ADR 0724): start one, upload old files into it, follow the
reading, download a file for the evidence preview, close it.

Uploaded files are not `documents` (they must not be read by Document reading nor listed with a
shipment's papers): they go to object storage under `onboarding/…` after the virus scan the
document upload runs. This service never interprets content beyond telling what a file is
(`sniff_mime`, the extension of spreadsheets, a prefix check for Tally XML); the readers behind
`READ_FILE_TASK` do the rest in the workers (`app.services.onboarding.dispatch`).
"""

from __future__ import annotations

import builtins
import hashlib
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final, Protocol

from pydantic import BaseModel

from app.clients.queue.base import TaskQueue
from app.clients.scanning.base import VirusScanner
from app.clients.storage.base import ObjectStorage, content_disposition
from app.core import clock, copy
from app.core.ai_features import AIFeature, FeatureDecision
from app.core.constants import ActorType, AuditAction, TaskQueueName
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.files import IMAGE_MIME_TYPES, PDF, safe_filename, sniff_mime
from app.core.http import ensure_version
from app.core.logging import get_logger
from app.core.onboarding_constants import (
    READ_FILE_TASK,
    REVIEW_STATUSES,
    SUBJECT_IMPORT,
    FileReason,
    FileStatus,
    OnboardingImportStatus,
    ProposalKind,
    ProposalStatus,
    SourceKind,
)
from app.core.tenancy import TenantContext
from app.db.after_commit import after_commit
from app.models.onboarding_import import OnboardingImport, OnboardingImportFile
from app.repositories.identity import TenantRepository
from app.repositories.onboarding_import import OnboardingRepositories
from app.schemas.onboarding_import import (
    AIReading,
    FileCounts,
    OnboardingFileRead,
    OnboardingImportCreate,
    OnboardingImportRead,
    ProposalCounts,
)
from app.schemas.pagination import Page
from app.services.ai_feature_service import AIFeatureService

log = get_logger("onboarding_import")

XLSX: Final = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
OCTET: Final = "application/octet-stream"
# Types served as themselves on download; anything else (CSV, XML) as an opaque download.
_SERVED_AS_IS: Final = frozenset({PDF, *IMAGE_MIME_TYPES, XLSX})
_CHUNK: Final = 1024 * 1024
_HEAD: Final = 64 * 1024  # what classification may look at
_XML_PREFIX: Final = 512
_UTF16_BOMS: Final = (b"\xff\xfe", b"\xfe\xff")
_ACTIVE: Final = (FileStatus.QUEUED, FileStatus.READING)


class UploadSource(Protocol):
    """One uploaded part (FastAPI's `UploadFile`): spooled, so it can be read twice."""

    @property
    def filename(self) -> str | None: ...

    async def read(self, size: int = -1) -> bytes: ...

    async def seek(self, offset: int) -> None: ...


@dataclass(frozen=True, slots=True)
class OnboardingLimits:
    document_max_bytes: int  # PDF, images, Tally XML
    import_max_bytes: int  # .xlsx / .csv
    max_files_per_batch: int
    max_files_per_request: int
    batch_budget_usd: Decimal


class SkippedFile(BaseModel):
    """An uploaded file that got no row (an empty one: `reason` `empty`)."""

    filename: str
    reason: FileReason
    message: str


class OnboardingUploadResult(BaseModel):
    # One per stored-or-failed file, in upload order; a file already in the import returns its
    # row (once per uploaded copy).
    items: list[OnboardingFileRead]
    skipped: list[SkippedFile] = []


@dataclass(frozen=True, slots=True)
class FileContent:
    data: bytes
    media_type: str
    disposition: str


@dataclass(frozen=True, slots=True)
class _Measured:
    source: UploadSource
    filename: str
    size: int
    sha256: str
    head: bytes


def classify(head: bytes, filename: str) -> tuple[SourceKind, str]:
    """What a file is and the type it is stored (and served) as, from its first bytes and, for
    spreadsheets only, its extension. Nothing past the first 64 KiB is looked at."""
    mime = sniff_mime(head)
    if mime == PDF:
        return SourceKind.PDF, PDF
    if mime in IMAGE_MIME_TYPES:
        return SourceKind.IMAGE, mime
    lower = filename.lower()
    if lower.endswith(".xlsx"):
        return SourceKind.SPREADSHEET, XLSX
    if lower.endswith(".csv"):
        return SourceKind.SPREADSHEET, OCTET
    if is_tally_xml(head):
        return SourceKind.TALLY_XML, OCTET
    return SourceKind.UNSUPPORTED, OCTET


def is_tally_xml(head: bytes) -> bool:
    """A prefix check only (parsing is the Tally reader's): `<?xml` or `<ENVELOPE` within the
    first 512 bytes and `TALLYMESSAGE` within the first 64 KiB. Tally often writes UTF-16."""
    window = head[:_HEAD]
    if window.startswith(_UTF16_BOMS):
        text = window[: len(window) - len(window) % 2].decode("utf-16", errors="ignore")
        window = text.encode("utf-8", errors="ignore")
    start = window[:_XML_PREFIX].lstrip(b"\xef\xbb\xbf \t\r\n")
    starts_xml = b"<?xml" in start or b"<ENVELOPE" in start.upper()
    return starts_xml and b"TALLYMESSAGE" in window.upper()


async def _measure(source: UploadSource) -> _Measured:
    """Size and SHA-256 of a part read in chunks (nothing large is held), plus its head."""
    await source.seek(0)
    digest = hashlib.sha256()
    size = 0
    head = b""
    while chunk := await source.read(_CHUNK):
        digest.update(chunk)
        if len(head) < _HEAD:
            head += chunk[: _HEAD - len(head)]
        size += len(chunk)
    return _Measured(
        source=source,
        filename=safe_filename(source.filename, fallback="file"),
        size=size,
        sha256=digest.hexdigest(),
        head=head,
    )


def file_read(row: OnboardingImportFile) -> OnboardingFileRead:
    reason = FileReason(row.reason) if row.reason else None
    return OnboardingFileRead(
        id=row.id,
        onboarding_import_id=row.onboarding_import_id,
        filename=row.filename,
        mime_type=row.mime_type,
        size_bytes=row.size_bytes,
        source_kind=SourceKind(row.source_kind),
        status=FileStatus(row.status),
        reason=reason,
        message=copy.ONBOARDING_IMPORT.get(f"file_reason.{reason.value}") if reason else None,
        doc_type=row.doc_type,
        facts=dict(row.facts or {}),
        page_count=row.page_count,
        proposals_count=row.proposals_count,
        import_id=row.import_id,
        cost_usd=row.cost_usd,
        created_at=row.created_at,
        read_at=row.read_at,
    )


def system_context(ctx: TenantContext) -> TenantContext:
    """The tenant's SYSTEM actor: how the workers read the files (the uploader stays on the
    file as `created_by`)."""
    return TenantContext(tenant_id=ctx.tenant_id, actor_type=ActorType.SYSTEM)


class OnboardingImportService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: OnboardingRepositories,
        tenants: TenantRepository,
        storage: ObjectStorage,
        scanner: VirusScanner,
        queue: TaskQueue,
        features: AIFeatureService,
        limits: OnboardingLimits,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._tenants = tenants
        self._storage = storage
        self._scanner = scanner
        self._queue = queue
        self._features = features
        self._limits = limits
        self._decision: FeatureDecision | None = None

    # ---------------------------------------------------------------- batches

    async def create(self, data: OnboardingImportCreate) -> OnboardingImportRead:
        tenant = await self._tenants.get(self._ctx.tenant_id)
        if tenant is None:  # pragma: no cover - a request always has its tenant
            raise NotFoundError(copy.ONBOARDING_IMPORT["not_found"])
        batch = await self._r.imports.add(
            OnboardingImport(
                tenant_id=self._ctx.tenant_id,
                name=data.name,
                status=OnboardingImportStatus.OPEN.value,
                home_country=tenant.country,
                budget_usd=self._limits.batch_budget_usd,
                cost_usd=Decimal(0),
                summary={},
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._r.imports.refresh(batch)
        name = data.name or copy.ONBOARDING_IMPORT["default_name"]
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT_IMPORT,
            subject_id=batch.id,
            summary=copy.ONBOARDING_IMPORT["audit.created"].format(name=name)[:500],
        )
        await self._r.events.append(
            self._ctx,
            type="onboarding_import.created",
            subject_type=SUBJECT_IMPORT,
            subject_id=batch.id,
            payload={"name": data.name},
        )
        return await self._read(batch)

    async def list(self, *, cursor: str | None, limit: int | None) -> Page[OnboardingImportRead]:
        rows, next_cursor = await self._r.imports.page(cursor=cursor, limit=limit)
        return Page(items=[await self._read(b) for b in rows], next_cursor=next_cursor)

    async def get(self, onboarding_import_id: uuid.UUID) -> OnboardingImportRead:
        return await self._read(await self._require(onboarding_import_id))

    async def close(
        self, onboarding_import_id: uuid.UUID, expected_version: int
    ) -> OnboardingImportRead:
        """The end state (nothing is deleted). Refused while files are still being read; the
        status is checked before the version, so a repeated close gets the meaningful 409."""
        batch = await self._require(onboarding_import_id, lock=True)
        self._ensure_open(batch)
        counts = await self._r.files.counts(batch.id)
        if any(counts[s] for s in _ACTIVE):
            raise ConflictError(
                copy.ONBOARDING_IMPORT["reading"], details={"code": "onboarding_import_reading"}
            )
        ensure_version(expected_version, batch.version)
        batch.status = OnboardingImportStatus.CLOSED.value
        batch.closed_at = clock.now()
        batch.version += 1
        batch.updated_by = self._ctx.actor_id
        await self._r.imports.flush()
        await self._r.imports.refresh(batch)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT_IMPORT,
            subject_id=batch.id,
            summary=copy.ONBOARDING_IMPORT["audit.closed"],
            changes={"status": {"from": "open", "to": "closed"}},
        )
        await self._r.events.append(
            self._ctx,
            type="onboarding_import.closed",
            subject_type=SUBJECT_IMPORT,
            subject_id=batch.id,
            payload={},
        )
        return await self._read(batch)

    # ---------------------------------------------------------------- files

    async def upload(
        self, onboarding_import_id: uuid.UUID, parts: Sequence[UploadSource]
    ) -> OnboardingUploadResult:
        """One row per distinct file, in upload order; a bad file fails alone (its row says why
        and none of its bytes are kept). The same bytes already in the batch return its row. An
        empty file can't be a row (`size_bytes > 0`, migration 0736): it is skipped and listed
        in `skipped`; a request of empty files only is refused (422 `empty_file`)."""
        # Locked: concurrent uploads to one batch count and de-duplicate one after the other.
        # Looked up first, so another workspace's batch is a 404 whatever the request holds.
        batch = await self._require(onboarding_import_id, lock=True)
        self._ensure_open(batch)
        if not parts:
            raise UnprocessableError(
                copy.ONBOARDING_IMPORT["no_files"], details={"code": "no_files"}
            )
        per_request = self._limits.max_files_per_request
        if len(parts) > per_request:
            raise UnprocessableError(
                copy.ONBOARDING_IMPORT["too_many_files_per_request"].format(limit=per_request),
                details={
                    "code": "onboarding_import_too_many_files_in_request",
                    "limit": per_request,
                },
            )
        measured_all = [await _measure(p) for p in parts]
        measured = [m for m in measured_all if m.size > 0]
        skipped = [
            SkippedFile(
                filename=m.filename,
                reason=FileReason.EMPTY,
                message=copy.ONBOARDING_IMPORT["file_reason.empty"],
            )
            for m in measured_all
            if m.size == 0
        ]
        if not measured:
            names = [s.filename for s in skipped]
            raise UnprocessableError(
                copy.ONBOARDING_IMPORT["empty_file"].format(names=", ".join(names)),
                details={"code": "empty_file", "filenames": names},
            )
        rows: dict[str, OnboardingImportFile] = {}
        for sha in dict.fromkeys(m.sha256 for m in measured):
            existing = await self._r.files.by_sha(batch.id, sha)
            if existing is not None:
                rows[sha] = existing
        new = len({m.sha256 for m in measured} - rows.keys())
        held = sum((await self._r.files.counts(batch.id)).values())
        limit = self._limits.max_files_per_batch
        if held + new > limit:
            raise UnprocessableError(
                copy.ONBOARDING_IMPORT["too_many_files"].format(limit=limit, existing=held),
                details={"code": "onboarding_import_too_many_files", "limit": limit},
            )
        created: list[OnboardingImportFile] = []
        items: list[OnboardingFileRead] = []
        for m in measured:
            row = rows.get(m.sha256)
            if row is None:
                row = await self._ingest(batch, m)
                rows[m.sha256] = row
                created.append(row)
            items.append(file_read(row))
        if created:
            await self._added(batch, created)
        return OnboardingUploadResult(items=items, skipped=skipped)

    async def files(
        self,
        onboarding_import_id: uuid.UUID,
        *,
        status: FileStatus | None,
        cursor: str | None,
        limit: int | None,
    ) -> Page[OnboardingFileRead]:
        batch = await self._require(onboarding_import_id)
        rows, next_cursor = await self._r.files.for_batch(
            batch.id, statuses=[status] if status else None, cursor=cursor, limit=limit
        )
        return Page(items=[file_read(r) for r in rows], next_cursor=next_cursor)

    async def content(self, onboarding_import_id: uuid.UUID, file_id: uuid.UUID) -> FileContent:
        """The stored bytes, for the evidence preview: always an attachment, never HTML."""
        batch = await self._require(onboarding_import_id)
        row = await self._r.files.get(file_id)
        if row is None or row.onboarding_import_id != batch.id:
            raise NotFoundError(
                copy.ONBOARDING_IMPORT["file_not_found"], details={"code": "file_not_found"}
            )
        if not row.file_key:
            raise NotFoundError(
                copy.ONBOARDING_IMPORT["file_not_stored"], details={"code": "file_not_stored"}
            )
        data = await self._storage.get(self._ctx, row.file_key)
        media = row.mime_type if row.mime_type in _SERVED_AS_IS else OCTET
        return FileContent(
            data=data, media_type=media, disposition=content_disposition(row.filename)
        )

    # ---------------------------------------------------------------- internals

    async def _ingest(self, batch: OnboardingImport, m: _Measured) -> OnboardingImportFile:
        kind, mime = classify(m.head, m.filename)
        if kind is SourceKind.UNSUPPORTED:
            return await self._row(batch, m, kind, mime, reason=FileReason.UNSUPPORTED_TYPE)
        limit = (
            self._limits.import_max_bytes
            if kind is SourceKind.SPREADSHEET
            else self._limits.document_max_bytes
        )
        if m.size > limit:
            return await self._row(batch, m, kind, mime, reason=FileReason.TOO_LARGE)
        await m.source.seek(0)
        data = await m.source.read(limit + 1)
        scan = await self._scanner.scan(data, m.filename)
        if not scan.clean:
            log.warning(
                "onboarding_upload_blocked_by_scan",
                tenant_id=str(self._ctx.tenant_id),
                sha256=m.sha256,
                signature=scan.signature,
            )
            return await self._row(batch, m, kind, mime, reason=FileReason.VIRUS_FOUND)
        key = f"onboarding/{batch.id}/{m.sha256}/{m.filename}"
        await self._storage.put(self._ctx, key, data, mime)
        return await self._row(batch, m, kind, mime, key=key)

    async def _row(
        self,
        batch: OnboardingImport,
        m: _Measured,
        kind: SourceKind,
        mime: str,
        *,
        key: str = "",
        reason: FileReason | None = None,
    ) -> OnboardingImportFile:
        return await self._r.files.add(
            OnboardingImportFile(
                tenant_id=self._ctx.tenant_id,
                onboarding_import_id=batch.id,
                filename=m.filename,
                mime_type=mime,
                size_bytes=m.size,
                file_sha256=m.sha256,
                file_key=key,
                source_kind=kind.value,
                status=(FileStatus.FAILED if reason else FileStatus.QUEUED).value,
                reason=reason.value if reason else None,
                facts={},
                ai_run_ids=[],
                cost_usd=Decimal(0),
                created_by=self._ctx.actor_id,
            )
        )

    async def _added(
        self, batch: OnboardingImport, created: builtins.list[OnboardingImportFile]
    ) -> None:
        for row in created:
            await self._r.files.refresh(row)
        queued = [r.id for r in created if r.status == FileStatus.QUEUED]
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT_IMPORT,
            subject_id=batch.id,
            summary=copy.ONBOARDING_IMPORT["audit.files_added"].format(
                count=len(created), queued=len(queued)
            ),
        )
        await self._r.events.append(
            self._ctx,
            type="onboarding_import.files_added",
            subject_type=SUBJECT_IMPORT,
            subject_id=batch.id,
            payload={"file_ids": [str(r.id) for r in created], "queued": len(queued)},
        )
        worker = system_context(self._ctx)
        queue = self._queue

        def enqueue(file_id: uuid.UUID) -> None:
            async def send() -> None:
                await queue.enqueue(
                    READ_FILE_TASK, worker, {"file_id": str(file_id)}, queue=TaskQueueName.AI_HEAVY
                )

            # Only once the rows are committed: a worker must find the file it is sent.
            after_commit(self._r.files.db, send)

        for file_id in queued:
            enqueue(file_id)

    async def _require(
        self, onboarding_import_id: uuid.UUID, *, lock: bool = False
    ) -> OnboardingImport:
        batch = await (
            self._r.imports.get_locked(onboarding_import_id)
            if lock
            else self._r.imports.get(onboarding_import_id)
        )
        if batch is None:
            raise NotFoundError(
                copy.ONBOARDING_IMPORT["not_found"],
                details={"code": "onboarding_import_not_found"},
            )
        return batch

    @staticmethod
    def _ensure_open(batch: OnboardingImport) -> None:
        if batch.status != OnboardingImportStatus.OPEN:
            raise ConflictError(
                copy.ONBOARDING_IMPORT["closed"], details={"code": "onboarding_import_closed"}
            )

    async def _ai(self) -> AIReading:
        if self._decision is None:
            self._decision = await self._features.decision(AIFeature.ONBOARDING_IMPORT)
        return AIReading(enabled=self._decision.enabled, reason=self._decision.reason.value)

    async def _read(self, batch: OnboardingImport) -> OnboardingImportRead:
        files = await self._r.files.counts(batch.id)
        proposals = await self._r.proposals.counts(batch.id)
        by_kind: dict[ProposalKind, ProposalCounts] = {}
        for kind in ProposalKind:
            mine = {s: n for (k, s), n in proposals.items() if k is kind}
            if any(mine.get(s, 0) for s in REVIEW_STATUSES):
                by_kind[kind] = _proposal_counts(mine)
        return OnboardingImportRead(
            id=batch.id,
            name=batch.name,
            status=OnboardingImportStatus(batch.status),
            reading=any(files[s] for s in _ACTIVE),
            files=FileCounts(
                queued=files[FileStatus.QUEUED],
                reading=files[FileStatus.READING],
                read=files[FileStatus.READ],
                needs_manual=files[FileStatus.NEEDS_MANUAL],
                failed=files[FileStatus.FAILED],
                total=sum(files.values()),
            ),
            proposals=_proposal_counts(
                {s: sum(n for (_, st), n in proposals.items() if st is s) for s in ProposalStatus}
            ),
            proposals_by_kind=by_kind,
            home_country=batch.home_country,
            budget_usd=batch.budget_usd,
            cost_usd=batch.cost_usd,
            ai=await self._ai(),
            summary=dict(batch.summary or {}),
            created_at=batch.created_at,
            created_by=batch.created_by,
            closed_at=batch.closed_at,
            last_consolidated_at=batch.last_consolidated_at,
            version=batch.version,
        )


def _proposal_counts(by_status: dict[ProposalStatus, int]) -> ProposalCounts:
    return ProposalCounts(
        proposed=by_status.get(ProposalStatus.PROPOSED, 0),
        created=by_status.get(ProposalStatus.CREATED, 0),
        linked=by_status.get(ProposalStatus.LINKED, 0),
        rejected=by_status.get(ProposalStatus.REJECTED, 0),
    )
