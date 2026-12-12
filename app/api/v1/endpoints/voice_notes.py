"""Voice notes (#127, AIA-02) — thin.

Upload a recording (multipart), read it back with its transcript and what AI suggested, type or
correct the transcript (the manual twin), accept or reject each suggestion, archive and restore.
Reads need `trade:read`, writes `trade:write`. `POST …/transcribe` needs the `voice_notes` AI
switch (409 `ai_feature_disabled` when it is off).
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Header, Query, Response, UploadFile, status
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from app.api.deps import require, require_ai
from app.api.deps.voice_notes import get_voice_note_service
from app.api.screens import screens
from app.api.uploads import read_capped
from app.core.ai_features import AIFeature
from app.core.http import etag_for, parse_if_match
from app.core.owner_channel_constants import VoiceNoteOrigin, VoiceNoteStatus
from app.core.permissions import Permission
from app.core.subjects import SubjectType
from app.schemas.voice_note import (
    VoiceListQuery,
    VoiceNotePage,
    VoiceNoteRead,
    VoiceNoteUpdate,
    VoiceNoteUpload,
    VoiceProposalAccept,
    VoiceProposalReject,
)
from app.services.voice_service import MAX_BYTES, UploadedAudio, VoiceNoteService

READ = [Depends(require(Permission.TRADE_READ))]
WRITE = [Depends(require(Permission.TRADE_WRITE))]
SCREENS = screens("AIA-02")
ITEM = "/{voice_note_id}"
PROPOSAL = ITEM + "/proposals/{proposal_id}"

Limit = Annotated[int | None, Query(ge=1, le=200)]
IfMatch = Annotated[str | None, Header()]
Service = Annotated[VoiceNoteService, Depends(get_voice_note_service)]

router = APIRouter(prefix="/voice-notes", tags=["voice-notes"])


def _etag(response: Response, note: VoiceNoteRead) -> VoiceNoteRead:
    response.headers["ETag"] = etag_for(note.version)
    return note


@router.get(
    "",
    response_model=VoiceNotePage,
    dependencies=READ,
    summary="Voice notes, newest first",
    openapi_extra=SCREENS,
)
async def list_voice_notes(
    service: Service,
    q: Annotated[str | None, Query(max_length=200, description="Words in the transcript")] = None,
    origin: VoiceNoteOrigin | None = None,
    status_: Annotated[VoiceNoteStatus | None, Query(alias="status")] = None,
    include_archived: bool = False,
    cursor: str | None = None,
    limit: Limit = None,
) -> VoiceNotePage:
    page = await service.list(
        VoiceListQuery(q=q, origin=origin, status=status_, include_archived=include_archived),
        cursor=cursor,
        limit=limit,
    )
    return VoiceNotePage(items=page.items, next_cursor=page.next_cursor)


@router.get(
    ITEM,
    response_model=VoiceNoteRead,
    dependencies=READ,
    summary="A voice note with its transcript, suggestions and a short-lived audio link",
    openapi_extra=SCREENS,
)
async def get_voice_note(
    voice_note_id: uuid.UUID, response: Response, service: Service
) -> VoiceNoteRead:
    return _etag(response, await service.get(voice_note_id))


@router.post(
    "",
    response_model=VoiceNoteRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=WRITE,
    summary="Upload a voice note (transcription is queued when Voice notes is on)",
    openapi_extra=SCREENS,
)
async def upload_voice_note(
    response: Response,
    service: Service,
    file: Annotated[UploadFile, File(description="OGG/Opus, M4A, MP3, WAV or WebM, up to 25 MB")],
    duration_seconds: Annotated[Decimal, Form(description="Length in seconds, up to 1200")],
    language: Annotated[str | None, Form(max_length=35, description="BCP 47, if known")] = None,
    subject_type: Annotated[SubjectType | None, Form()] = None,
    subject_id: Annotated[uuid.UUID | None, Form()] = None,
) -> VoiceNoteRead:
    """201 with `status: stored`. 413 `voice_note_too_large` (> 25 MB), 415
    `voice_note_unsupported_type`, 422 `voice_note_too_long` (> 20 minutes)."""
    try:
        meta = VoiceNoteUpload(
            duration_seconds=duration_seconds,
            language=language or None,
            subject_type=subject_type,
            subject_id=subject_id,
        )
    except ValidationError as exc:
        raise RequestValidationError(
            [{**e, "loc": ("body", *e["loc"])} for e in exc.errors(include_url=False)]
        ) from None
    data = await read_capped(file, MAX_BYTES)
    note = await service.upload(UploadedAudio(file.filename, file.content_type, data), meta)
    return _etag(response, note)


@router.post(
    ITEM + "/transcribe",
    response_model=VoiceNoteRead,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[*WRITE, Depends(require_ai(AIFeature.VOICE_NOTES))],
    summary="Transcribe a stored voice note with AI (queued)",
    openapi_extra=SCREENS,
)
async def transcribe_voice_note(
    voice_note_id: uuid.UUID, response: Response, service: Service
) -> VoiceNoteRead:
    """409 `ai_feature_disabled` with Voice notes off (type the note instead), `voice_note_busy`,
    `voice_note_transcribed`, `voice_note_archived`."""
    return _etag(response, await service.request_transcription(voice_note_id))


@router.patch(
    ITEM,
    response_model=VoiceNoteRead,
    dependencies=WRITE,
    summary="Type or correct the transcript, or link the note to a record",
    openapi_extra=SCREENS,
)
async def update_voice_note(
    voice_note_id: uuid.UUID,
    body: VoiceNoteUpdate,
    response: Response,
    service: Service,
    if_match: IfMatch = None,
) -> VoiceNoteRead:
    """A typed transcript sets `transcript.edited_by_person`; works with AI off."""
    note = await service.update(voice_note_id, body, expected_version=parse_if_match(if_match))
    return _etag(response, note)


@router.post(
    PROPOSAL + "/accept",
    response_model=VoiceNoteRead,
    dependencies=WRITE,
    summary="Accept a suggestion: it becomes a task, a note, an approval or a Purser question",
    openapi_extra=SCREENS,
)
async def accept_voice_proposal(
    voice_note_id: uuid.UUID,
    proposal_id: uuid.UUID,
    body: VoiceProposalAccept,
    response: Response,
    service: Service,
) -> VoiceNoteRead:
    """Memories and replies wait in Approvals (`confirm_memory`, `send_message` flagged
    `voice_origin`). 409 `voice_proposal_decided`; 422 `voice_proposal_needs_record`,
    `voice_reply_needs_party`, `voice_reply_no_contact`."""
    return _etag(response, await service.accept(voice_note_id, proposal_id, body))


@router.post(
    PROPOSAL + "/reject",
    response_model=VoiceNoteRead,
    dependencies=WRITE,
    summary="Reject a suggestion, with an optional reason",
    openapi_extra=SCREENS,
)
async def reject_voice_proposal(
    voice_note_id: uuid.UUID,
    proposal_id: uuid.UUID,
    body: VoiceProposalReject,
    response: Response,
    service: Service,
) -> VoiceNoteRead:
    return _etag(response, await service.reject(voice_note_id, proposal_id, body))


@router.post(
    ITEM + "/archive",
    response_model=VoiceNoteRead,
    dependencies=WRITE,
    summary="Archive a voice note (never deleted)",
    openapi_extra=SCREENS,
)
async def archive_voice_note(
    voice_note_id: uuid.UUID, response: Response, service: Service
) -> VoiceNoteRead:
    return _etag(response, await service.archive(voice_note_id))


@router.post(
    ITEM + "/restore",
    response_model=VoiceNoteRead,
    dependencies=WRITE,
    summary="Restore an archived voice note",
    openapi_extra=SCREENS,
)
async def restore_voice_note(
    voice_note_id: uuid.UUID, response: Response, service: Service
) -> VoiceNoteRead:
    return _etag(response, await service.restore(voice_note_id))
