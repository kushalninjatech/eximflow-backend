"""Keep in sync (ADR 0418): a new final version of a synced shipment's document is proposed for
upload to the shipment's drive folder.

An in-transaction event hook (ADR 0076) on `document.finalized` and `document.issued` (the two
ways a document becomes final, ADR 0095): for each sync of the document's shipment that keeps in
sync, on a live, active connection with a root folder, it proposes `save_to_drive` for that one
version (deduplicated per sync and version, and skipped once the version was uploaded). The
workspace's policy decides whether a person approves it; nothing is uploaded here. A rolled-back
finalisation proposes nothing; a failing hook never fails the finalisation.
"""

from __future__ import annotations

from typing import Final

from app.core.logging import get_logger
from app.core.provenance import Provenance
from app.core.tenancy import TenantContext
from app.models.audit import DomainEvent
from app.models.drive import DriveConnectionStatus
from app.repositories import event_hooks
from app.repositories.approval import ApprovalRepositories
from app.repositories.drive import DriveRepositories, FinalDocument
from app.repositories.event_hooks import HookScope
from app.services.approval_service import ApprovalService, ApprovalSettings
from app.services.drive_service import propose_save

log = get_logger("drives.hooks")

HOOK_NAME = "drives.keep_in_sync"
EVENT_TYPES: Final = frozenset({"document.finalized", "document.issued"})


async def on_document_final(scope: HookScope, ctx: TenantContext, event: DomainEvent) -> None:
    if event.subject_id is None:
        return
    repos = scope.repo(DriveRepositories.on)
    document = await repos.lookups.document(event.subject_id)
    if (
        document is None
        or document.shipment_id is None
        or document.locked_at is None
        or document.archived_at is not None
    ):
        return
    syncs = await repos.syncs.enabled_for_shipment(document.shipment_id)
    if not syncs:
        return
    shipment = await repos.lookups.shipment(document.shipment_id)
    if shipment is None:
        return
    final = FinalDocument(
        document.id,
        document.version,
        document.document_type_code,
        document.doc_number,
        document.mime_type,
        document.size_bytes,
    )
    approvals = ApprovalService(
        ctx, scope.repo(ApprovalRepositories.on), settings=ApprovalSettings.from_config()
    )
    for sync in syncs:
        connection = await repos.connections.get_live(sync.connection_id)
        if (
            connection is None
            or connection.status != DriveConnectionStatus.ACTIVE
            or not connection.root_folder_id
        ):
            continue
        if await repos.uploads.get_pair(sync.id, document.id) is not None:
            continue
        await propose_save(
            approvals,
            sync,
            connection,
            shipment.ref,
            shipment.created_at.year,
            [final],
            trigger=Provenance.DETERMINISTIC,
            dedupe_key=f"drive:{sync.id}:{document.id}",
        )
        log.info("drive_save_proposed", sync_id=str(sync.id), document_id=str(document.id))


def install() -> None:
    """Called at app and worker start-up (idempotent)."""
    event_hooks.register(HOOK_NAME, EVENT_TYPES, on_document_final)
