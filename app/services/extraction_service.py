"""Document reading ("Document reading", BUILD_PROMPT §8.2, ADRs 0046-0048).

- `ExtractionService` (request-scoped): queue a reading of a document, show the latest run with
  every field's signals, and manage the auto-accept thresholds per field type (admins).
- `ExtractionRunner` (worker): claims a queued run and drives the `ExtractionGraph` with short
  tenant transactions around each step — none is held across a model call or OCR. The graph's
  state is checkpointed on the run row after every node, so a worker that dies mid-run resumes
  where it stopped when the task is redelivered (in-run resume, ADR 0002).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from contextlib import nullcontext
from decimal import Decimal
from typing import Any

from pydantic import JsonValue

from app.ai.confidence import threshold_for_precision
from app.ai.extraction.registry import FieldRegistry, FieldSpec, TypeSpec
from app.ai.graphs.extraction import (
    DocumentSnapshot,
    ExtractionGraph,
    ExtractionReaders,
    ExtractionSettings,
    ExtractionState,
    PageInput,
    PageWords,
)
from app.ai.readers.documents import (
    DocumentFieldsReader,
    DocumentTypeReader,
    PaymentAdviceFieldsReader,
    SecondOpinionReader,
    VisionFieldsReader,
)
from app.ai.router.router import ModelRouter
from app.clients.ocr.base import OcrEngine, OcrPage
from app.clients.queue.base import TaskQueue
from app.clients.storage.base import ObjectStorage
from app.core import clock, copy
from app.core.ai_features import AIMode
from app.core.constants import ActorType, AuditAction, TaskQueueName
from app.core.document_constants import (
    DocumentSource,
    EvidenceSource,
    FieldDataType,
    FieldNormalizer,
    RenderStatus,
)
from app.core.evidence import WordBox
from app.core.exceptions import (
    AIFeatureDisabledError,
    ConflictError,
    NotFoundError,
    PreconditionRequiredError,
)
from app.core.extraction_constants import (
    ACTIVE_EXTRACTION_STATUSES,
    ExtractionStatus,
    ExtractionTrigger,
    TextMode,
    ThresholdMethod,
    TypeMethod,
)
from app.core.http import ensure_version
from app.core.logging import get_logger
from app.core.shadow import ShadowJob, shadow_scope
from app.core.tenancy import TenantContext
from app.models.document import CanonicalField, DocumentType
from app.models.extraction import ExtractionRun, ExtractionThreshold
from app.repositories.cost_documents import CostDocumentRepository
from app.repositories.document import DocumentRepositories
from app.repositories.extraction import ExtractionRepositories, WorkflowScope
from app.repositories.shadow import ShadowRunRepository
from app.schemas.document import ExtractedFieldIn, ExtractionWriteResult
from app.schemas.extraction import (
    CalibrationRequest,
    CalibrationResult,
    ExtractionRunRead,
    FieldSignalsRead,
    ThresholdRead,
    ThresholdSet,
)
from app.services import ai_usage_emitters as emit
from app.services.ai_usage_service import UsageMeter
from app.services.cost_visibility import ensure_document_visible
from app.services.document_field_service import DocumentFieldService, mask
from app.services.document_render_service import words_from_json
from app.services.shadow.sink import DbShadowSink

log = get_logger("documents.extraction")

EXTRACTION_TASK = "eximflow.extraction.run"
# Why a queued run closed without reading, by Document reading's mode at the time.
SKIPPED_REASON = {AIMode.OFF: "ai_feature_disabled", AIMode.SHADOW: "ai_feature_shadow"}
CHECK_TASK = "eximflow.checks.run_shipment"
SUBJECT = "document"
THRESHOLD_SUBJECT = "extraction_threshold"
FOUR_DP = Decimal("0.0001")
# Runs that read their pages and so count on the `document_pages_read` meter (ADR 0214).
METERED_STATUSES = frozenset({ExtractionStatus.SUCCEEDED, ExtractionStatus.NEEDS_REVIEW})


# ---------------------------------------------------------------- registry


def field_spec(row: CanonicalField) -> FieldSpec:
    return FieldSpec(
        key=row.key,
        label=row.label,
        data_type=FieldDataType(row.data_type),
        normalizer=FieldNormalizer(row.normalizer) if row.normalizer else None,
        is_row_field=row.is_row_field,
        is_high_stakes=row.is_high_stakes,
        is_sensitive=row.is_sensitive,
    )


def type_spec(row: DocumentType) -> TypeSpec:
    return TypeSpec(code=row.code, name=row.name, expected_fields=tuple(row.expected_fields))


async def load_registry(repos: DocumentRepositories) -> FieldRegistry:
    fields = await repos.fields_registry.all()
    types = await repos.types.list_active()
    return FieldRegistry.build((field_spec(f) for f in fields), (type_spec(t) for t in types))


# ---------------------------------------------------------------- reads


def run_read(
    run: ExtractionRun,
    *,
    sensitive_keys: frozenset[str] = frozenset(),
    reveal_sensitive: bool = True,
) -> ExtractionRunRead:
    state: dict[str, Any] = run.state or {}
    fields: list[FieldSignalsRead] = []
    for raw in state.get("fields", []):
        signals = FieldSignalsRead.model_validate(raw)
        if signals.key in sensitive_keys and not reveal_sensitive:
            signals = signals.model_copy(
                update={
                    "value": mask(signals.value),
                    "quote": mask(signals.quote),
                    "normalized": None,
                }
            )
        fields.append(signals)
    return ExtractionRunRead(
        id=run.id,
        document_id=run.document_id,
        status=ExtractionStatus(run.status),
        trigger=ExtractionTrigger(run.trigger),
        document_type_code=run.document_type_code,
        type_method=TypeMethod(run.type_method) if run.type_method else None,
        type_confidence=float(run.type_confidence) if run.type_confidence is not None else None,
        detected_type=state.get("detected_type"),
        type_conflict=bool(state.get("type_conflict", False)),
        text_mode=TextMode(run.text_mode) if run.text_mode else None,
        current_step=run.current_step,
        fields_written=run.fields_written,
        auto_accepted=run.auto_accepted,
        needs_review=run.needs_review,
        instructions_detected=bool(state.get("instructions_detected", False)),
        dropped_keys=list(state.get("dropped", [])),
        cost_usd=run.cost_usd,
        ai_run_ids=list(run.ai_run_ids or []),
        attempts=run.attempts,
        reason=run.reason,
        error=run.error,
        started_at=run.started_at,
        finished_at=run.finished_at,
        created_at=run.created_at,
        fields=fields,
    )


class ExtractionService:
    def __init__(
        self,
        ctx: TenantContext,
        documents: DocumentRepositories,
        extraction: ExtractionRepositories,
        queue: TaskQueue,
        *,
        reveal_sensitive: bool = False,
        costs_visible: bool = True,
    ) -> None:
        self._ctx = ctx
        self._docs = documents
        self._r = extraction
        self._queue = queue
        self._reveal = reveal_sensitive
        # Supplier-cost documents and what was read from them (ADR 0025, 0145).
        self._costs_visible = costs_visible

    async def _visible(self, document_id: uuid.UUID) -> None:
        await ensure_document_visible(
            CostDocumentRepository(self._docs.documents.db),
            document_id,
            costs_visible=self._costs_visible,
        )

    # ------------------------------------------------------------ runs

    async def request(
        self, document_id: uuid.UUID, *, trigger: ExtractionTrigger = ExtractionTrigger.MANUAL
    ) -> ExtractionRunRead:
        """Queue a (re-)reading. Returns the run already queued or running, if there is one."""
        doc = await self._docs.documents.get_doc(document_id, lock=True)
        if doc is None:
            raise NotFoundError(
                copy.DOCUMENTS["not_found"], context={"document_id": str(document_id)}
            )
        await self._visible(doc.id)
        if doc.source == DocumentSource.GENERATED:
            raise ConflictError(copy.EXTRACTION["generated"])
        if doc.render_status != RenderStatus.READY:
            raise ConflictError(copy.EXTRACTION["not_rendered"])
        active = await self._r.runs.active_for_document(doc.id)
        if active is not None:
            return await self._read(active)
        run = await self._r.runs.add(
            ExtractionRun(
                tenant_id=self._ctx.tenant_id,
                document_id=doc.id,
                trigger=trigger.value,
                status=ExtractionStatus.QUEUED.value,
                state={},
                ai_run_ids=[],
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        if trigger is not ExtractionTrigger.SHADOW:
            # A shadow reading (ADR 0212) leaves nothing on the document's history.
            await self._r.audit.record(
                self._ctx,
                action=AuditAction.CREATE,
                subject_type=SUBJECT,
                subject_id=doc.id,
                summary=copy.EXTRACTION["queued"].format(name=doc.original_filename)[:500],
            )
        await self._queue.enqueue(
            EXTRACTION_TASK, self._ctx, {"run_id": str(run.id)}, queue=TaskQueueName.AI_HEAVY
        )
        await self._r.runs.refresh(run)
        return await self._read(run)

    async def latest(self, document_id: uuid.UUID) -> ExtractionRunRead:
        doc = await self._docs.documents.get_doc(document_id)
        if doc is None:
            raise NotFoundError(
                copy.DOCUMENTS["not_found"], context={"document_id": str(document_id)}
            )
        await self._visible(doc.id)
        run = await self._r.runs.latest_for_document(doc.id)
        if run is None:
            raise NotFoundError(copy.EXTRACTION["run_not_found"])
        return await self._read(run)

    async def _read(self, run: ExtractionRun) -> ExtractionRunRead:
        keys = {f.get("key") for f in (run.state or {}).get("fields", []) if isinstance(f, dict)}
        registry = await self._docs.fields_registry.by_keys(k for k in keys if isinstance(k, str))
        sensitive = frozenset(k for k, f in registry.items() if f.is_sensitive)
        return run_read(run, sensitive_keys=sensitive, reveal_sensitive=self._reveal)

    # ------------------------------------------------------------ thresholds

    async def list_thresholds(self) -> list[ThresholdRead]:
        return [ThresholdRead.model_validate(t) for t in await self._r.thresholds.all_thresholds()]

    async def set_threshold(
        self, field_key: str, body: ThresholdSet, *, expected_version: int | None
    ) -> ThresholdRead:
        registry = await self._require_field(field_key)
        row = await self._r.thresholds.get_by_key(field_key, lock=True)
        threshold = body.threshold.quantize(FOUR_DP)
        if row is None:
            row = await self._r.thresholds.add(
                ExtractionThreshold(
                    tenant_id=self._ctx.tenant_id,
                    field_key=field_key,
                    threshold=threshold,
                    method=ThresholdMethod.MANUAL.value,
                    note=body.note,
                    created_by=self._ctx.actor_id,
                    updated_by=self._ctx.actor_id,
                )
            )
            before: Decimal | None = None
        else:
            if expected_version is None:
                raise PreconditionRequiredError("Send the If-Match header from your last read.")
            ensure_version(expected_version, row.version)
            before = row.threshold
            row.threshold = threshold
            row.method = ThresholdMethod.MANUAL.value
            row.calibrated_precision = row.coverage = None
            row.support = None
            row.calibrated_at = None
            row.note = body.note
            row.version += 1
            row.updated_by = self._ctx.actor_id
            await self._r.thresholds.flush()
        await self._r.thresholds.refresh(row)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=THRESHOLD_SUBJECT,
            subject_id=row.id,
            summary=copy.EXTRACTION["threshold_set"].format(
                label=registry.label, threshold=threshold
            )[:500],
            changes={"threshold": {"from": str(before) if before else None, "to": str(threshold)}},
        )
        return ThresholdRead.model_validate(row)

    async def delete_threshold(self, field_key: str) -> None:
        registry = await self._require_field(field_key)
        row = await self._r.thresholds.get_by_key(field_key, lock=True)
        if row is None:
            raise NotFoundError(copy.EXTRACTION["threshold_not_found"].format(key=field_key))
        await self._r.thresholds.delete(row)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.DELETE,
            subject_type=THRESHOLD_SUBJECT,
            subject_id=row.id,
            summary=copy.EXTRACTION["threshold_removed"].format(label=registry.label)[:500],
        )

    async def calibrate(self, body: CalibrationRequest) -> CalibrationResult:
        """Fit a threshold per field type at the target precision (BUILD_PROMPT §9.3). Field
        types that don't reach it with enough support keep (or get) no threshold."""
        registry = await self._docs.fields_registry.by_keys(body.examples)
        applied: list[ThresholdRead] = []
        skipped: dict[str, str] = {}
        now = clock.now()
        for key, examples in sorted(body.examples.items()):
            if key not in registry:
                skipped[key] = "unknown_field"
                continue
            choice = threshold_for_precision(
                [e.score for e in examples],
                [e.correct for e in examples],
                target=body.target_precision,
                min_support=body.min_support,
            )
            if choice is None:
                skipped[key] = "target_not_reached"
                continue
            threshold = max(Decimal(str(choice.threshold)), Decimal("0.5")).quantize(FOUR_DP)
            row = await self._r.thresholds.get_by_key(key, lock=True)
            if row is None:
                row = await self._r.thresholds.add(
                    ExtractionThreshold(
                        tenant_id=self._ctx.tenant_id,
                        field_key=key,
                        threshold=threshold,
                        method=ThresholdMethod.CALIBRATED.value,
                        created_by=self._ctx.actor_id,
                        updated_by=self._ctx.actor_id,
                    )
                )
            else:
                row.version += 1
            row.threshold = threshold
            row.method = ThresholdMethod.CALIBRATED.value
            row.calibrated_precision = Decimal(str(choice.precision)).quantize(FOUR_DP)
            row.coverage = Decimal(str(choice.coverage)).quantize(FOUR_DP)
            row.support = choice.support
            row.calibrated_at = now
            row.updated_by = self._ctx.actor_id
            await self._r.thresholds.flush()
            await self._r.thresholds.refresh(row)
            applied.append(ThresholdRead.model_validate(row))
        if applied:
            await self._r.audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=THRESHOLD_SUBJECT,
                subject_id=None,
                summary=copy.EXTRACTION["calibrated"].format(count=len(applied))[:500],
                changes={r.field_key: {"to": str(r.threshold)} for r in applied},
            )
        return CalibrationResult(applied=applied, skipped=skipped)

    async def _require_field(self, field_key: str) -> CanonicalField:
        row = await self._docs.fields_registry.get_by_key(field_key)
        if row is None:
            raise NotFoundError(copy.DOCUMENTS["field_unknown"].format(key=field_key))
        return row


# ---------------------------------------------------------------- worker side


def ocr_words_json(page: OcrPage) -> list[dict[str, Any]]:
    return [
        {
            "t": w.text,
            "x0": round(w.x0, 6),
            "y0": round(w.y0, 6),
            "x1": round(w.x1, 6),
            "y1": round(w.y1, 6),
            "l": w.line,
            "c": round(w.confidence, 4),
        }
        for w in page.words
    ]


class _Ports:
    """`ExtractionPorts` over short tenant transactions, storage and the task queue."""

    def __init__(
        self,
        ctx: TenantContext,
        scope: WorkflowScope,
        storage: ObjectStorage,
        queue: TaskQueue,
        *,
        shadow: bool = False,
    ) -> None:
        self._ctx = ctx
        self._scope = scope
        self._storage = storage
        self._queue = queue
        # Shadow mode (ADR 0212): fields go to a shadow run, never to the document.
        self._shadow = shadow
        self.document_type: str | None = None

    async def load_document(self, document_id: uuid.UUID) -> DocumentSnapshot | None:
        async with self._scope(self._ctx) as r:
            doc = await r.documents.documents.get_doc(document_id)
            if doc is None:
                return None
            pages = await r.documents.pages.for_document(doc.id)
            return DocumentSnapshot(
                document_id=doc.id,
                document_type_code=doc.document_type_code,
                source=DocumentSource(doc.source),
                shipment_id=doc.shipment_id,
                render_ready=doc.render_status == RenderStatus.READY,
                pages=[
                    PageInput(
                        page_number=p.page_number,
                        image_key=p.image_key,
                        has_text_layer=p.has_text_layer,
                        has_words=bool(p.words),
                    )
                    for p in pages
                ],
            )

    async def page_words(self, document_id: uuid.UUID, page_number: int) -> PageWords:
        async with self._scope(self._ctx) as r:
            page = await r.documents.pages.get_page(document_id, page_number)
            if page is None or not page.words:
                return PageWords([], EvidenceSource.TEXT)
            words: list[WordBox] = words_from_json(page.words)
            if page.has_text_layer:
                return PageWords(words, EvidenceSource.TEXT)
            confidences = [float(w.get("c", 0.8)) for w in page.words]
            return PageWords(words, EvidenceSource.OCR, confidences)

    async def page_image(self, image_key: str) -> bytes:
        return await self._storage.get(self._ctx, image_key)

    async def save_ocr_words(self, document_id: uuid.UUID, page_number: int, page: OcrPage) -> None:
        async with self._scope(self._ctx) as r:
            row = await r.documents.pages.get_page(document_id, page_number)
            if row is None or row.has_text_layer:
                return
            row.words = ocr_words_json(page)
            await r.documents.pages.flush()

    async def thresholds(self, field_keys: Sequence[str]) -> dict[str, Decimal]:
        async with self._scope(self._ctx) as r:
            rows = await r.extraction.thresholds.by_keys(field_keys)
            return {k: t.threshold for k, t in rows.items()}

    async def write_fields(
        self, document_id: uuid.UUID, items: list[ExtractedFieldIn]
    ) -> ExtractionWriteResult:
        async with self._scope(self._ctx) as r:
            service = DocumentFieldService(self._ctx, r.documents)
            if not self._shadow:
                return await service.write_extracted(document_id, items)
            sink = DbShadowSink(self._ctx, ShadowRunRepository(r.documents.documents.db))
            return await service.write_extracted(
                document_id, items, shadow=sink, document_type=self.document_type
            )

    async def trigger_check(self, shipment_id: uuid.UUID, document_id: uuid.UUID) -> None:
        if self._shadow:  # nothing was written, so there is nothing to check
            return
        await self._queue.enqueue(
            CHECK_TASK,
            self._ctx,
            {"shipment_id": str(shipment_id), "document_id": str(document_id)},
            queue=TaskQueueName.AI_FAST,
        )


def readers_for(router: ModelRouter) -> ExtractionReaders:
    return ExtractionReaders(
        document_type=DocumentTypeReader(router),
        fields=DocumentFieldsReader(router),
        payment_fields=PaymentAdviceFieldsReader(router),
        vision_fields=VisionFieldsReader(router),
        second_opinion=SecondOpinionReader(router),
    )


def _json_state(state: ExtractionState) -> dict[str, JsonValue]:
    data: dict[str, JsonValue] = state.model_dump(mode="json")
    return data


class ExtractionRunner:
    def __init__(
        self,
        scope: WorkflowScope,
        storage: ObjectStorage,
        queue: TaskQueue,
        readers: ExtractionReaders,
        *,
        ocr: OcrEngine | None,
        settings: ExtractionSettings | None = None,
    ) -> None:
        self._scope = scope
        self._storage = storage
        self._queue = queue
        self._readers = readers
        self._ocr = ocr
        self._settings = settings or ExtractionSettings()

    async def run(
        self, ctx: TenantContext, run_id: uuid.UUID, *, mode: AIMode = AIMode.ON
    ) -> ExtractionStatus:
        """Drive one run. `mode` is Document reading's mode now (ADR 0212): a run queued as a
        shadow reading runs in shadow (its fields go only to a shadow run) while the feature is
        not off; any other run needs the feature `on`, and is closed `skipped` in shadow."""
        ctx = ctx.model_copy(update={"actor_type": ActorType.AI, "actor_id": None})
        claimed = await self._claim(ctx, run_id, mode)
        if claimed is None:
            return ExtractionStatus.SKIPPED
        state, resume_after, registry, shadow = claimed
        ports = _Ports(ctx, self._scope, self._storage, self._queue, shadow=shadow)
        ports.document_type = state.document_type  # a resumed run may go straight to `write`
        graph = ExtractionGraph(
            ctx,
            ports,
            self._readers,
            registry,
            ocr=self._ocr,
            settings=self._settings,
        )

        async def checkpoint(step: str, current: ExtractionState) -> None:
            ports.document_type = current.document_type
            await self._save(ctx, run_id, step, current)

        try:
            with shadow_scope(ShadowJob.DOCUMENT_READING) if shadow else nullcontext():
                final = await graph.machine.run(
                    state, checkpoint=checkpoint, resume_after=resume_after
                )
        except AIFeatureDisabledError as exc:
            # Turned off, or its allowance used up (ADR 0214), after the run started: the
            # router refused before any call; close the run like a queued one.
            await self.skip(ctx, run_id, reason=exc.reason)
            return ExtractionStatus.SKIPPED
        except Exception:
            await self._fail(ctx, run_id, state)
            raise
        await self._finish(ctx, run_id, final, shadow=shadow)
        return final.status

    async def skip(self, ctx: TenantContext, run_id: uuid.UUID, *, reason: str) -> bool:
        """Close a queued run without reading (Document reading turned off, ADR 0080). The
        document stays stored and shown; a person enters its fields by hand."""
        async with self._scope(ctx) as r:
            run = await r.extraction.runs.get_for_update(run_id)
            if run is None or run.status not in {
                *(s.value for s in ACTIVE_EXTRACTION_STATUSES),
                ExtractionStatus.DEFERRED.value,
            }:
                return False
            run.status = ExtractionStatus.SKIPPED.value
            run.reason = reason[:200]
            run.finished_at = clock.now()
            await r.extraction.runs.flush()
            return True

    async def _claim(
        self, ctx: TenantContext, run_id: uuid.UUID, mode: AIMode
    ) -> tuple[ExtractionState, str | None, FieldRegistry, bool] | None:
        async with self._scope(ctx) as r:
            run = await r.extraction.runs.get_for_update(run_id)
            if run is None:
                log.info("extraction_run_missing", run_id=str(run_id))
                return None
            if run.status not in {
                *(s.value for s in ACTIVE_EXTRACTION_STATUSES),
                ExtractionStatus.DEFERRED.value,
            }:
                return None
            shadow = run.trigger == ExtractionTrigger.SHADOW.value
            if mode is AIMode.OFF or (mode is AIMode.SHADOW and not shadow):
                # Not allowed to run as queued: close it without a model call (ADR 0080, 0212).
                run.status = ExtractionStatus.SKIPPED.value
                run.reason = SKIPPED_REASON[mode]
                run.finished_at = clock.now()
                await r.extraction.runs.flush()
                return None
            resume_after = run.current_step if run.status == ExtractionStatus.RUNNING else None
            if resume_after and run.state:
                state = ExtractionState.model_validate(run.state)
            else:
                resume_after = None
                state = ExtractionState(run_id=run.id, document_id=run.document_id)
            run.status = ExtractionStatus.RUNNING.value
            run.attempts += 1
            run.started_at = run.started_at or clock.now()
            await r.extraction.runs.flush()
            registry = await load_registry(r.documents)
            return state, resume_after, registry, shadow

    async def _save(
        self, ctx: TenantContext, run_id: uuid.UUID, step: str, state: ExtractionState
    ) -> None:
        async with self._scope(ctx) as r:
            run = await r.extraction.runs.get_for_update(run_id)
            if run is None:
                return
            if state.status is ExtractionStatus.DEFERRED:
                # Start again from the top next time: the step that deferred did not complete.
                run.current_step, run.state = None, {}
            else:
                run.current_step, run.state = step, _json_state(state)
            self._copy_summary(run, state)
            await r.extraction.runs.flush()

    @staticmethod
    def _copy_summary(run: ExtractionRun, state: ExtractionState) -> None:
        run.document_type_code = state.document_type
        run.type_method = state.type_method.value if state.type_method else None
        run.type_confidence = (
            Decimal(str(round(state.type_confidence, 4)))
            if state.type_confidence is not None
            else None
        )
        run.text_mode = state.text_mode.value if state.text_mode else None
        run.cost_usd = state.cost_usd
        run.ai_run_ids = list(state.ai_run_ids)
        if state.written is not None:
            run.fields_written = state.written.written
            run.auto_accepted = state.written.auto_accepted
            run.needs_review = state.written.needs_review

    async def _finish(
        self, ctx: TenantContext, run_id: uuid.UUID, state: ExtractionState, *, shadow: bool
    ) -> None:
        async with self._scope(ctx) as r:
            run = await r.extraction.runs.get_for_update(run_id)
            if run is None:
                return
            self._copy_summary(run, state)
            if state.status is not ExtractionStatus.DEFERRED:
                run.state = _json_state(state)
            run.status = state.status.value
            run.reason = state.reason[:200] if state.reason else None
            run.finished_at = clock.now()
            await r.extraction.runs.flush()
            if shadow:
                # Staff see nothing of a shadow reading, and it is never billable (ADR 0212).
                return
            if state.status in METERED_STATUSES:
                # Pages read, in this transaction: a redelivered or resumed run counts once.
                await emit.document_pages_read(
                    UsageMeter.on(ctx, r.extraction.runs.db),
                    run_id=run.id,
                    document_id=run.document_id,
                    pages=len(state.pages),
                    ai_run_ids=state.ai_run_ids,
                )
            await r.extraction.events.append(
                ctx,
                type="document.extraction_finished",
                subject_type=SUBJECT,
                subject_id=run.document_id,
                payload={
                    "run_id": str(run.id),
                    "status": run.status,
                    "fields_written": run.fields_written,
                    "auto_accepted": run.auto_accepted,
                    "needs_review": run.needs_review,
                },
            )

    async def _fail(self, ctx: TenantContext, run_id: uuid.UUID, state: ExtractionState) -> None:
        async with self._scope(ctx) as r:
            run = await r.extraction.runs.get_for_update(run_id)
            if run is None:  # pragma: no cover - deleted with its document
                return
            run.status = ExtractionStatus.FAILED.value
            run.error = "The AI reading stopped with an error. Try again."
            run.finished_at = clock.now()
            run.cost_usd = state.cost_usd
            run.ai_run_ids = list(state.ai_run_ids)
            await r.extraction.runs.flush()
