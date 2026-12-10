"""AI suggestions (#179, ADR 0080 amendment "Compliance assistance and AI suggestions").

An AI twin never writes its answer into a record: it creates a suggestion here, with the evidence
it was read from, and a person accepts or dismisses it. Accepting calls the applier the twin
registered for the subject type (`register_applier`), in the same transaction, so the record and
the suggestion change together or not at all. Nothing here can "clear" a screening hit or make a
code "final": the only outcomes are a person's accept or dismiss, or a newer suggestion
superseding an open one.

Appliers receive the request's `If-Match` header unparsed: an applier that writes a versioned
record parses it (`parse_if_match`) and checks the version itself.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from decimal import Decimal
from typing import Protocol

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.db.session import DbSession
from app.models.ai_suggestion import AISuggestion, AISuggestionStatus
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.ai_suggestion import AISuggestionRepository
from app.schemas.ai_suggestion import (
    AISuggestionCreate,
    AISuggestionDismiss,
    AISuggestionRead,
)
from app.schemas.pagination import Page

T = copy.AI_SUGGESTIONS


class SuggestionApplier(Protocol):
    """Writes an accepted suggestion to its record, in the caller's transaction. Raise an
    `AppError` (404, 409, 412, 422...) to refuse: the suggestion then stays open."""

    async def __call__(
        self,
        session: DbSession,
        ctx: TenantContext,
        suggestion: AISuggestionRead,
        *,
        if_match: str | None,
    ) -> None: ...


_APPLIERS: dict[str, SuggestionApplier] = {}


def register_applier(subject_type: str, applier: SuggestionApplier) -> None:
    """Called once by the twin that owns `subject_type` (at import). A second, different
    applier for the same subject type is a programming error."""
    existing = _APPLIERS.get(subject_type)
    if existing is not None and existing is not applier:
        raise ValueError(f"an applier for {subject_type!r} is already registered")
    _APPLIERS[subject_type] = applier


def unregister_applier(subject_type: str) -> None:
    """Tests only."""
    _APPLIERS.pop(subject_type, None)


def appliers() -> Mapping[str, SuggestionApplier]:
    return dict(_APPLIERS)


def _code(error: type[ConflictError | UnprocessableError], key: str, **values: object) -> Exception:
    return error(T[key].format(**values), details={"code": f"ai_suggestion_{key}", **values})


def _read(row: AISuggestion) -> AISuggestionRead:
    return AISuggestionRead.model_validate(
        {
            "id": row.id,
            "subject_type": row.subject_type,
            "subject_id": row.subject_id,
            "field": row.field,
            "suggested_value": row.suggested_value,
            "evidence": row.evidence,
            "confidence": row.confidence,
            "ai_run_id": row.ai_run_id,
            "job": row.job,
            "status": row.status,
            "status_label": copy.AI_SUGGESTION_STATUS_LABELS[row.status],
            "decided_by": row.decided_by,
            "decided_at": row.decided_at,
            "decision_reason": row.decision_reason,
            "created_at": row.created_at,
        }
    )


class AISuggestionService:
    def __init__(
        self,
        ctx: TenantContext,
        session: DbSession,
        *,
        suggestions: AISuggestionRepository,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._s = session
        self._suggestions = suggestions
        self._audit = audit
        self._events = events

    # ------------------------------------------------------------ create (twins only)

    async def create(self, data: AISuggestionCreate) -> AISuggestionRead:
        """A new open suggestion. Refused without evidence (422
        `ai_suggestion_evidence_required`), with a confidence outside [0, 1] (422
        `ai_suggestion_confidence_invalid`) or on a subject kind that is neither a known record
        kind nor has an applier (422 `ai_suggestion_subject_unknown`). An open suggestion for the
        same record and field becomes `superseded`."""
        if not data.evidence or any(not item for item in data.evidence):
            raise _code(UnprocessableError, "evidence_required")
        if not Decimal(0) <= data.confidence <= Decimal(1):
            raise _code(UnprocessableError, "confidence_invalid")
        known = {s.value for s in SubjectType}
        if data.subject_type not in known and data.subject_type not in _APPLIERS:
            raise _code(UnprocessableError, "subject_unknown", subject_type=data.subject_type)
        superseded = await self._suggestions.supersede_open(
            subject_type=data.subject_type, subject_id=data.subject_id, field=data.field
        )
        row = await self._suggestions.add(
            AISuggestion(
                tenant_id=self._ctx.tenant_id,
                subject_type=data.subject_type,
                subject_id=data.subject_id,
                field=data.field,
                suggested_value=data.suggested_value,
                evidence=data.evidence,
                confidence=data.confidence.quantize(Decimal("0.0001")),
                ai_run_id=data.ai_run_id,
                job=data.job,
                status=AISuggestionStatus.OPEN.value,
            )
        )
        await self._suggestions.refresh(row)
        await self._events.append(
            self._ctx,
            type="ai_suggestion.created",
            subject_type=row.subject_type,
            subject_id=row.subject_id,
            payload={
                "ai_suggestion_id": str(row.id),
                "field": row.field,
                "job": row.job,
                "superseded": [str(i) for i in superseded],
            },
        )
        return _read(row)

    # ------------------------------------------------------------ read

    async def list(
        self,
        *,
        subject_type: str | None,
        subject_id: uuid.UUID | None,
        status: AISuggestionStatus | None,
        cursor: str | None,
        limit: int | None,
    ) -> Page[AISuggestionRead]:
        rows, next_cursor = await self._suggestions.search(
            subject_type=subject_type,
            subject_id=subject_id,
            status=status.value if status else None,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=[_read(r) for r in rows], next_cursor=next_cursor)

    # ------------------------------------------------------------ decide (a person)

    async def accept(self, suggestion_id: uuid.UUID, *, if_match: str | None) -> AISuggestionRead:
        """404 `ai_suggestion_not_found`; 409 `ai_suggestion_already_decided` (checked before the
        applier, so a repeat never reaches the record); 409 `ai_suggestion_no_applier`; then
        whatever the applier refuses with (e.g. 412 on a stale `If-Match`)."""
        row = await self._open(suggestion_id)
        applier = _APPLIERS.get(row.subject_type)
        if applier is None:
            raise _code(ConflictError, "no_applier", subject_type=row.subject_type)
        await applier(self._s, self._ctx, _read(row), if_match=if_match)
        return await self._decide(row, AISuggestionStatus.ACCEPTED, None)

    async def dismiss(
        self, suggestion_id: uuid.UUID, data: AISuggestionDismiss
    ) -> AISuggestionRead:
        """404 `ai_suggestion_not_found`; 409 `ai_suggestion_already_decided`. Nothing on the
        record changes; the reason is kept."""
        row = await self._open(suggestion_id)
        return await self._decide(row, AISuggestionStatus.DISMISSED, data.reason)

    async def _open(self, suggestion_id: uuid.UUID) -> AISuggestion:
        row = await self._suggestions.get_for_update(suggestion_id)
        if row is None:
            raise NotFoundError(
                T["not_found"],
                details={"code": "ai_suggestion_not_found"},
                context={"ai_suggestion_id": str(suggestion_id)},
            )
        if row.status != AISuggestionStatus.OPEN.value:
            raise _code(ConflictError, "already_decided", status=row.status)
        return row

    async def _decide(
        self, row: AISuggestion, status: AISuggestionStatus, reason: str | None
    ) -> AISuggestionRead:
        row.status = status.value
        row.decided_by = self._ctx.actor_id
        row.decided_at = clock.now()
        row.decision_reason = reason
        await self._suggestions.flush()
        await self._suggestions.refresh(row)
        verb = "accepted" if status is AISuggestionStatus.ACCEPTED else "dismissed"
        await self._audit.record(
            self._ctx,
            action=(AuditAction.APPROVE if verb == "accepted" else AuditAction.REJECT).value,
            subject_type=row.subject_type,
            subject_id=row.subject_id,
            summary=T[verb].format(subject_type=row.subject_type, field=row.field or "").strip(),
            changes={
                "ai_suggestion_id": str(row.id),
                "field": row.field,
                "status": row.status,
                "reason": reason,
            },
            ai_run_id=row.ai_run_id,
        )
        await self._events.append(
            self._ctx,
            type=f"ai_suggestion.{verb}",
            subject_type=row.subject_type,
            subject_id=row.subject_id,
            payload={"ai_suggestion_id": str(row.id), "field": row.field, "reason": reason},
        )
        return _read(row)
