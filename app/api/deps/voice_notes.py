"""#127 voice notes API: the request-scoped service and where accepted suggestions go."""

from __future__ import annotations

from datetime import timedelta

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import (
    DB,
    approval_settings,
    get_ai_feature_service,
    get_comment_service,
    get_current_user,
    get_memory_index,
    get_object_storage,
    get_queue,
    get_subject_access,
    get_task_service,
    get_tenant_context,
    get_upload_scanner,
)
from app.clients.queue.base import TaskQueue
from app.clients.scanning.base import VirusScanner
from app.clients.storage.base import ObjectStorage
from app.core.config import get_settings
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.ai_feature import AIFeatureSettingRepository
from app.repositories.approval import ApprovalRepositories
from app.repositories.memory import MemoryItemRepository
from app.repositories.party import PartyRepository
from app.repositories.product import ProductRepository
from app.repositories.purser import PurserConversationRepository, PurserLookupRepository
from app.repositories.voice_note import (
    VoiceLookupRepository,
    VoiceNoteProposalRepository,
    VoiceNoteRepository,
)
from app.schemas.auth import CurrentUser
from app.services.ai_feature_service import AIFeatureService
from app.services.approval_service import ApprovalService
from app.services.comment_service import CommentService
from app.services.memory_index import MemoryIndex
from app.services.memory_service import MemoryService
from app.services.subject_access import SubjectAccess
from app.services.task_service import TaskService
from app.services.voice_service import (
    AcceptTargets,
    VoiceNoteService,
    VoiceRepositories,
    VoiceSettings,
)


def get_voice_note_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    access: SubjectAccess = Depends(get_subject_access),
    storage: ObjectStorage = Depends(get_object_storage),
    scanner: VirusScanner = Depends(get_upload_scanner),
    queue: TaskQueue = Depends(get_queue),
    features: AIFeatureService = Depends(get_ai_feature_service),
    tasks: TaskService = Depends(get_task_service),
    comments: CommentService = Depends(get_comment_service),
    index: MemoryIndex | None = Depends(get_memory_index),
) -> VoiceNoteService:
    """Accepting a suggestion writes through the service that owns the record: tasks, comments,
    memories (proposed, confirmed in Approvals) and approvals, all in this transaction."""
    approvals = ApprovalService(ctx, ApprovalRepositories.on(db), settings=approval_settings())
    memory = MemoryService(
        ctx,
        MemoryItemRepository(db),
        PartyRepository(db),
        ProductRepository(db),
        AuditRepository(db),
        EventRepository(db),
        index=index,
        settler=approvals,
        features=AIFeatureSettingRepository(db),
    )
    return VoiceNoteService(
        ctx,
        current,
        VoiceRepositories(
            notes=VoiceNoteRepository(db),
            proposals=VoiceNoteProposalRepository(db),
            lookups=VoiceLookupRepository(db),
            parties=PartyRepository(db),
            contacts=PurserLookupRepository(db),
            conversations=PurserConversationRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        access,
        storage,
        scanner,
        queue,
        features,
        VoiceSettings(signed_url_ttl=timedelta(seconds=get_settings().document_signed_url_ttl_s)),
        AcceptTargets(tasks=tasks, comments=comments, approvals=approvals, memory=memory),
    )
