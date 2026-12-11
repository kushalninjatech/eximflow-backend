"""Template from a sample (#662, ADR 0712; screens TPL-01, TPL-04).

A person uploads one sample of a format; EximFlow drafts a designer template (#333's layout) from
it. Like "Draft with AI" (`ai_draft_service`):

1. one short transaction loads the sample: a PDF or image must be rendered (409
   `document_not_ready`) and at most 10 pages (422 `sample_too_long`); a Word or Excel file is
   read as text; anything else is 422 `sample_format_unsupported`;
2. the quarantined `TemplateSampleReader` runs outside any transaction;
3. deterministic checks (`template_sample_checks`) cut the draft down to #333's allow-list and
   add what the agreement check needs;
4. a second short transaction saves the template through `DocumentTemplateService.create`
   (inactive, not default, variant `sample-<run>`), the run, the usage record and the event.

The designer is the manual twin: nothing drafted here is active until a person switches it on.
A model that gives no usable draft leaves a `failed` run (422 `draft_failed` with its `run_id`);
a deferred model call (provider or budget unavailable) stores nothing (503 `draft_deferred`).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Final

from app.ai.readers.base import ReaderInput
from app.ai.readers.template_sample import (
    MAX_PAGES,
    TemplateSampleReader,
    text_input,
    vision_input,
)
from app.ai.router.router import RouterResult
from app.ai.schemas.template_draft import TemplateDraft
from app.clients.storage.base import ObjectStorage
from app.core.compose_constants import ComposeDocType
from app.core.constants import AIRunStatus
from app.core.copy.template_from_sample import TEMPLATE_SAMPLES
from app.core.document_constants import RenderStatus
from app.core.exceptions import (
    AppError,
    ConflictError,
    NotFoundError,
    UnprocessableError,
    UpstreamUnavailableError,
)
from app.core.files import DOCX, IMAGE_MIME_TYPES, PDF, XLSX
from app.core.ids import new_id
from app.core.tenancy import TenantContext
from app.db.session import DbSession, SessionMaker, tenant_session
from app.models.template_sample import (
    TemplateSampleRun,
    TemplateSampleSourceMode,
    TemplateSampleStatus,
)
from app.repositories.activity import EventRepository
from app.repositories.template_sample import SampleDocument, TemplateSampleRunRepository
from app.schemas.compose import DocumentTemplateCreate, DocumentTemplateRead
from app.schemas.template_layout import TemplateLayout
from app.schemas.template_sample import (
    AddedItemRead,
    TemplateFromSampleCreate,
    TemplateSampleRunRead,
    UnmappedValueRead,
)
from app.services.ai_usage_emitters import template_sample
from app.services.ai_usage_service import UsageMeter
from app.services.document_template_service import DocumentTemplateService
from app.services.template_sample_checks import (
    AddedItem,
    NoValidBlockError,
    TemplateRefusedError,
    Unmapped,
    complete,
    sanitise,
)
from app.services.template_sample_sources import (
    SampleTooLongError,
    SampleUnreadableError,
    docx_blocks,
    xlsx_blocks,
)

SUBJECT: Final = "template_sample_run"
VISION_TYPES: Final = frozenset({PDF, *IMAGE_MIME_TYPES})
TEXT_TYPES: Final = frozenset({DOCX, XLSX})
MAX_NAME: Final = 200
TemplateServiceFactory = Callable[[DbSession], DocumentTemplateService]


def _error(error: type[AppError], key: str, **values: object) -> AppError:
    extra = {k: v for k, v in values.items() if k == "run_id"}
    text = TEMPLATE_SAMPLES[key].format(**values) if values else TEMPLATE_SAMPLES[key]
    return error(text, details={"code": key, **{k: str(v) for k, v in extra.items()}})


def _confidence(result: RouterResult[TemplateDraft]) -> Decimal | None:
    """The model's own confidence in its draft (hard rule 5), or None without an output."""
    if result.output is None:
        return None
    return Decimal(str(result.output.confidence)).quantize(Decimal("0.0001"))


@dataclass(slots=True)
class _Loaded:
    doc: SampleDocument
    mode: TemplateSampleSourceMode
    pages: list[tuple[int, str]] = field(default_factory=list)


@dataclass(slots=True)
class _Outcome:
    status: TemplateSampleStatus
    layout: TemplateLayout | None = None
    unmapped: list[Unmapped] = field(default_factory=list)
    added: list[AddedItem] = field(default_factory=list)
    error_code: str | None = None
    message: str | None = None


class TemplateSampleService:
    def __init__(
        self,
        ctx: TenantContext,
        sessions: SessionMaker,
        *,
        storage: ObjectStorage,
        reader: TemplateSampleReader,
        templates: TemplateServiceFactory,
    ) -> None:
        self._ctx = ctx
        self._sessions = sessions
        self._storage = storage
        self._reader = reader
        self._templates = templates

    # ------------------------------------------------------------ create

    async def create(self, data: TemplateFromSampleCreate) -> TemplateSampleRunRead:
        loaded = await self._load(data.document_id)
        doc_type = data.document_type_code
        reader_input = await self._input(loaded, doc_type)
        result = await self._reader.draft(self._ctx, reader_input, node=doc_type.value)
        if result.status is AIRunStatus.DEFERRED:
            raise _error(UpstreamUnavailableError, "draft_deferred")
        outcome = self._check(result, doc_type, data.locale)
        run_id = new_id()
        async with tenant_session(self._ctx, self._sessions) as s:
            template: DocumentTemplateRead | None = None
            if outcome.layout is not None:
                try:
                    template = await self._templates(s).create(
                        DocumentTemplateCreate(
                            document_type_code=doc_type,
                            variant=f"sample-{run_id.hex[-6:]}",
                            locale=data.locale,
                            name=self._name(data, loaded.doc),
                            layout=outcome.layout,
                            is_active=False,
                            is_default=False,
                        )
                    )
                except UnprocessableError as exc:
                    # Checked by `complete` already; kept as a failed run, never half-saved.
                    outcome = _Outcome(
                        TemplateSampleStatus.FAILED,
                        unmapped=outcome.unmapped,
                        error_code="template_refused",
                        message=exc.message,
                    )
                except ConflictError:
                    # The variant comes from the run's random id bits: a clash is not expected.
                    outcome = _Outcome(
                        TemplateSampleStatus.FAILED,
                        unmapped=outcome.unmapped,
                        error_code="template_exists",
                    )
            row = await self._store(s, run_id, data, loaded, result, outcome, template)
            read = self._read(row, template)
        if outcome.status is TemplateSampleStatus.FAILED:
            if outcome.error_code == "template_refused":
                reason = outcome.message or ""
                raise UnprocessableError(
                    TEMPLATE_SAMPLES["draft_refused"].format(reason=reason),
                    details={"code": "draft_failed", "run_id": str(run_id), "reason": reason},
                )
            raise UnprocessableError(
                TEMPLATE_SAMPLES["draft_failed"],
                details={"code": "draft_failed", "run_id": str(run_id)},
            )
        return read

    @staticmethod
    def _name(data: TemplateFromSampleCreate, doc: SampleDocument) -> str:
        if data.name:
            return data.name
        return TEMPLATE_SAMPLES["default_name"].format(filename=doc.filename)[:MAX_NAME]

    @staticmethod
    def _check(
        result: RouterResult[TemplateDraft], doc_type: ComposeDocType, locale: str
    ) -> _Outcome:
        if not result.ok or result.output is None:
            return _Outcome(TemplateSampleStatus.FAILED, error_code="no_valid_output")
        try:
            layout, unmapped = sanitise(result.output)
        except NoValidBlockError:
            return _Outcome(TemplateSampleStatus.FAILED, error_code="no_valid_block")
        try:
            layout, added = complete(doc_type, layout, locale)
        except TemplateRefusedError as exc:
            return _Outcome(
                TemplateSampleStatus.FAILED,
                unmapped=unmapped,
                error_code="template_refused",
                message=exc.message,
            )
        return _Outcome(TemplateSampleStatus.DRAFTED, layout, unmapped, added)

    async def _store(
        self,
        s: DbSession,
        run_id: uuid.UUID,
        data: TemplateFromSampleCreate,
        loaded: _Loaded,
        result: RouterResult[TemplateDraft],
        outcome: _Outcome,
        template: DocumentTemplateRead | None,
    ) -> TemplateSampleRun:
        drafted = outcome.status is TemplateSampleStatus.DRAFTED and template is not None
        row = await TemplateSampleRunRepository(s).add(
            TemplateSampleRun(
                id=run_id,
                tenant_id=self._ctx.tenant_id,
                document_id=loaded.doc.id,
                document_type_code=data.document_type_code.value,
                locale=data.locale,
                status=outcome.status.value,
                source_mode=loaded.mode.value,
                template_id=template.id if template is not None else None,
                unmapped=[asdict(u) for u in outcome.unmapped],
                added_items=[asdict(a) for a in outcome.added] if drafted else [],
                ai_run_id=result.run.id,
                model=result.model,
                prompt_version=result.prompt_version,
                confidence=_confidence(result),
                escalated=result.escalation is not None,
                cost_usd=Decimal(result.cost_usd),
                error_code=outcome.error_code,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await TemplateSampleRunRepository(s).refresh(row)
        events = EventRepository(s)
        if drafted and template is not None:
            await template_sample(
                UsageMeter.on(self._ctx, s),
                run_id=run_id,
                template_id=template.id,
                ai_run_ids=[result.run.id],
            )
            await events.append(
                self._ctx,
                type="template_sample.drafted",
                subject_type=SUBJECT,
                subject_id=run_id,
                payload={
                    "run_id": str(run_id),
                    "template_id": str(template.id),
                    "document_type_code": data.document_type_code.value,
                    "source_mode": loaded.mode.value,
                    "unmapped_count": len(outcome.unmapped),
                    "escalated": result.escalation is not None,
                },
            )
        else:
            await events.append(
                self._ctx,
                type="template_sample.failed",
                subject_type=SUBJECT,
                subject_id=run_id,
                payload={
                    "run_id": str(run_id),
                    "document_type_code": data.document_type_code.value,
                    "error_code": outcome.error_code,
                },
            )
        return row

    # ------------------------------------------------------------ the sample

    async def _load(self, document_id: uuid.UUID) -> _Loaded:
        async with tenant_session(self._ctx, self._sessions) as s:
            repo = TemplateSampleRunRepository(s)
            doc = await repo.document(document_id)
            if doc is None:
                raise NotFoundError(TEMPLATE_SAMPLES["document_not_found"])
            if doc.mime_type in TEXT_TYPES:
                return _Loaded(doc, TemplateSampleSourceMode.TEXT)
            if doc.mime_type not in VISION_TYPES:
                raise _error(UnprocessableError, "sample_format_unsupported")
            if doc.render_status != RenderStatus.READY:
                raise _error(ConflictError, "document_not_ready")
            pages = await repo.page_keys(doc.id)
            if max(doc.page_count or 0, len(pages)) > MAX_PAGES:
                raise _error(UnprocessableError, "sample_too_long", pages=MAX_PAGES)
            if not pages:
                raise _error(ConflictError, "document_not_ready")
            return _Loaded(doc, TemplateSampleSourceMode.VISION, pages)

    async def _input(self, loaded: _Loaded, doc_type: ComposeDocType) -> ReaderInput:
        """The reader's input, read from storage outside any transaction."""
        doc = loaded.doc
        if loaded.mode is TemplateSampleSourceMode.VISION:
            images: list[tuple[int, bytes]] = []
            for number, key in loaded.pages:
                try:
                    images.append((number, await self._storage.get(self._ctx, key)))
                except NotFoundError as exc:
                    # Never draft from part of a sample: a missing page image means the render
                    # is not usable yet (nothing reaches the model, no run is stored).
                    raise _error(ConflictError, "document_not_ready") from exc
            return vision_input(str(doc.id), images, document_type=doc_type.value)
        raw = await self._storage.get(self._ctx, doc.storage_key)
        try:
            blocks = docx_blocks(raw) if doc.mime_type == DOCX else xlsx_blocks(raw)
        except SampleUnreadableError as exc:
            raise _error(UnprocessableError, "sample_format_unsupported") from exc
        except SampleTooLongError as exc:
            raise _error(UnprocessableError, "sample_too_long", pages=MAX_PAGES) from exc
        if not blocks:
            raise _error(UnprocessableError, "sample_format_unsupported")
        return text_input(str(doc.id), blocks, document_type=doc_type.value)

    # ------------------------------------------------------------ read

    async def get(self, run_id: uuid.UUID) -> TemplateSampleRunRead:
        async with tenant_session(self._ctx, self._sessions) as s:
            repo = TemplateSampleRunRepository(s)
            row = await repo.get(run_id)
            if row is None:
                raise NotFoundError(TEMPLATE_SAMPLES["run_not_found"])
            template = await repo.template(row.template_id) if row.template_id else None
            read = DocumentTemplateRead.model_validate(template) if template else None
            return self._read(row, read)

    @staticmethod
    def _read(
        row: TemplateSampleRun, template: DocumentTemplateRead | None
    ) -> TemplateSampleRunRead:
        return TemplateSampleRunRead.model_validate(
            {
                "id": row.id,
                "status": row.status,
                "document_id": row.document_id,
                "document_type_code": row.document_type_code,
                "locale": row.locale,
                "source_mode": row.source_mode,
                "template": template,
                "unmapped": [UnmappedValueRead.model_validate(u) for u in row.unmapped],
                "added_items": [AddedItemRead.model_validate(a) for a in row.added_items],
                "model": row.model,
                "prompt_version": row.prompt_version,
                "confidence": row.confidence,
                "escalated": row.escalated,
                "cost_usd": row.cost_usd,
                "ai_run_id": row.ai_run_id,
                "error_code": row.error_code,
                "created_at": row.created_at,
            }
        )
