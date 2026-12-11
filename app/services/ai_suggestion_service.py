"""AI suggestions (#179, ADR 0080 amendment "Compliance assistance and AI suggestions").

An AI twin never writes its answer into a record: it creates a suggestion here, with the evidence
it was read from, and a person accepts or dismisses it. Accepting calls the applier the twin
registered for the subject type (`register_applier`), in the same transaction, so the record and
the suggestion change together or not at all.

Permissions follow the subject type: the twin registers the permission that decides (accept,
dismiss) and the one that reads its suggestions. A subject type without a registration uses the
subject registry's write/read permissions (`app.core.subjects`), else `trade:write`/`trade:read`.
Lists hold only the subject types the caller may read; a suggestion the caller can't read is
404, one they can read but not decide is 403. Nothing here can "clear" a screening hit or make a
code "final": the only outcomes are a person's accept or dismiss, or a newer suggestion
superseding an open one.

Appliers receive the request's `If-Match` header unparsed: an applier that writes a versioned
record parses it (`parse_if_match`) and checks the version itself.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from pydantic import ValidationError

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.permissions import Permission
from app.core.rules_constants import LCRole
from app.core.subjects import SUBJECTS, SubjectType
from app.core.tenancy import TenantContext
from app.db.session import DbSession
from app.models.ai_suggestion import AISuggestion, AISuggestionStatus
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.ai_suggestion import AISuggestionRepository
from app.schemas.ai_suggestion import (
    AISuggestionCreate,
    AISuggestionDismiss,
    AISuggestionRead,
    EvidenceItem,
)
from app.schemas.pagination import Page

T = copy.AI_SUGGESTIONS
# --- #200: what reading an import LC needs (ADR 0397 §6).
_IMPORT_LC_READ = frozenset({Permission.TRADE_READ, Permission.FINANCE_READ})


class SuggestionApplier(Protocol):
    """Writes an accepted suggestion to its record, in the caller's transaction.

    An applier calls the owning module's normal service method for the change (the same one the
    record's own endpoint uses), so approvals, the outbox, entity scope, audit and `If-Match` /
    `ensure_version` all apply exactly as for a person's edit. It never writes models or tables
    directly. Raise an `AppError` (404, 409, 412, 422...) to refuse: the suggestion stays open."""

    async def __call__(
        self,
        session: DbSession,
        ctx: TenantContext,
        suggestion: AISuggestionRead,
        *,
        if_match: str | None,
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class SubjectRule:
    """Who decides and who reads the suggestions on one subject type."""

    decide: Permission
    read: Permission
    applier: SuggestionApplier | None = None


_RULES: dict[str, SubjectRule] = {}
_DEFAULT = SubjectRule(decide=Permission.TRADE_WRITE, read=Permission.TRADE_READ)


def register_applier(
    subject_type: str,
    applier: SuggestionApplier,
    *,
    decide: Permission,
    read: Permission,
) -> None:
    """Called once by the twin that owns `subject_type` (at import): its applier and the
    permissions to decide and to read its suggestions (finance subjects `finance:write` /
    `finance:read`, screening `screening:decide`...). A second, different registration for the
    same subject type is a programming error."""
    rule = SubjectRule(decide=decide, read=read, applier=applier)
    existing = _RULES.get(subject_type)
    if existing is not None and existing != rule:
        raise ValueError(f"an applier for {subject_type!r} is already registered")
    _RULES[subject_type] = rule


def unregister_applier(subject_type: str) -> None:
    """Tests only."""
    _RULES.pop(subject_type, None)


def appliers() -> Mapping[str, SuggestionApplier]:
    return {k: r.applier for k, r in _RULES.items() if r.applier is not None}


def rule_for(subject_type: str) -> SubjectRule:
    """The registered rule, else the subject registry's write/read permissions, else trade."""
    if subject_type in _RULES:
        return _RULES[subject_type]
    if subject_type in {s.value for s in SubjectType}:
        spec = SUBJECTS.get(SubjectType(subject_type))
        if spec is not None:
            return SubjectRule(decide=spec.write, read=spec.read)
    return _DEFAULT


def known_subject_types() -> set[str]:
    return {s.value for s in SubjectType} | set(_RULES)


def readable_subject_types(permissions: frozenset[Permission]) -> list[str]:
    return sorted(t for t in known_subject_types() if rule_for(t).read in permissions)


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
        permissions: frozenset[Permission] = frozenset(),
    ) -> None:
        self._ctx = ctx
        self._permissions = permissions
        self._s = session
        self._suggestions = suggestions
        self._audit = audit
        self._events = events

    # ------------------------------------------------------------ create (twins only)

    async def create(self, data: AISuggestionCreate) -> AISuggestionRead:
        """A new open suggestion. Refused without evidence (422
        `ai_suggestion_evidence_required`), with an evidence item that names no source or has
        neither a quote nor a locator (422 `ai_suggestion_evidence_invalid`), with a confidence outside [0, 1] (422
        `ai_suggestion_confidence_invalid`) or on a subject kind that is neither a known record
        kind nor has an applier (422 `ai_suggestion_subject_unknown`). An open suggestion for the
        same record and field becomes `superseded`."""
        if not data.evidence:
            raise _code(UnprocessableError, "evidence_required")
        try:
            evidence = [
                EvidenceItem.model_validate(item).model_dump(mode="json", exclude_none=True)
                for item in data.evidence
            ]
        except ValidationError:
            raise _code(UnprocessableError, "evidence_invalid") from None
        if not Decimal(0) <= data.confidence <= Decimal(1):
            raise _code(UnprocessableError, "confidence_invalid")
        if data.subject_type not in known_subject_types():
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
                evidence=evidence,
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
        """Only the subject types the caller may read (none: an empty page)."""
        readable = readable_subject_types(self._permissions)
        if subject_type is not None:
            readable = [t for t in readable if t == subject_type]
        if not readable:
            return Page(items=[], next_cursor=None)
        rows, next_cursor = await self._suggestions.search(
            subject_types=readable,
            subject_id=subject_id,
            status=status.value if status else None,
            cursor=cursor,
            limit=limit,
            hidden_lc_role=(
                None if self._permissions >= _IMPORT_LC_READ else LCRole.APPLICANT.value
            ),
        )
        return Page(items=[_read(r) for r in rows], next_cursor=next_cursor)

    # ------------------------------------------------------------ decide (a person)

    async def accept(self, suggestion_id: uuid.UUID, *, if_match: str | None) -> AISuggestionRead:
        """404 `ai_suggestion_not_found` (also when the caller can't read the subject type); 403
        without the subject type's decide permission; 409 `ai_suggestion_already_decided`
        (checked before the applier, so a repeat never reaches the record); 409
        `ai_suggestion_no_applier`; then whatever the applier refuses with (e.g. 412 on a stale
        `If-Match`)."""
        row = await self._open(suggestion_id)
        applier = rule_for(row.subject_type).applier
        if applier is None:
            raise _code(ConflictError, "no_applier", subject_type=row.subject_type)
        await applier(self._s, self._ctx, _read(row), if_match=if_match)
        return await self._decide(row, AISuggestionStatus.ACCEPTED, None)

    async def dismiss(
        self, suggestion_id: uuid.UUID, data: AISuggestionDismiss
    ) -> AISuggestionRead:
        """404 `ai_suggestion_not_found`; 403 without the subject type's decide permission; 409
        `ai_suggestion_already_decided`. Nothing on the record changes; the reason is kept."""
        row = await self._open(suggestion_id)
        return await self._decide(row, AISuggestionStatus.DISMISSED, data.reason)

    async def _open(self, suggestion_id: uuid.UUID) -> AISuggestion:
        row = await self._suggestions.get_for_update(suggestion_id)
        rule = rule_for(row.subject_type) if row is not None else None
        if row is not None and rule is not None:
            rule = await self._lc_rule(row, rule)
        if row is None or rule is None or rule.read not in self._permissions:
            raise NotFoundError(
                T["not_found"],
                details={"code": "ai_suggestion_not_found"},
                context={"ai_suggestion_id": str(suggestion_id)},
            )
        decide = rule.decide
        if decide not in self._permissions:
            raise PermissionDeniedError(
                "You don't have permission to do that.",
                details={"code": "ai_suggestion_forbidden"},
                context={"permission": decide.value, "subject_type": row.subject_type},
            )
        if row.status != AISuggestionStatus.OPEN.value:
            raise _code(ConflictError, "already_decided", status=row.status)
        return row

    # --- #200 role-aware LC suggestions: an import (applicant) LC is finance's (ADR 0397 §6), so
    # its suggestions need finance:read to see and finance:write to decide; export LCs keep the
    # subject registry's trade permissions.
    async def _lc_rule(self, row: AISuggestion, rule: SubjectRule) -> SubjectRule | None:
        if row.subject_type != SubjectType.LETTER_OF_CREDIT.value:
            return rule
        if await self._suggestions.lc_role(row.subject_id) != LCRole.APPLICANT.value:
            return rule
        if not self._permissions >= _IMPORT_LC_READ:
            return None
        return SubjectRule(
            decide=Permission.FINANCE_WRITE, read=Permission.FINANCE_READ, applier=rule.applier
        )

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
