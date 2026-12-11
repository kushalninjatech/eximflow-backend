"""Cloud drives (ADR 0418): connect a drive, browse it, save a shipment's final documents to it,
and pick a file from it as a document.

- Connecting goes through Composio like Gmail (ADR 0108): a Connect Link and a `pending`
  connection holding only Composio's account id. It turns `active` once Composio reports the
  account ACTIVE (checked when the drives are listed or used).
- Saving a shipment is an outward action (`save_to_drive`, recipient class `own_storage`): it is
  proposed in Approvals, and once approved (or allowed by the workspace's policy) the outbox item
  `approval.save_to_drive` is carried out by `DriveSaveSender`, which uploads each document version
  once into `<root>/<year>/<shipment ref>/` as `<type>-<number>-v<version>.<ext>`.
- Keep in sync: each new final version of a synced shipment's documents is proposed the same way
  (`drive_sync_hooks`). Drafts are never uploaded; nothing is deleted on the drive.
- Picking a file downloads it server-side (size-capped) and stores it through the normal upload
  (`DocumentRecordService.upload`): virus-scanned and versioned like any upload.

Drive file and folder names carry document types, numbers and shipment references only, never a
party's name or other personal data.
"""

from __future__ import annotations

import mimetypes
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel, JsonValue, ValidationError

from app.clients.channels.base import (
    INTEGRATION_DISCONNECT,
    AttachmentLoader,
    SendError,
    SendResult,
)
from app.clients.composio.base import ComposioClient, ComposioError, ComposioUnavailableError
from app.clients.drives.base import (
    MAX_UPLOAD_BYTES,
    SUPPORTED_PROVIDERS,
    DriveClient,
    DriveClients,
    DriveError,
    DriveFileTooLargeError,
    DriveProvider,
    DriveRejectedError,
    DriveUnavailableError,
)
from app.core import clock, copy
from app.core.approval_constants import ActionType, ApprovalRoute, AutomationKey, action_spec
from app.core.constants import ActorType, AuditAction
from app.core.copy import drive_sync_update as _drive_sync_copy  # noqa: F401 - extends DRIVES
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    NotFoundError,
    PayloadTooLargeError,
    UnprocessableError,
    UpstreamUnavailableError,
)
from app.core.http import ensure_version
from app.core.ids import new_id
from app.core.logging import get_logger
from app.core.provenance import ContentProvenance, Provenance
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, tenant_session
from app.models.approval import Approval
from app.models.drive import (
    DriveConnection,
    DriveConnectionStatus,
    DriveUpload,
    DriveUploadStatus,
    ShipmentDriveSync,
)
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.approval import ApprovalRepository
from app.repositories.drive import DriveRepositories, FinalDocument
from app.repositories.reliability import OutboxRepository
from app.schemas.approval import ProposalCreate, ProposalOutcome, Reasoning
from app.schemas.document import DocumentUploadMeta, DocumentUploadResult, UploadedFile
from app.schemas.drive import (
    DriveBrowseRead,
    DriveConnectionRead,
    DriveConnectionUpdate,
    DriveConnectStart,
    DriveFileRead,
    DriveFolderRead,
    DriveImport,
    DriveProviderStatus,
    DrivesRead,
    DriveSyncOutcome,
    DriveUploadRead,
    ShipmentDriveSyncRead,
    ShipmentDriveSyncsRead,
    ShipmentDriveSyncStart,
    ShipmentDriveSyncStarted,
    ShipmentDriveSyncUpdate,
)
from app.services.approval_service import ApprovalService
from app.services.subject_access import SubjectAccess

log = get_logger("drives")

SUBJECT = "drive_connection"
SYNC_SUBJECT = "shipment_drive_sync"
SAVE_KIND = action_spec(ActionType.SAVE_TO_DRIVE).outbox_kind  # approval.save_to_drive
DISCONNECT_KEY = "drive.disconnect"
# Composio's account states for a connection that needs signing in again.
_BROKEN = {"FAILED", "EXPIRED", "INACTIVE", "REVOKED"}
_EXTENSIONS = {
    "application/pdf": ".pdf",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/tiff": ".tif",
}
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


# ---------------------------------------------------------------- names on the drive


def safe_part(value: str) -> str:
    """A name part for the drive: letters, digits, `.`, `_` and `-` only (`CI/26/0311` ->
    `CI-26-0311`)."""
    return _UNSAFE.sub("-", value).strip("-.") or "-"


def file_extension(mime_type: str) -> str:
    """The extension for a stored file's type: ours first, then the standard table, else `.bin`
    (documents are PDF or images today, so the fallbacks are for types added later)."""
    known = _EXTENSIONS.get(mime_type) or mimetypes.guess_extension(mime_type, strict=True)
    return known or ".bin"


def drive_file_name(doc: FinalDocument) -> str:
    """`<type>-<number>-v<version>.<ext>`, e.g. `CI-CI-26-0311-v2.pdf`."""
    ext = file_extension(doc.mime_type)
    parts = [safe_part(doc.document_type_code)]
    if doc.doc_number:
        parts.append(safe_part(doc.doc_number))
    return "-".join([*parts, f"v{doc.version}"]) + ext


def folder_names(year: int, shipment_ref: str) -> tuple[str, str]:
    """The two folders under the connection's root: the year and the shipment reference."""
    return str(year), safe_part(shipment_ref)


# ---------------------------------------------------------------- errors


def _problem(kind: type[ConflictError] | type[UnprocessableError], code: str) -> Exception:
    return kind(copy.DRIVES[code], details={"code": code})


def _unavailable(exc: Exception) -> UpstreamUnavailableError:
    return UpstreamUnavailableError(
        copy.DRIVES["provider_unavailable"], context={"error": str(exc)}
    )


class DocumentUploader(Protocol):
    """`DocumentRecordService.upload`: the normal upload path (scan, size cap, versions)."""

    async def upload(
        self,
        meta: DocumentUploadMeta,
        file: UploadedFile,
        *,
        subject_type: SubjectType | None,
        subject_id: uuid.UUID | None,
    ) -> DocumentUploadResult: ...


@dataclass(frozen=True, slots=True)
class DriveSettings:
    auth_configs: Mapping[str, str]
    callback_url: str | None
    document_max_bytes: int


# ---------------------------------------------------------------- the service


class DriveService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: DriveRepositories,
        *,
        approvals: ApprovalService,
        approval_rows: ApprovalRepository,
        outbox: OutboxRepository,
        audit: AuditRepository,
        events: EventRepository,
        access: SubjectAccess,
        composio: ComposioClient,
        drives: DriveClients,
        settings: DriveSettings,
        documents: DocumentUploader | None = None,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._approvals = approvals
        self._approval_rows = approval_rows
        self._outbox = outbox
        self._audit = audit
        self._events = events
        self._access = access
        self._composio = composio
        self._drives = drives
        self._settings = settings
        self._documents = documents

    def with_documents(self, documents: DocumentUploader) -> DriveService:
        self._documents = documents
        return self

    # ================================================================ connections

    async def overview(self) -> DrivesRead:
        live = {c.provider: c for c in await self._r.connections.live()}
        providers = []
        for provider in sorted(SUPPORTED_PROVIDERS):
            connection = live.get(provider.value)
            if connection is not None and connection.status != DriveConnectionStatus.ACTIVE:
                await self._refresh(connection, quiet=True)
            providers.append(
                DriveProviderStatus(
                    provider=provider,
                    label=copy.DRIVES[provider.value],
                    available=provider.value in self._settings.auth_configs,
                    connection=DriveConnectionRead.model_validate(connection)
                    if connection
                    else None,
                )
            )
        return DrivesRead(providers=providers)

    async def connect(self, provider: DriveProvider) -> DriveConnectStart:
        if provider not in SUPPORTED_PROVIDERS or provider not in self._drives:
            raise _problem(UnprocessableError, "provider_unsupported")
        auth_config = self._settings.auth_configs.get(provider.value)
        if not auth_config:
            raise BadRequestError(copy.DRIVES["not_configured"], details={"code": "not_configured"})
        existing = await self._r.connections.live_for_provider(provider.value, lock=True)
        if existing is not None:
            await self._refresh(existing, quiet=True)
            if existing.status == DriveConnectionStatus.ACTIVE:
                raise _problem(ConflictError, "already_connected")
            # A sign-in that was never finished, or a broken connection: start over.
            await self._archive(existing, summary=copy.DRIVES["replaced"])
        try:
            link = await self._composio.create_connect_link(
                user_id=str(self._ctx.tenant_id),
                auth_config_id=auth_config,
                callback_url=self._settings.callback_url,
            )
        except ComposioError as exc:
            log.warning("drive_connect_failed", provider=provider.value, error=str(exc))
            raise _unavailable(exc) from exc
        connection = await self._r.connections.add(
            DriveConnection(
                tenant_id=self._ctx.tenant_id,
                provider=provider.value,
                composio_connection_id=link.account_id,
                status=DriveConnectionStatus.PENDING.value,
                version=1,
            )
        )
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=connection.id,
            summary=copy.DRIVES["connect_started"].format(name=copy.DRIVES[provider.value]),
        )
        return DriveConnectStart(
            connection_id=connection.id,
            provider=provider,
            status=DriveConnectionStatus.PENDING,
            redirect_url=link.redirect_url,
        )

    async def update(
        self, connection_id: uuid.UUID, data: DriveConnectionUpdate, *, expected_version: int
    ) -> DriveConnectionRead:
        connection = await self._live(connection_id, lock=True)
        ensure_version(expected_version, connection.version)
        client = await self._active(connection)
        try:
            await client.list_folder(connection.composio_connection_id, data.root_folder_id)
        except DriveUnavailableError as exc:
            raise _unavailable(exc) from exc
        except DriveError as exc:
            raise _problem(UnprocessableError, "folder_not_found") from exc
        before = connection.root_folder_id
        connection.root_folder_id = data.root_folder_id
        connection.root_folder_name = data.root_folder_name
        connection.version += 1
        await self._r.connections.flush()
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=connection.id,
            summary=copy.DRIVES["root_set"],
            changes={"root_folder_id": {"from": before, "to": data.root_folder_id}},
        )
        await self._r.connections.refresh(connection)
        return DriveConnectionRead.model_validate(connection)

    async def disconnect(self, connection_id: uuid.UUID) -> None:
        connection = await self._live(connection_id, lock=True)
        await self._archive(connection, summary=None)

    async def browse(
        self, connection_id: uuid.UUID, folder_id: str | None, page_token: str | None
    ) -> DriveBrowseRead:
        connection = await self._live(connection_id)
        client = await self._active(connection)
        try:
            listing = await client.list_folder(
                connection.composio_connection_id, folder_id, page_token=page_token
            )
        except DriveUnavailableError as exc:
            raise _unavailable(exc) from exc
        except DriveError as exc:
            raise _problem(UnprocessableError, "folder_not_found") from exc
        return DriveBrowseRead(
            folder_id=folder_id,
            folders=[DriveFolderRead(id=f.id, name=f.name) for f in listing.folders],
            files=[
                DriveFileRead(
                    id=f.id, name=f.name, size=f.size, mime=f.mime, modified_at=f.modified_at
                )
                for f in listing.files
            ],
            next_page_token=listing.next_page_token,
        )

    async def _live(self, connection_id: uuid.UUID, *, lock: bool = False) -> DriveConnection:
        connection = await self._r.connections.get_live(connection_id, lock=lock)
        if connection is None:
            raise NotFoundError(copy.DRIVES["not_found"])
        return connection

    async def _active(self, connection: DriveConnection) -> DriveClient:
        if connection.status != DriveConnectionStatus.ACTIVE:
            await self._refresh(connection, quiet=False)
        if connection.status != DriveConnectionStatus.ACTIVE:
            raise _problem(ConflictError, "not_connected")
        client = self._drives.get(DriveProvider(connection.provider))
        if client is None:
            raise _problem(ConflictError, "not_connected")
        return client

    async def _refresh(self, connection: DriveConnection, *, quiet: bool) -> None:
        """Ask Composio whether the person finished signing in (or access was revoked)."""
        try:
            state = await self._composio.get_account(connection.composio_connection_id)
        except ComposioUnavailableError as exc:
            if quiet:
                return
            raise _unavailable(exc) from exc
        except ComposioError:
            state = None
        before = connection.status
        if state is not None and state.active:
            connection.status = DriveConnectionStatus.ACTIVE.value
        elif state is None or state.status in _BROKEN:
            connection.status = DriveConnectionStatus.ERROR.value
        if connection.status == before:
            return
        connection.version += 1
        await self._r.connections.flush()
        await self._r.connections.refresh(connection)
        if connection.status == DriveConnectionStatus.ACTIVE:
            name = copy.DRIVES[connection.provider]
            await self._audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=SUBJECT,
                subject_id=connection.id,
                summary=copy.DRIVES["connected"].format(name=name),
            )
            await self._events.append(
                self._ctx,
                type="drive.connected",
                subject_type=SUBJECT,
                subject_id=connection.id,
                payload={"provider": connection.provider},
            )

    async def _archive(self, connection: DriveConnection, *, summary: str | None) -> None:
        """Stop using the connection at once; Composio's account is revoked through the outbox
        (hard rule 4), retried until it is gone."""
        now = clock.now()
        connection.status = DriveConnectionStatus.DISCONNECTED.value
        connection.archived_at = now
        connection.version += 1
        await self._r.connections.flush()
        await self._outbox.enqueue(
            tenant_id=self._ctx.tenant_id,
            kind=INTEGRATION_DISCONNECT,
            payload={
                "connection_id": str(connection.id),
                "account_id": connection.composio_connection_id,
            },
            idempotency_key=f"{DISCONNECT_KEY}:{connection.id}",
            now=now,
            subject_type=SUBJECT,
            subject_id=connection.id,
        )
        name = copy.DRIVES[connection.provider]
        await self._audit.record(
            self._ctx,
            action=AuditAction.DELETE,
            subject_type=SUBJECT,
            subject_id=connection.id,
            summary=summary or copy.DRIVES["disconnected"].format(name=name),
        )
        await self._events.append(
            self._ctx,
            type="drive.disconnected",
            subject_type=SUBJECT,
            subject_id=connection.id,
            payload={"provider": connection.provider},
        )

    # ================================================================ shipments

    async def start_sync(
        self, shipment_id: uuid.UUID, data: ShipmentDriveSyncStart
    ) -> ShipmentDriveSyncStarted:
        await self._access.require(SubjectType.SHIPMENT, shipment_id, write=True)
        shipment = await self._r.lookups.shipment(shipment_id)
        if shipment is None:  # pragma: no cover - access just found it
            raise NotFoundError(copy.DRIVES["shipment_not_found"])
        connection = await self._live(data.connection_id)
        await self._active(connection)
        if not connection.root_folder_id:
            raise _problem(ConflictError, "root_not_set")
        sync_id = new_id()
        sync = await self._r.syncs.add_once(
            ShipmentDriveSync(
                id=sync_id,
                tenant_id=self._ctx.tenant_id,
                shipment_id=shipment_id,
                connection_id=connection.id,
                enabled=data.keep_in_sync,
            )
        )
        # The setting before this request: none for a new sync, else the stored one.
        previous = None if sync.id == sync_id else sync.enabled
        if sync.enabled != data.keep_in_sync:
            sync.enabled = data.keep_in_sync
            sync.version += 1
            await self._r.syncs.flush()
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SYNC_SUBJECT,
            subject_id=sync.id,
            summary=copy.DRIVES["sync_requested"].format(ref=shipment.ref),
            changes={"keep_in_sync": {"from": previous, "to": data.keep_in_sync}},
        )
        pending = await self._pending_for(sync)
        covered = {d for a in pending for d in _document_ids(a)}
        done = {u.document_id for u in await self._r.uploads.for_syncs([sync.id])}
        docs = [
            d
            for d in await self._r.lookups.final_documents(shipment_id)
            if d.id not in done and d.id not in covered
        ]
        if not docs:
            status = DriveSyncOutcome.PENDING_APPROVAL if pending else DriveSyncOutcome.UP_TO_DATE
            return ShipmentDriveSyncStarted(
                status=status,
                approval_id=pending[0].id if pending else None,
                document_ids=[],
                sync=await self._read(sync),
            )
        outcome = await propose_save(
            self._approvals,
            sync,
            connection,
            shipment.ref,
            shipment.created_at.year,
            docs,
            trigger=Provenance.PERSON,
            dedupe_key=None,
        )
        return ShipmentDriveSyncStarted(
            status=DriveSyncOutcome.SCHEDULED
            if outcome.route is ApprovalRoute.AUTO_WITH_UNDO
            else DriveSyncOutcome.PENDING_APPROVAL,
            approval_id=outcome.approval.id,
            document_ids=[d.id for d in docs],
            sync=await self._read(sync),
        )

    async def update_sync(
        self,
        shipment_id: uuid.UUID,
        sync_id: uuid.UUID,
        data: ShipmentDriveSyncUpdate,
        *,
        expected_version: int,
    ) -> ShipmentDriveSyncRead:
        """Change only the flag: no approval, no upload (turning it on only lets later final
        versions be proposed by the keep-in-sync hook)."""
        await self._access.require(SubjectType.SHIPMENT, shipment_id, write=True)
        sync = await self._r.syncs.get_for_shipment(sync_id, shipment_id, lock=True)
        if sync is None:
            raise NotFoundError(copy.DRIVES["sync_not_found"])
        ensure_version(expected_version, sync.version)
        if sync.enabled == data.keep_in_sync:
            return await self._read(sync)
        if data.keep_in_sync:
            # An archived (disconnected or replaced) connection can only be turned off.
            found = await self._r.connections.by_ids([sync.connection_id])
            if not found or found[0].archived_at is not None:
                raise _problem(ConflictError, "not_connected")
        shipment = await self._r.lookups.shipment(shipment_id)
        if shipment is None:  # pragma: no cover - access just found it
            raise NotFoundError(copy.DRIVES["shipment_not_found"])
        previous = sync.enabled
        sync.enabled = data.keep_in_sync
        sync.version += 1
        await self._r.syncs.flush()
        await self._r.syncs.refresh(sync)
        state = copy.DRIVES["state_on" if data.keep_in_sync else "state_off"]
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SYNC_SUBJECT,
            subject_id=sync.id,
            summary=copy.DRIVES["sync_updated"].format(ref=shipment.ref, state=state),
            changes={"keep_in_sync": {"from": previous, "to": data.keep_in_sync}},
        )
        await self._events.append(
            self._ctx,
            type="drive.sync_updated",
            subject_type=SYNC_SUBJECT,
            subject_id=sync.id,
            payload={
                "shipment_id": str(shipment_id),
                "connection_id": str(sync.connection_id),
                "keep_in_sync": data.keep_in_sync,
                "state": state,
            },
        )
        return await self._read(sync)

    async def get_syncs(self, shipment_id: uuid.UUID) -> ShipmentDriveSyncsRead:
        await self._access.require(SubjectType.SHIPMENT, shipment_id)
        syncs = await self._r.syncs.for_shipment(shipment_id)
        uploads = await self._r.uploads.for_syncs([s.id for s in syncs])
        pending = [
            a
            for a in await self._approval_rows.pending_for_subject(
                SubjectType.SHIPMENT.value, shipment_id
            )
            if a.action_type == ActionType.SAVE_TO_DRIVE.value
        ]
        connections = {
            c.id: c for c in await self._r.connections.by_ids([s.connection_id for s in syncs])
        }
        reads = []
        for sync in syncs:
            reads.append(
                await self._read(
                    sync,
                    uploads=[u for u in uploads if u.sync_id == sync.id],
                    pending=[a for a in pending if a.payload.get("sync_id") == str(sync.id)],
                    connection=connections.get(sync.connection_id),
                )
            )
        return ShipmentDriveSyncsRead(syncs=reads)

    async def _pending_for(self, sync: ShipmentDriveSync) -> list[Approval]:
        return [
            a
            for a in await self._approval_rows.pending_for_subject(
                SubjectType.SHIPMENT.value, sync.shipment_id
            )
            if a.action_type == ActionType.SAVE_TO_DRIVE.value
            and a.payload.get("sync_id") == str(sync.id)
        ]

    async def _read(
        self,
        sync: ShipmentDriveSync,
        *,
        uploads: Sequence[DriveUpload] | None = None,
        pending: Sequence[Approval] | None = None,
        connection: DriveConnection | None = None,
    ) -> ShipmentDriveSyncRead:
        if uploads is None:
            uploads = await self._r.uploads.for_syncs([sync.id])
        if pending is None:
            pending = await self._pending_for(sync)
        if connection is None:
            connection = await self._r.connections.get(sync.connection_id)
        provider = connection.provider if connection else DriveProvider.GOOGLE_DRIVE.value
        return ShipmentDriveSyncRead(
            id=sync.id,
            shipment_id=sync.shipment_id,
            connection_id=sync.connection_id,
            provider=DriveProvider(provider),
            folder_id=sync.folder_id,
            keep_in_sync=sync.enabled,
            last_synced_at=sync.last_synced_at,
            uploads=[DriveUploadRead.model_validate(u) for u in uploads],
            pending_approval_ids=[a.id for a in pending],
            version=sync.version,
            connection_live=connection is not None and connection.archived_at is None,
        )

    # ================================================================ import

    async def import_file(self, data: DriveImport) -> DocumentUploadResult:
        if self._documents is None:  # pragma: no cover - wired in deps
            raise RuntimeError("DriveService.import_file needs a document uploader")
        connection = await self._live(data.connection_id)
        client = await self._active(connection)
        try:
            content = await client.download_file(
                connection.composio_connection_id,
                data.file_id,
                max_bytes=self._settings.document_max_bytes,
            )
        except DriveFileTooLargeError as exc:
            raise PayloadTooLargeError(
                copy.DOCUMENTS["too_large"].format(
                    limit_mb=self._settings.document_max_bytes // 2**20
                )
            ) from exc
        except DriveUnavailableError as exc:
            raise _unavailable(exc) from exc
        except DriveError as exc:
            raise _problem(UnprocessableError, "file_unavailable") from exc
        # Member-initiated: the normal upload path scans it and caps its size (no quarantine).
        return await self._documents.upload(
            data.meta(),
            UploadedFile(data.file_name or None, None, content),
            subject_type=data.subject_type,
            subject_id=data.subject_id,
        )


# ---------------------------------------------------------------- proposals


def _document_ids(approval: Approval) -> list[uuid.UUID]:
    docs = approval.payload.get("documents")
    out: list[uuid.UUID] = []
    if isinstance(docs, list):
        for d in docs:
            if isinstance(d, dict) and d.get("document_id"):
                out.append(uuid.UUID(str(d["document_id"])))
    return out


async def propose_save(
    approvals: ApprovalService,
    sync: ShipmentDriveSync,
    connection: DriveConnection,
    shipment_ref: str,
    year: int,
    docs: Sequence[FinalDocument],
    *,
    trigger: Provenance,
    dedupe_key: str | None,
) -> ProposalOutcome:
    """Propose uploading `docs` to the sync's folder: `save_to_drive` to `own_storage`, routed by
    the workspace's policy (always a person unless it allows this pair, ADR 0418)."""
    year_folder, ref_folder = folder_names(year, shipment_ref)
    provider = copy.DRIVES[connection.provider]
    names = [drive_file_name(d) for d in docs]
    payload: dict[str, JsonValue] = {
        "sync_id": str(sync.id),
        "connection_id": str(connection.id),
        "provider": connection.provider,
        "folder": [year_folder, ref_folder],
        "documents": [
            {"document_id": str(d.id), "version": d.version, "file_name": n}
            for d, n in zip(docs, names, strict=True)
        ],
    }
    summary = copy.DRIVES["approval_summary"].format(
        count=len(docs), ref=shipment_ref, provider=provider
    )
    return await approvals.propose(
        ProposalCreate(
            automation=AutomationKey.DOCUMENT_DRAFTING,
            action_type=ActionType.SAVE_TO_DRIVE,
            summary=summary[:300],
            subject_type=SubjectType.SHIPMENT.value,
            subject_id=sync.shipment_id,
            payload=payload,
            reasoning=Reasoning(
                trigger=copy.DRIVES["approval_trigger_person"]
                if trigger is Provenance.PERSON
                else copy.DRIVES["approval_trigger_final"],
                reasoning=copy.DRIVES["approval_reasoning"].format(provider=provider),
                if_approved=copy.DRIVES["approval_if_approved"].format(
                    files=", ".join(names)[:1500],
                    folder=f"{connection.root_folder_name or provider}/{year_folder}/{ref_folder}",
                ),
            ),
            dedupe_key=dedupe_key,
            trigger_provenance=trigger,
            content_provenance=ContentProvenance.TEMPLATE,
        )
    )


# ---------------------------------------------------------------- the outbox sender


class _SaveDocument(BaseModel):
    document_id: uuid.UUID
    version: int
    file_name: str


class _SavePayload(BaseModel):
    sync_id: uuid.UUID
    connection_id: uuid.UUID
    folder: tuple[str, str]
    documents: list[_SaveDocument]


@dataclass(frozen=True, slots=True)
class _Target:
    account_id: str
    provider: DriveProvider
    root_folder_id: str
    folder_id: str | None
    shipment_id: uuid.UUID


class DriveSaveSender:
    """Carries `approval.save_to_drive` outbox items (an action sender registered in
    `build_action_senders`). No transaction is held across a provider call.

    Idempotent per (sync, document version): a `drive_uploads` row is claimed before the upload;
    an uploaded or refused row is skipped on a retry, and an `uploading` row (an earlier attempt
    whose answer was lost) is looked up on the drive by its name before uploading again. Folders
    are found before they are created, and the shipment folder's id is kept on the sync.
    """

    def __init__(
        self, sessions: SessionMaker, drives: DriveClients, attachments: AttachmentLoader
    ) -> None:
        self._sessions = sessions
        self._drives = drives
        self._attachments = attachments

    @property
    def kinds(self) -> frozenset[str]:
        return frozenset({SAVE_KIND})

    def _ctx(self, tenant_id: uuid.UUID) -> TenantContext:
        return TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)

    async def send(
        self,
        ctx: TenantContext,
        kind: str,
        payload: Mapping[str, JsonValue],
        *,
        idempotency_key: str,
    ) -> SendResult:
        try:
            inner = payload.get("payload")
            data = _SavePayload.model_validate(inner)
        except ValidationError as exc:
            raise SendError("malformed drive save", retryable=False) from exc
        ctx = self._ctx(ctx.tenant_id)
        target = await self._target(ctx, data)
        client = self._drives.get(target.provider)
        if client is None:
            raise SendError("drive provider not available", retryable=False)
        try:
            folder_id = target.folder_id or await self._ensure_folder(ctx, client, target, data)
            uploaded = 0
            for doc in data.documents:
                uploaded += await self._upload(ctx, client, target, folder_id, data, doc)
        except DriveUnavailableError as exc:
            raise SendError(str(exc), retryable=True) from exc
        except DriveRejectedError as exc:
            # The folder couldn't be made (access revoked, root folder gone): a person reconnects
            # or picks another root, then saves again.
            raise SendError(str(exc), retryable=False) from exc
        await self._finish(ctx, data, uploaded)
        return SendResult(provider=None, provider_message_id=f"drive:{data.sync_id}")

    async def _target(self, ctx: TenantContext, data: _SavePayload) -> _Target:
        async with tenant_session(ctx, self._sessions) as s:
            repos = DriveRepositories.on(s)
            sync = await repos.syncs.get(data.sync_id)
            connection = await repos.connections.get_live(data.connection_id)
            if sync is None or sync.connection_id != data.connection_id:
                raise SendError("drive sync not found", retryable=False)
            if (
                connection is None
                or connection.status != DriveConnectionStatus.ACTIVE
                or not connection.root_folder_id
            ):
                raise SendError("drive disconnected", retryable=False)
            return _Target(
                account_id=connection.composio_connection_id,
                provider=DriveProvider(connection.provider),
                root_folder_id=connection.root_folder_id,
                folder_id=sync.folder_id,
                shipment_id=sync.shipment_id,
            )

    async def _ensure_folder(
        self, ctx: TenantContext, client: DriveClient, target: _Target, data: _SavePayload
    ) -> str:
        parent = target.root_folder_id
        for name in data.folder:
            found = await client.find_folder(target.account_id, parent, name)
            parent = found or await client.create_folder(target.account_id, parent, name)
        async with tenant_session(ctx, self._sessions) as s:
            sync = await DriveRepositories.on(s).syncs.get_for_update(data.sync_id)
            if sync is not None and sync.folder_id is None:
                sync.folder_id = parent
        return parent

    async def _upload(
        self,
        ctx: TenantContext,
        client: DriveClient,
        target: _Target,
        folder_id: str,
        data: _SavePayload,
        doc: _SaveDocument,
    ) -> int:
        """1 when this call uploaded (or found) the file, 0 when there was nothing to do."""
        async with tenant_session(ctx, self._sessions) as s:
            repos = DriveRepositories.on(s)
            row = await repos.uploads.claim(
                DriveUpload(
                    id=new_id(),
                    tenant_id=ctx.tenant_id,
                    sync_id=data.sync_id,
                    document_id=doc.document_id,
                    document_version=doc.version,
                    status=DriveUploadStatus.UPLOADING.value,
                )
            )
            if row.status != DriveUploadStatus.UPLOADING:
                return 0
            document = await repos.lookups.document(doc.document_id)
            problem: str | None = None
            if (
                document is None
                or document.archived_at is not None
                or document.shipment_id != target.shipment_id
            ):
                problem = "document_unavailable"
            elif document.locked_at is None:
                problem = "not_final"  # drafts are never uploaded
        if problem is not None:
            await self._record(ctx, data.sync_id, doc.document_id, error=problem)
            return 0
        existing = await client.find_file(target.account_id, folder_id, doc.file_name)
        if existing is not None:
            await self._record(ctx, data.sync_id, doc.document_id, file_id=existing)
            return 1
        file = await self._attachments(ctx, doc.document_id)
        if file is None:
            await self._record(ctx, data.sync_id, doc.document_id, error="document_unavailable")
            return 0
        limit = MAX_UPLOAD_BYTES.get(target.provider)
        if limit is not None and len(file.content) > limit:
            await self._record(ctx, data.sync_id, doc.document_id, error="too_large")
            return 0
        try:
            file_id = await client.upload_file(
                target.account_id,
                folder_id,
                name=doc.file_name,
                mime=file.mime_type,
                content=file.content,
            )
        except DriveFileTooLargeError:
            await self._record(ctx, data.sync_id, doc.document_id, error="too_large")
            return 0
        except DriveUnavailableError:
            raise  # the row stays `uploading`: the retry looks for the file first
        except DriveRejectedError:
            await self._record(ctx, data.sync_id, doc.document_id, error="rejected")
            return 0
        await self._record(ctx, data.sync_id, doc.document_id, file_id=file_id)
        return 1

    async def _record(
        self,
        ctx: TenantContext,
        sync_id: uuid.UUID,
        document_id: uuid.UUID,
        *,
        file_id: str | None = None,
        error: str | None = None,
    ) -> None:
        async with tenant_session(ctx, self._sessions) as s:
            row = await DriveRepositories.on(s).uploads.get_pair(sync_id, document_id, lock=True)
            if row is None:  # pragma: no cover - claimed above
                return
            if error is None:
                row.status = DriveUploadStatus.UPLOADED.value
                row.drive_file_id = file_id
                row.error = None
            else:
                row.status = DriveUploadStatus.FAILED.value
                row.error = copy.DRIVES[f"upload_{error}"]

    async def _finish(self, ctx: TenantContext, data: _SavePayload, uploaded: int) -> None:
        async with tenant_session(ctx, self._sessions) as s:
            sync = await DriveRepositories.on(s).syncs.get_for_update(data.sync_id)
            if sync is None:  # pragma: no cover - checked before
                return
            now = clock.now()
            sync.last_synced_at = now
            line = copy.DRIVES["synced"].format(count=uploaded)
            await AuditRepository(s).record(
                ctx,
                action=AuditAction.UPDATE,
                subject_type=SYNC_SUBJECT,
                subject_id=sync.id,
                summary=line,
            )
            await EventRepository(s).append(
                ctx,
                type="drive.synced",
                subject_type=SYNC_SUBJECT,
                subject_id=sync.id,
                payload={
                    "shipment_id": str(sync.shipment_id),
                    "uploaded": uploaded,
                    "line": line,
                },
            )
