"""The Document review screen's fields: read them grouped with evidence, confirm or correct them,
and (for the extraction workflow) write what an AI reader produced (BUILD_PROMPT §8.2, §9.3, §9.4,
hard rule 5).

Every confirmation or correction writes a `field_corrections` row with the AI's value and
provenance (for recalibration and golden sets), an audit entry and a domain event, in the same
transaction. Values of sensitive fields (bank accounts) are never copied into the audit log.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from decimal import Decimal
from typing import Any

from pydantic import JsonValue

from app.core import clock, copy
from app.core.approval_constants import AutomationKey, FeedbackKind
from app.core.constants import AuditAction
from app.core.document_constants import (
    FieldDataType,
    FieldFeedbackKind,
    FieldGroup,
    FieldNormalizer,
    FieldStatus,
)
from app.core.evidence import EvidenceMatch, find_evidence
from app.core.exceptions import (
    NotFoundError,
    PreconditionFailedError,
    PreconditionRequiredError,
    ValidationFailedError,
)
from app.core.field_normalizers import NormalizationError, normalize
from app.core.field_status import (
    ai_may_overwrite,
    initial_status,
    status_after_confirm,
    status_after_correct,
)
from app.core.http import ensure_version
from app.core.shadow import ShadowJob
from app.core.tenancy import TenantContext
from app.db.field_encryption import get_field_cipher, value_aad
from app.models.approval import Feedback
from app.models.document import (
    CanonicalField,
    Document,
    DocumentField,
    FieldCorrection,
    FieldEvidence,
)
from app.repositories.cost_documents import CostDocumentRepository
from app.repositories.document import DocumentRepositories
from app.schemas.document import (
    BoxRead,
    DocumentFieldsRead,
    EvidenceRead,
    ExtractedEvidenceIn,
    ExtractedFieldIn,
    ExtractionWriteResult,
    FieldCorrectionIn,
    FieldGroupRead,
    FieldRead,
    FieldRef,
    FieldSummary,
)
from app.schemas.shadow import ExtractionShadowOutput, ShadowField, ShadowRunCreate
from app.services.cost_visibility import ensure_document_visible
from app.services.document_guards import ensure_writable
from app.services.document_render_service import words_from_json
from app.services.shadow.sink import ShadowSink

SUBJECT = "document"
# Where encrypted shadow values live (their AAD binds them to it, ADR 0067).
SHADOW_TABLE = "shadow_runs"
SHADOW_COLUMN = "output"
# Feedback rows about one extracted field (ADR 0042).
FIELD_SUBJECT = "document_field"
_GROUP_ORDER = {g: n for n, g in enumerate(FieldGroup)}


def field_feedback(correction: FieldCorrection, *, sensitive: bool) -> Feedback:
    """The `feedback` row mirroring a field confirmation/correction (ADR 0042), so learning reads
    one table. Sensitive values (bank details) stay only in `field_corrections`."""
    diff: dict[str, Any] = {
        "document_id": str(correction.document_id),
        "field_key": correction.field_key,
        "row_index": correction.row_index,
        "previous_status": correction.previous_status,
        "confidence": format(correction.confidence, "f")
        if correction.confidence is not None
        else None,
        "model": correction.model,
        "prompt_version": correction.prompt_version,
    }
    if sensitive:
        diff["sensitive"] = True
    else:
        diff |= {
            "previous_value": correction.previous_value,
            "new_value": correction.new_value,
            "previous_normalized": correction.previous_normalized,
            "new_normalized": correction.new_normalized,
        }
    return Feedback(
        tenant_id=correction.tenant_id,
        subject_type=FIELD_SUBJECT,
        subject_id=correction.document_field_id,
        kind=(
            FeedbackKind.FIELD_CONFIRMED
            if correction.kind == FieldFeedbackKind.CONFIRM.value
            else FeedbackKind.FIELD_CORRECTED
        ).value,
        diff={k: v for k, v in diff.items() if v is not None},
        reason=correction.reason,
        user_id=correction.actor_id,
        automation=AutomationKey.DOCUMENT_READING.value,
        ai_run_id=correction.ai_run_id,
        field_correction_id=correction.id,
    )


def _as_float(value: Decimal | None) -> float | None:
    return float(value) if value is not None else None


def _field_label(registry: CanonicalField, row_index: int | None) -> str:
    return registry.label if row_index is None else f"{registry.label} (row {row_index + 1})"


def mask(value: str | None) -> str | None:
    """Bank details for people without finance access: only the last four characters show."""
    if value is None:
        return None
    tail = "".join(c for c in value if c.isalnum())[-4:]
    return "\u2022\u2022\u2022\u2022" + (f" {tail}" if len(tail) == 4 else "")


def _str(value: uuid.UUID | None) -> str | None:
    return str(value) if value is not None else None


def _runs_key(run_ids: list[uuid.UUID]) -> str:
    """One shadow run per reading: the AI runs that produced it identify it."""
    return ",".join(str(r) for r in run_ids)[:150] or "manual"


def _audit_key(key: str, row_index: int | None) -> str:
    return key if row_index is None else f"{key}[{row_index}]"


class DocumentFieldService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: DocumentRepositories,
        *,
        reveal_sensitive: bool = False,
        costs_visible: bool = True,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._reveal = reveal_sensitive
        self._costs_visible = costs_visible

    # ---------------------------------------------------------------- read

    async def get_fields(self, document_id: uuid.UUID) -> DocumentFieldsRead:
        doc = await self._require_document(document_id)
        rows = await self._r.fields.for_document(doc.id)
        doc_type = await self._r.types.get_by_code(doc.document_type_code)
        expected = list(doc_type.expected_fields) if doc_type else []
        registry = await self._r.fields_registry.by_keys(
            {f.field_key for f in rows} | set(expected)
        )
        evidence = await self._r.evidence.for_fields(f.id for f in rows)
        reads = sorted(
            (self._read(f, registry[f.field_key], evidence[f.id]) for f in rows),
            key=lambda f: (
                _GROUP_ORDER[f.field_group],
                registry[f.key].sort_order,
                -1 if f.row_index is None else f.row_index,
            ),
        )
        grouped: dict[FieldGroup, list[FieldRead]] = defaultdict(list)
        for read in reads:
            grouped[read.field_group].append(read)
        groups = [
            FieldGroupRead(
                group=group,
                label=copy.FIELD_GROUPS[group.value],
                lowest_confidence=min(
                    (f.confidence for f in fields if f.confidence is not None), default=None
                ),
                fields=fields,
            )
            for group, fields in sorted(grouped.items(), key=lambda kv: _GROUP_ORDER[kv[0]])
        ]
        present = {f.field_key for f in rows}
        missing = [
            FieldRef(key=k, label=registry[k].label)
            for k in expected
            if k not in present and k in registry and not registry[k].is_row_field
        ]
        return DocumentFieldsRead(
            document_id=doc.id,
            document_type_code=doc.document_type_code,
            summary=self._summary(reads),
            groups=groups,
            missing=missing,
        )

    @staticmethod
    def _summary(reads: list[FieldRead]) -> FieldSummary:
        counts = {s: 0 for s in FieldStatus}
        for read in reads:
            counts[read.status] += 1
        scored = [r for r in reads if r.confidence is not None]
        lowest = min(scored, key=lambda r: r.confidence or 0.0, default=None)
        return FieldSummary(
            total=len(reads),
            auto_accepted=counts[FieldStatus.AUTO_ACCEPTED],
            needs_review=counts[FieldStatus.NEEDS_REVIEW],
            confirmed=counts[FieldStatus.CONFIRMED],
            corrected=counts[FieldStatus.CORRECTED],
            lowest_confidence=lowest.confidence if lowest else None,
            lowest_confidence_field=_audit_key(lowest.key, lowest.row_index) if lowest else None,
        )

    def _read(
        self, field: DocumentField, registry: CanonicalField, evidence: list[FieldEvidence]
    ) -> FieldRead:
        read = self._raw_read(field, registry, evidence)
        if not registry.is_sensitive or self._reveal:
            return read
        return read.model_copy(
            update={
                "value": mask(read.value),
                "normalized": None,
                "evidence": [
                    e.model_copy(update={"quote": mask(e.quote) or ""}) for e in read.evidence
                ],
            }
        )

    @staticmethod
    def _raw_read(
        field: DocumentField, registry: CanonicalField, evidence: list[FieldEvidence]
    ) -> FieldRead:
        return FieldRead(
            id=field.id,
            key=field.field_key,
            label=registry.label,
            data_type=FieldDataType(registry.data_type),
            field_group=FieldGroup(registry.field_group),
            row_index=field.row_index,
            value=field.value_text,
            normalized=field.normalized,
            status=FieldStatus(field.status),
            confidence=_as_float(field.confidence),
            is_high_stakes=registry.is_high_stakes,
            model=field.model,
            prompt_version=field.prompt_version,
            ai_run_id=field.ai_run_id,
            version=field.version,
            reviewed_by=field.reviewed_by,
            reviewed_at=field.reviewed_at,
            evidence=[
                EvidenceRead(
                    page_number=e.page_number,
                    bbox=BoxRead(x0=e.x0, y0=e.y0, x1=e.x1, y1=e.y1)
                    if e.x0 is not None
                    and e.y0 is not None
                    and e.x1 is not None
                    and e.y1 is not None
                    else None,
                    boxes=[BoxRead.model_validate(b) for b in e.boxes],
                    quote=e.quote,
                    source=e.source,
                    reader_model=e.reader_model,
                )
                for e in evidence
            ],
        )

    async def _read_one(self, field: DocumentField, registry: CanonicalField) -> FieldRead:
        evidence = await self._r.evidence.for_fields([field.id])
        return self._read(field, registry, evidence[field.id])

    # ---------------------------------------------------------------- review

    async def correct(
        self,
        document_id: uuid.UUID,
        field_key: str,
        row_index: int | None,
        body: FieldCorrectionIn,
        *,
        expected_version: int | None,
    ) -> FieldRead:
        doc = await self._require_document(document_id)
        ensure_writable(doc)
        registry = await self._registry(field_key, row_index)
        value = body.value.strip() if body.value is not None and body.value.strip() else None
        normalized = self._normalize(registry, value)
        field = await self._r.fields.get_field(doc.id, field_key, row_index, lock=True)
        now = clock.now()

        if field is None:
            if expected_version not in (None, 0):
                raise PreconditionFailedError(
                    "Someone changed this record after you loaded it. Reload and try again.",
                    details={"current_version": 0},
                )
            field = await self._r.fields.add(
                DocumentField(
                    tenant_id=self._ctx.tenant_id,
                    document_id=doc.id,
                    field_key=field_key,
                    row_index=row_index,
                    value_text=value,
                    normalized=normalized,
                    status=FieldStatus.CORRECTED.value,
                    reviewed_by=self._ctx.actor_id,
                    reviewed_at=now,
                    created_by=self._ctx.actor_id,
                    updated_by=self._ctx.actor_id,
                )
            )
            await self._record(
                doc, registry, field, FieldFeedbackKind.CORRECT, None, None, None, body.reason
            )
            return await self._read_one(field, registry)

        if expected_version is None:
            raise PreconditionRequiredError("Send the If-Match header from your last read.")
        ensure_version(expected_version, field.version)
        current = FieldStatus(field.status)
        if normalized is not None or field.normalized is not None:
            changed = normalized != field.normalized
        else:
            changed = value != field.value_text
        new_status = status_after_correct(current, value_changed=changed)
        if not changed and new_status is current:
            return await self._read_one(field, registry)  # nothing to record

        previous_value, previous_normalized = field.value_text, field.normalized
        if changed:
            field.value_text = value
            field.normalized = normalized
        field.status = new_status.value
        field.version += 1
        field.reviewed_by = self._ctx.actor_id
        field.reviewed_at = now
        field.updated_by = self._ctx.actor_id
        await self._r.fields.flush()
        kind = FieldFeedbackKind.CORRECT if changed else FieldFeedbackKind.CONFIRM
        await self._record(
            doc, registry, field, kind, current, previous_value, previous_normalized, body.reason
        )
        return await self._read_one(field, registry)

    async def confirm(
        self,
        document_id: uuid.UUID,
        field_key: str,
        row_index: int | None,
        *,
        expected_version: int,
    ) -> FieldRead:
        doc = await self._require_document(document_id)
        ensure_writable(doc)
        registry = await self._registry(field_key, row_index)
        field = await self._r.fields.get_field(doc.id, field_key, row_index, lock=True)
        if field is None:
            raise NotFoundError(copy.DOCUMENTS["field_not_found"], context={"key": field_key})
        ensure_version(expected_version, field.version)
        current = FieldStatus(field.status)
        new_status = status_after_confirm(current)
        if new_status is current:
            return await self._read_one(field, registry)  # already confirmed by a person
        field.status = new_status.value
        field.version += 1
        field.reviewed_by = self._ctx.actor_id
        field.reviewed_at = clock.now()
        field.updated_by = self._ctx.actor_id
        await self._r.fields.flush()
        await self._record(
            doc,
            registry,
            field,
            FieldFeedbackKind.CONFIRM,
            current,
            field.value_text,
            field.normalized,
            None,
        )
        return await self._read_one(field, registry)

    async def _record(
        self,
        doc: Document,
        registry: CanonicalField,
        field: DocumentField,
        kind: FieldFeedbackKind,
        previous_status: FieldStatus | None,
        previous_value: str | None,
        previous_normalized: JsonValue,
        reason: str | None,
    ) -> None:
        correction = await self._r.corrections.add(
            FieldCorrection(
                tenant_id=self._ctx.tenant_id,
                document_id=doc.id,
                document_field_id=field.id,
                field_key=field.field_key,
                row_index=field.row_index,
                kind=kind.value,
                previous_status=previous_status.value if previous_status else None,
                previous_value=previous_value,
                previous_normalized=previous_normalized,
                new_value=field.value_text,
                new_normalized=field.normalized,
                reason=reason or None,
                confidence=field.confidence,
                model=field.model,
                prompt_version=field.prompt_version,
                ai_run_id=field.ai_run_id,
                actor_id=self._ctx.actor_id,
            )
        )
        await self._r.feedback.add(field_feedback(correction, sensitive=registry.is_sensitive))
        label = _field_label(registry, field.row_index)
        audit_key = _audit_key(field.field_key, field.row_index)
        changes: dict[str, dict[str, object]] = {}
        if kind is FieldFeedbackKind.CORRECT:
            changes[audit_key] = (
                {"changed": True}
                if registry.is_sensitive
                else {"from": previous_value, "to": field.value_text}
            )
        changes["status"] = {
            "from": previous_status.value if previous_status else None,
            "to": field.status,
        }
        corrected = kind is FieldFeedbackKind.CORRECT
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=doc.id,
            summary=copy.DOCUMENTS["corrected" if corrected else "confirmed"].format(label=label)[
                :500
            ],
            changes=changes,
        )
        await self._r.events.append(
            self._ctx,
            type="document.field_corrected" if corrected else "document.field_confirmed",
            subject_type=SUBJECT,
            subject_id=doc.id,
            payload={"field_key": field.field_key, "row_index": field.row_index},
        )

    # ---------------------------------------------------------------- extraction

    async def write_extracted(
        self,
        document_id: uuid.UUID,
        items: list[ExtractedFieldIn],
        *,
        shadow: ShadowSink | None = None,
        document_type: str | None = None,
    ) -> ExtractionWriteResult:
        """Store what an AI reader produced, with evidence boxed only where the quote really is
        on the page. Fields a person confirmed or corrected are left alone.

        Shadow mode (ADR 0212): with a `shadow` sink the same checks run (registry, evidence
        boxes, validators, the status each field would get) but nothing is written to the
        document: no field, no evidence, no audit entry or event. One shadow run records every
        field it would have written (bank details encrypted, ADR 0067)."""
        doc = await self._require_document(document_id, lock=shadow is None)
        registry = await self._r.fields_registry.by_keys(i.field_key for i in items)
        for item in items:
            if item.field_key not in registry:
                raise ValidationFailedError(
                    copy.DOCUMENTS["field_unknown"].format(key=item.field_key)
                )
            self._check_row(registry[item.field_key], item.row_index)
        page_words = {
            p.page_number: words_from_json(p.words)
            for p in await self._r.pages.for_document(doc.id)
        }
        written = auto = review = unboxed = 0
        skipped: list[str] = []
        shadowed: list[ShadowField] = []
        for item in items:
            reg = registry[item.field_key]
            field = (
                await self._r.fields.get_field(doc.id, item.field_key, item.row_index, lock=True)
                if shadow is None
                else None
            )
            if field is not None and not ai_may_overwrite(FieldStatus(field.status)):
                skipped.append(_audit_key(item.field_key, item.row_index))
                continue
            matches = [
                find_evidence(e.quote, page_words.get(e.page_number, [])) for e in item.evidence
            ]
            unboxed += sum(1 for m in matches if m is None)
            normalized, validators = item.normalized, item.validators_passed
            if normalized is None:
                try:
                    normalized = self._normalize_value(reg, item.value)
                except NormalizationError:
                    validators = False
            status = initial_status(
                confidence=item.confidence,
                threshold=item.auto_accept_threshold,
                has_boxed_evidence=any(m is not None and m.aligned for m in matches),
                validators_passed=validators,
            )
            if shadow is not None:
                shadowed.append(
                    self._shadow_field(item, normalized, status, sensitive=reg.is_sensitive)
                )
                auto += status is FieldStatus.AUTO_ACCEPTED
                review += status is FieldStatus.NEEDS_REVIEW
                continue
            is_new = field is None
            if field is None:
                field = DocumentField(
                    tenant_id=self._ctx.tenant_id,
                    document_id=doc.id,
                    field_key=item.field_key,
                    row_index=item.row_index,
                    created_by=self._ctx.actor_id,
                )
            else:
                await self._r.evidence.delete_for_field(field.id)
                field.version += 1
            field.value_text = item.value
            field.normalized = normalized
            field.status = status.value
            field.confidence = item.confidence
            field.model = item.model
            field.prompt_version = item.prompt_version
            field.ai_run_id = item.ai_run_id
            field.updated_by = self._ctx.actor_id
            # All provenance is set before the first write (auto_accept_has_provenance).
            if is_new:
                await self._r.fields.add(field)
            else:
                await self._r.fields.flush()
            for evidence, match in zip(item.evidence, matches, strict=True):
                await self._r.evidence.add(self._evidence_row(field, evidence, match))
            written += 1
            auto += status is FieldStatus.AUTO_ACCEPTED
            review += status is FieldStatus.NEEDS_REVIEW
        run_ids = {i.ai_run_id for i in items if i.ai_run_id is not None}
        if shadow is not None:
            await self._record_shadow(
                shadow, doc, items, shadowed, sorted(run_ids, key=str), document_type
            )
            return ExtractionWriteResult(
                written=0,
                auto_accepted=0,
                needs_review=0,
                skipped=skipped,
                unboxed_evidence=unboxed,
            )
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=doc.id,
            summary=copy.DOCUMENTS["read_fields"].format(count=written, name=doc.original_filename)[
                :500
            ],
            ai_run_id=next(iter(run_ids)) if len(run_ids) == 1 else None,
        )
        await self._r.events.append(
            self._ctx,
            type="document.fields_extracted",
            subject_type=SUBJECT,
            subject_id=doc.id,
            payload={"written": written, "auto_accepted": auto, "needs_review": review},
        )
        return ExtractionWriteResult(
            written=written,
            auto_accepted=auto,
            needs_review=review,
            skipped=skipped,
            unboxed_evidence=unboxed,
        )

    def _shadow_field(
        self,
        item: ExtractedFieldIn,
        normalized: JsonValue,
        status: FieldStatus,
        *,
        sensitive: bool,
    ) -> ShadowField:
        value: str | None = item.value
        if sensitive:
            # Bank details never sit in plaintext outside the encrypted columns (ADR 0067).
            value = get_field_cipher().encrypt_json(
                {"value": item.value, "normalized": normalized},
                aad=value_aad(self._ctx.tenant_id, SHADOW_TABLE, SHADOW_COLUMN),
            )
            normalized = None
        return ShadowField(
            key=item.field_key,
            row=item.row_index,
            value=value,
            normalized=normalized,
            sensitive=sensitive,
            status=status.value,
            confidence=item.confidence,
        )

    async def _record_shadow(
        self,
        shadow: ShadowSink,
        doc: Document,
        items: list[ExtractedFieldIn],
        fields: list[ShadowField],
        run_ids: list[uuid.UUID],
        document_type: str | None,
    ) -> None:
        models = sorted({i.model for i in items})
        prompts = sorted({i.prompt_version for i in items})
        output = ExtractionShadowOutput(document_type=document_type, fields=fields)
        await shadow.record(
            ShadowRunCreate(
                job=ShadowJob.DOCUMENT_READING,
                subject_type=SUBJECT,
                subject_id=doc.id,
                output=output.model_dump(mode="json"),
                context={"document_id": str(doc.id), "shipment_id": _str(doc.shipment_id)},
                ai_run_ids=run_ids,
                model=models[0][:100] if len(models) == 1 else None,
                prompt_version=prompts[0][:64] if len(prompts) == 1 else None,
                confidence=min((i.confidence for i in items), default=None),
                dedupe_key=f"document_reading:{doc.id}:{_runs_key(run_ids)}",
            )
        )

    def _evidence_row(
        self, field: DocumentField, evidence: ExtractedEvidenceIn, match: EvidenceMatch | None
    ) -> FieldEvidence:
        box = match.bbox if match else None
        return FieldEvidence(
            tenant_id=self._ctx.tenant_id,
            document_field_id=field.id,
            page_number=evidence.page_number,
            x0=box.x0 if box else None,
            y0=box.y0 if box else None,
            x1=box.x1 if box else None,
            y1=box.y1 if box else None,
            boxes=[{"x0": b.x0, "y0": b.y0, "x1": b.x1, "y1": b.y1} for b in match.boxes]
            if match
            else [],
            quote=evidence.quote,
            source=evidence.source.value,
            reader_model=evidence.reader_model,
        )

    # ---------------------------------------------------------------- helpers

    async def _require_document(self, document_id: uuid.UUID, *, lock: bool = False) -> Document:
        doc = await self._r.documents.get_doc(document_id, lock=lock)
        if doc is None:
            raise NotFoundError(
                copy.DOCUMENTS["not_found"], context={"document_id": str(document_id)}
            )
        await ensure_document_visible(
            CostDocumentRepository(self._r.documents.db),
            doc.id,
            costs_visible=self._costs_visible,
        )
        return doc

    async def _registry(self, field_key: str, row_index: int | None) -> CanonicalField:
        registry = await self._r.fields_registry.get_by_key(field_key)
        if registry is None:
            raise NotFoundError(copy.DOCUMENTS["field_unknown"].format(key=field_key))
        self._check_row(registry, row_index)
        return registry

    @staticmethod
    def _check_row(registry: CanonicalField, row_index: int | None) -> None:
        if registry.is_row_field and row_index is None:
            raise ValidationFailedError(
                copy.DOCUMENTS["row_required"], details={"field": registry.key}
            )
        if not registry.is_row_field and row_index is not None:
            raise ValidationFailedError(
                copy.DOCUMENTS["row_not_allowed"], details={"field": registry.key}
            )

    @staticmethod
    def _normalize_value(registry: CanonicalField, value: str | None) -> JsonValue:
        return normalize(
            FieldNormalizer(registry.normalizer) if registry.normalizer else None,
            FieldDataType(registry.data_type),
            value,
        )

    def _normalize(self, registry: CanonicalField, value: str | None) -> JsonValue:
        try:
            return self._normalize_value(registry, value)
        except NormalizationError as exc:
            raise ValidationFailedError(str(exc), details={"field": registry.key}) from None
