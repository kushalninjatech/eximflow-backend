"""Document templates per workspace (ADR 0052): their letterhead, their layouts.

A template is checked before it is saved: it must parse, render in the sandbox against synthetic
data, and (for PI, CI and PL) print every shared field exactly as master data has it. So a template
that drops the consignee or reformats an amount is refused here, not discovered on a live invoice.
"""

from __future__ import annotations

import uuid

from app.core import clock, copy
from app.core.compose_constants import AGREEMENT_TYPES, ComposeDocType
from app.core.constants import AuditAction
from app.core.copy.template_layouts import TEMPLATE_LAYOUTS
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.tenancy import TenantContext
from app.models.compose import DocumentTemplate
from app.repositories.compose import ComposeRepositories
from app.schemas.compose import (
    BuiltinTemplateRead,
    DocumentTemplateCreate,
    DocumentTemplatePage,
    DocumentTemplateRead,
    DocumentTemplateUpdate,
    TemplatePreviewRequest,
)
from app.schemas.template_layout import LAYOUT_VERSION, TemplateLayout, TemplateLayoutSchemaRead
from app.services.compose import labels as catalog
from app.services.compose.agreement import check_agreement
from app.services.compose.context import build_view, shared_fields
from app.services.compose.layout_renderer import layout_schema, normalise, render_source
from app.services.compose.rendering import TemplateRenderError, builtin_templates, render
from app.services.compose.sample import sample_context

SUBJECT = "document_template"
_TRACKED = (
    "name",
    "description",
    "letterhead_lines",
    "logo_document_id",
    "is_default",
    "is_active",
)


def validate_source(
    doc_type: ComposeDocType,
    source: str,
    letterhead: list[str],
    language: str = catalog.DEFAULT_LANGUAGE,
) -> str:
    """Render against synthetic data in the template's language (its labels, ADR 0124); returns
    the HTML or raises 422 with the reason."""
    ctx = sample_context(doc_type)
    ctx = ctx.model_copy(
        update={"master": ctx.master.model_copy(update={"letterhead_lines": letterhead})}
    )
    view = build_view(ctx, language=language)
    try:
        html = render(source, view, language=language)
    except TemplateRenderError as exc:
        raise UnprocessableError(
            copy.COMPOSE["template_invalid"].format(reason=exc.message),
            details={"kind": exc.kind, "line": exc.line},
        ) from exc
    if doc_type in AGREEMENT_TYPES:
        problems = check_agreement(shared_fields(ctx, view), html)
        if problems:
            keys = sorted({p.key for p in problems})
            raise UnprocessableError(
                copy.COMPOSE["template_disagrees"].format(keys=", ".join(keys[:10])),
                details={"kind": "agreement", "fields": keys},
            )
    return html


# --- #333 layouts
def _both() -> UnprocessableError:
    return UnprocessableError(
        TEMPLATE_LAYOUTS["layout_and_source"], details={"code": "layout_and_source"}
    )


def resolve_source(
    source: str | None, layout: TemplateLayout | None
) -> tuple[str, dict[str, object] | None]:
    """The source to store and the normalised layout it came from (None for a hand-written one).
    Exactly one of the two must be given."""
    if layout is not None and source is not None:
        raise _both()
    if layout is not None:
        clean = normalise(layout)
        return render_source(clean), clean.model_dump(mode="json")
    if source is None:
        raise UnprocessableError(
            TEMPLATE_LAYOUTS["layout_or_source"], details={"code": "layout_or_source"}
        )
    return source, None


# --- end #333
class DocumentTemplateService:
    def __init__(
        self, ctx: TenantContext, repos: ComposeRepositories, *, logo_max_bytes: int
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._logo_max = logo_max_bytes

    async def search(
        self,
        *,
        document_type_code: ComposeDocType | None = None,
        include_archived: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> DocumentTemplatePage:
        rows, next_cursor = await self._r.templates.search(
            document_type_code=document_type_code.value if document_type_code else None,
            include_archived=include_archived,
            cursor=cursor,
            limit=limit,
        )
        return DocumentTemplatePage(
            items=[DocumentTemplateRead.model_validate(r) for r in rows], next_cursor=next_cursor
        )

    async def get(self, template_id: uuid.UUID) -> DocumentTemplateRead:
        return DocumentTemplateRead.model_validate(await self._require(template_id))

    @staticmethod
    def builtins() -> list[BuiltinTemplateRead]:
        return [
            BuiltinTemplateRead(
                document_type_code=t.doc_type,
                variant=t.variant,
                locale=t.locale,
                name=t.name,
                ref=t.ref,
                source=t.source,
                languages=list(catalog.offered_languages(t.doc_type)),
                countries=_countries(t.doc_type.value),  # --- #679
            )
            for t in builtin_templates().values()
        ]

    @staticmethod
    def layout_schema() -> TemplateLayoutSchemaRead:  # --- #333
        return layout_schema()

    @staticmethod
    def preview(data: TemplatePreviewRequest) -> str:
        source, _ = resolve_source(data.source, data.layout)
        return validate_source(
            data.document_type_code, source, list(data.letterhead_lines), data.locale
        )

    async def create(self, data: DocumentTemplateCreate) -> DocumentTemplateRead:
        source, layout = resolve_source(data.source, data.layout)  # --- #333
        validate_source(data.document_type_code, source, list(data.letterhead_lines), data.locale)
        await self._check_logo(data.logo_document_id)
        code = data.document_type_code.value
        if await self._r.templates.find_key(code, data.variant, data.locale) is not None:
            raise ConflictError(copy.COMPOSE["template_exists"])
        if data.is_default:
            await self._r.templates.clear_default(code, data.locale)
        row = await self._r.templates.add(
            DocumentTemplate(
                tenant_id=self._ctx.tenant_id,
                document_type_code=code,
                variant=data.variant,
                locale=data.locale,
                name=data.name,
                description=data.description,
                source=source,
                layout=layout,  # --- #333
                layout_version=LAYOUT_VERSION if layout is not None else None,
                letterhead_lines=list(data.letterhead_lines),
                logo_document_id=data.logo_document_id,
                is_default=data.is_default,
                is_active=data.is_active,
                version=1,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._r.templates.refresh(row)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=row.id,
            summary=f"Added template {row.name}"[:500],
        )
        return DocumentTemplateRead.model_validate(row)

    async def update(
        self, template_id: uuid.UUID, data: DocumentTemplateUpdate, *, expected_version: int
    ) -> DocumentTemplateRead:
        row = await self._require(template_id, lock=True)
        ensure_version(expected_version, row.version)
        changes = data.model_dump(exclude_unset=True)
        # --- #333 layouts: a layout writes the source; a hand-written source drops the layout
        if changes.get("layout") is not None:
            if changes.get("source") is not None:
                raise _both()
            source, layout = resolve_source(None, data.layout)
            changes["source"], changes["layout"] = source, layout
            changes["layout_version"] = LAYOUT_VERSION
        elif changes.get("source") is not None or "layout" in changes:
            changes["layout"] = None
            changes["layout_version"] = None
        # --- end #333
        if "source" in changes or "letterhead_lines" in changes:
            validate_source(
                ComposeDocType(row.document_type_code),
                changes.get("source") or row.source,
                list(changes.get("letterhead_lines") or row.letterhead_lines),
                row.locale,
            )
        if "logo_document_id" in changes:
            await self._check_logo(changes["logo_document_id"])
        if changes.get("is_default") and not row.is_default:
            await self._r.templates.clear_default(row.document_type_code, row.locale)
        diff = {
            k: {"from": _plain(getattr(row, k)), "to": _plain(v)}
            for k, v in changes.items()
            if k in _TRACKED and getattr(row, k) != v
        }
        if "source" in changes and changes["source"] != row.source:
            diff["source"] = {"from": f"v{row.version}", "to": f"v{row.version + 1}"}
        if "layout" in changes and changes["layout"] != row.layout:  # --- #333
            diff["layout"] = {"from": row.layout_version, "to": changes["layout_version"]}
        for key, value in changes.items():
            if value is None and key in ("name", "source", "is_default", "is_active"):
                continue
            setattr(row, key, value)
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._r.templates.flush()
        await self._r.templates.refresh(row)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=row.id,
            summary=f"Changed template {row.name}"[:500],
            changes=diff or None,
        )
        return DocumentTemplateRead.model_validate(row)

    async def delete(self, template_id: uuid.UUID, *, expected_version: int) -> None:
        row = await self._require(template_id, lock=True)
        ensure_version(expected_version, row.version)
        was_default = row.is_default
        row.archived_at = clock.now()
        row.is_default = False
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._r.templates.flush()
        changes: dict[str, dict[str, object]] = {
            "archived_at": {"from": None, "to": row.archived_at.isoformat()}
        }
        if was_default:
            changes["is_default"] = {"from": True, "to": False}
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.ARCHIVE,
            subject_type=SUBJECT,
            subject_id=row.id,
            summary=f"Archived template {row.name}"[:500],
            changes=changes,
        )

    async def restore(self, template_id: uuid.UUID) -> DocumentTemplateRead:
        """Bring an archived template back (ADR 0074), not as the default."""
        row = await self._r.templates.get_for_update(template_id)
        if row is None or row.archived_at is None:
            raise NotFoundError(copy.COMPOSE["template_not_found"])
        if await self._r.templates.find_key(row.document_type_code, row.variant, row.locale):
            raise ConflictError(copy.ARCHIVE["template_taken"])
        before = row.archived_at.isoformat()
        row.archived_at = None
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._r.templates.flush()
        await self._r.templates.refresh(row)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.RESTORE,
            subject_type=SUBJECT,
            subject_id=row.id,
            summary=f"Restored template {row.name}"[:500],
            changes={"archived_at": {"from": before, "to": None}},
        )
        return DocumentTemplateRead.model_validate(row)

    async def _require(self, template_id: uuid.UUID, *, lock: bool = False) -> DocumentTemplate:
        row = await self._r.templates.get_live(template_id, lock=lock)
        if row is None:
            raise NotFoundError(copy.COMPOSE["template_not_found"])
        return row

    async def _check_logo(self, document_id: uuid.UUID | None) -> None:
        if document_id is None:
            return
        doc = await self._r.documents.documents.get_doc(document_id)
        if (
            doc is None
            or doc.mime_type not in ("image/png", "image/jpeg")
            or doc.size_bytes > self._logo_max
        ):
            raise UnprocessableError(
                copy.COMPOSE["logo_invalid"].format(limit_kb=self._logo_max // 1024),
                details={"field": "logo_document_id"},
            )


def _plain(value: object) -> object:
    return str(value) if isinstance(value, uuid.UUID) else value


# --- #679 pack documents (ADR 0710)
def _countries(doc_type: str) -> list[str] | None:
    """Where a built-in is offered: the countries whose pack registers it, None for every country."""
    from app.packs.compose_forms import offered_countries

    found = offered_countries(doc_type)
    return list(found) if found is not None else None


# --- end #679
