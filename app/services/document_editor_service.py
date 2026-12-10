"""The document editor (DOC-04), finalising (DOC-06), revising (DOC-07) and version history and
diffs (DOC-08); ADR 0095. The manual twins of Document drafting's AI assist and Approvals path.

Built on the compose engine (ADR 0052/0053): it renders, checks and proposes exactly as
`ComposeService.generate` does, so a document edited or revised by hand goes through the same
sandbox, the same byte-for-byte agreement and the same document check.

- `PUT /documents/{id}/data` changes values over master data on a draft, in place (the same version,
  new bytes): every change is logged (who, when, old -> new), the document check runs again, and
  the pending "finalize document" approval stays (its guard reads the live findings).
- `POST /documents/{id}/finalize` locks the document. A generated one is issued only when the
  ADR 0053 guard passes (no open blocking finding, not superseded); a received one when no open
  blocking finding names it. The pending finalize approval is closed as decided by this person.
- `POST /documents/{id}/revise` makes the next version of a finalised generated document from
  current master data plus the changes that still apply, with the same number and date; the
  finalised version stays locked and kept. Received documents are revised by uploading the
  corrected file as a new version (`POST /documents` with `replaces_document_id`).
"""

from __future__ import annotations

import builtins
import uuid
from dataclasses import replace
from typing import Any

from app.core import clock, copy
from app.core.approval_constants import ActionType
from app.core.compose_constants import ComposeDocType, GeneratedStatus
from app.core.constants import AuditAction
from app.core.document_constants import DocumentSource, DocumentStatus
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.models.compose import DocumentDataOverride, GeneratedDocument
from app.models.document import Document
from app.repositories.cost_documents import CostDocumentRepository
from app.repositories.document_records import (
    DocumentDataOverrideRepository,
    DocumentRecordRepository,
)
from app.schemas.auth import CurrentUser
from app.schemas.compose import finding_summaries
from app.schemas.document import DocumentRead, GeneratedFile
from app.schemas.document_editor import (
    DiffChange,
    DocumentDataRead,
    DocumentDataUpdate,
    DocumentDiffRead,
    DocumentVersionRead,
    FinalizeResult,
    OverrideLogRead,
    OverrideRead,
    RevisionRead,
)
from app.services.compose import labels as catalog
from app.services.compose import overrides as ov
from app.services.compose.agreement import extract_fields, first_values
from app.services.compose.context import ComposeContext, VgmSnap
from app.services.compose.finalize import blocking_rules, doc_name, ensure_finalizable
from app.services.compose.loader import SnapshotLoader, stored_purpose  # --- #680
from app.services.compose.rendering import builtin
from app.services.compose_service import (
    LC_DESCRIPTION_TYPES,
    ComposeService,
    ResolvedTemplate,
    _builtin_resolved,
    _tenant_resolved,
    context_sha256,
    safe_name,
)
from app.services.cost_visibility import ensure_document_visible
from app.services.document_guards import ensure_writable
from app.services.screening.service import PartyScreeningService
from app.services.subject_access import ensure_not_archived

SUBJECT = "document"
GENERATED_SUBJECT = "generated_document"
LOCKED_PATHS = [*ov.DENIED_PREFIXES, *(f"*.{leaf}" for leaf in sorted(ov.DENIED_LEAVES))]


def _label(path: str) -> str:
    return path.replace("master.", "").replace("_", " ").replace(".", " / ")


class DocumentEditorService(ComposeService):
    """`ComposeService` plus the editing, finalising and revising of what it generated."""

    # The collaborators below are set by `with_records` (deps), after the compose constructor.
    _records: DocumentRecordRepository
    _overrides: DocumentDataOverrideRepository

    def with_records(
        self, records: DocumentRecordRepository, overrides: DocumentDataOverrideRepository
    ) -> DocumentEditorService:
        self._records = records
        self._overrides = overrides
        return self

    # ================================================================ data (DOC-04)

    async def data(self, document_id: uuid.UUID) -> DocumentDataRead:
        doc = await self._document(document_id)
        gen = await self._generated(doc)
        return await self._data_read(doc, gen)

    async def update_data(
        self, document_id: uuid.UUID, data: DocumentDataUpdate, *, expected_version: int
    ) -> DocumentDataRead:
        doc = await self._document(document_id, lock=True)
        gen = await self._generated(doc, lock=True)
        ensure_writable(doc)
        ensure_version(expected_version, gen.version)
        if not doc.is_current:
            raise ConflictError(
                copy.DOCUMENT_RECORDS["not_current"], details={"code": "not_current"}
            )
        base = dict(gen.base_context or gen.context)
        wanted = dict(data.overrides)
        effective = self._effective(base, wanted)
        current = dict(gen.context)
        changed = ov.changes(current, effective, set(gen.overrides) | set(wanted))
        if not changed and wanted == dict(gen.overrides):
            return await self._data_read(doc, gen)
        ctx = self._validated(effective)
        html = await self._render(await self._template_of(gen), ctx)
        rendered = await self._to_file(html)
        await self._documents.replace_generated_file(
            doc,
            GeneratedFile(
                document_type_code=gen.document_type_code,
                data=rendered.data,
                mime_type=rendered.mime_type,
                filename=doc.original_filename,
                doc_number=gen.doc_number,
                shipment_id=gen.shipment_id,
                sales_order_id=gen.sales_order_id,
            ),
        )
        printed = first_values(extract_fields(html))
        gen.base_context = base
        gen.overrides = wanted
        gen.context = ctx.model_dump(mode="json")
        gen.context_sha256 = context_sha256(ctx)
        gen.html = html
        gen.fields = printed
        gen.version += 1
        gen.updated_by = self._ctx.actor_id
        await self._log(doc, gen, changed, data.reason)
        await self._recheck(gen, base, printed)
        name = f"{doc_name(gen.document_type_code)} {gen.doc_number}"
        line = copy.DOCUMENT_RECORDS["data_saved"].format(
            name=doc_name(gen.document_type_code), number=gen.doc_number
        )
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=doc.id,
            summary=line[:500],
            changes={c.path: {"from": c.old, "to": c.new} for c in changed},
        )
        await self._r.events.append(
            self._ctx,
            type="document.data_changed",
            subject_type=SUBJECT,
            subject_id=doc.id,
            payload={
                "generated_document_id": str(gen.id),
                "paths": [c.path for c in changed],
                "blocking": gen.blocking_count,
                "name": name,
                "line": line,
            },
        )
        return await self._data_read(doc, gen)

    def _effective(self, base: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
        try:
            return ov.apply(base, overrides)
        except ov.OverrideError as exc:
            raise UnprocessableError(
                copy.DOCUMENT_RECORDS[exc.code].format(path=", ".join(exc.paths)),
                details={"code": exc.code, "paths": exc.paths},
            ) from None

    def _validated(self, data: dict[str, Any]) -> ComposeContext:
        try:
            return ov.validated(data)
        except ov.OverrideError as exc:
            raise UnprocessableError(
                copy.DOCUMENT_RECORDS[exc.code].format(paths=", ".join(exc.paths)),
                details={"code": exc.code, "paths": exc.paths},
            ) from None

    async def _log(
        self,
        doc: Document,
        gen: GeneratedDocument,
        changed: builtins.list[ov.Change],
        reason: str | None,
    ) -> None:
        await self._overrides.add_all(
            [
                DocumentDataOverride(
                    tenant_id=self._ctx.tenant_id,
                    document_id=doc.id,
                    generated_document_id=gen.id,
                    path=c.path,
                    old_value=c.old,
                    new_value=c.new,
                    reason=reason,
                    created_by=self._ctx.actor_id,
                    updated_by=self._ctx.actor_id,
                )
                for c in changed
            ]
        )

    async def _recheck(
        self, gen: GeneratedDocument, base: dict[str, Any], printed: dict[str, str]
    ) -> None:
        """The document check again, master data from `base` (never the person's changes)."""
        await self._check(gen, ComposeContext.model_validate(base), printed)
        if gen.status in (GeneratedStatus.PROPOSED, GeneratedStatus.BLOCKED):
            rules = await blocking_rules(self._r, gen)
            gen.status = (GeneratedStatus.BLOCKED if rules else GeneratedStatus.PROPOSED).value
            doc = await self._r.documents.documents.get_doc(gen.document_id, lock=True)
            if doc is not None:
                doc.status = (
                    DocumentStatus.DISCREPANCY if rules else DocumentStatus.IN_REVIEW
                ).value
        await self._r.generated.flush()

    async def _template_of(self, gen: GeneratedDocument) -> ResolvedTemplate:
        """The template that rendered it, while it still exists; else the built-in."""
        if gen.template_id is not None:
            row = await self._r.templates.get(gen.template_id)
            if row is not None:
                return _tenant_resolved(row)
        language = catalog.supported(gen.locale) or catalog.DEFAULT_LANGUAGE
        return _builtin_resolved(builtin(ComposeDocType(gen.document_type_code)), language)

    async def _data_read(self, doc: Document, gen: GeneratedDocument) -> DocumentDataRead:
        base = dict(gen.base_context or gen.context)
        log = await self._overrides.for_lineage([doc.id])
        latest: dict[str, DocumentDataOverride] = {}
        for row in log:
            latest.setdefault(row.path, row)
        return DocumentDataRead(
            document_id=doc.id,
            generated_document_id=gen.id,
            document_type_code=ComposeDocType(gen.document_type_code),
            document_version=doc.version,
            status=GeneratedStatus(gen.status),
            locked=doc.locked_at is not None,
            version=gen.version,
            data=dict(gen.context),
            base=base,
            overrides=[
                OverrideRead(
                    path=path,
                    value=value,
                    original=ov.value_at(base, path) if ov.exists(base, path) else None,
                    changed_by=latest[path].created_by if path in latest else None,
                    changed_at=latest[path].created_at if path in latest else None,
                )
                for path, value in sorted(gen.overrides.items())
            ],
            history=[
                OverrideLogRead(
                    path=row.path,
                    old_value=row.old_value,
                    new_value=row.new_value,
                    reason=row.reason,
                    document_id=row.document_id,
                    changed_by=row.created_by,
                    changed_at=row.created_at,
                )
                for row in log
            ],
            locked_paths=LOCKED_PATHS,
            blocking_count=gen.blocking_count,
            findings=finding_summaries(list(gen.findings)),
        )

    # ================================================================ finalise (DOC-06)

    async def finalize(self, document_id: uuid.UUID, actor: CurrentUser) -> FinalizeResult:
        doc = await self._document(document_id, lock=True)
        ensure_not_archived(doc.archived_at)
        gen = await self._r.generated.by_document(doc.id, lock=True)
        if doc.locked_at is not None:
            return FinalizeResult(
                document=DocumentRead.model_validate(doc),
                generated_document=await self._read(gen) if gen else None,
            )
        if not doc.is_current:
            raise ConflictError(
                copy.DOCUMENT_RECORDS["not_current"], details={"code": "not_current"}
            )
        # Sanctions holds (ADR 0235): not while a party of the trade has an undecided match.
        await PartyScreeningService.on(self._ctx, self._r.approvals.session).ensure_document_clear(
            doc.id
        )
        now = clock.now()
        previous = doc.status
        if gen is not None:
            await ensure_finalizable(self._r, doc.id)
            gen.status = GeneratedStatus.ISSUED.value
            gen.issued_at = now
            gen.updated_by = actor.user_id
            doc.status = DocumentStatus.ISSUED.value
            doc.issued_on = gen.doc_date
        else:
            blocking = await self._records.open_blocking_on(doc.id)
            if blocking:
                rules = sorted({d.rule_name for d in blocking})
                raise ConflictError(
                    copy.DOCUMENT_RECORDS["finalize_received_blocked"].format(
                        rules="; ".join(rules)
                    ),
                    details={"code": "blocking_discrepancy", "blocking_rules": rules},
                )
            if doc.status in (DocumentStatus.DRAFT.value, DocumentStatus.IN_REVIEW.value):
                doc.status = DocumentStatus.APPROVED.value
        doc.locked_at = now
        doc.locked_by = actor.user_id
        doc.row_version += 1
        doc.updated_by = actor.user_id
        await self._r.generated.flush()
        closed = await self._approvals.close_pending(
            SUBJECT,
            doc.id,
            ActionType.FINALIZE_DOCUMENT,
            actor=actor,
            done=True,
            reason=copy.DOCUMENT_RECORDS["finalized"].format(
                name=doc_name(doc.document_type_code), number=doc.doc_number or ""
            ),
        )
        line = (
            copy.DOCUMENT_RECORDS["finalized"]
            .format(name=doc_name(doc.document_type_code), number=doc.doc_number or "")
            .strip()
        )
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=doc.id,
            summary=line[:500],
            changes={
                "status": {"from": previous, "to": doc.status},
                "locked_at": {"from": None, "to": now.isoformat()},
            },
        )
        await self._r.events.append(
            self._ctx,
            type="document.issued" if gen is not None else "document.finalized",
            subject_type=SUBJECT,
            subject_id=doc.id,
            payload={
                "generated_document_id": str(gen.id) if gen else None,
                "document_type_code": doc.document_type_code,
                "doc_number": doc.doc_number,
                "shipment_id": str(doc.shipment_id) if doc.shipment_id else None,
                "line": line,
            },
        )
        await self._documents_changed(doc.shipment_id)
        await self._r.documents.documents.refresh(doc)
        return FinalizeResult(
            document=DocumentRead.model_validate(doc),
            generated_document=await self._read(gen) if gen else None,
            closed_approval_ids=closed,
        )

    # ================================================================ revise (DOC-07)

    async def revise(
        self,
        document_id: uuid.UUID,
        reason: str,
        declaration_amendment_event_id: uuid.UUID | None = None,
    ) -> RevisionRead:
        doc = await self._document(document_id, lock=True)
        ensure_not_archived(doc.archived_at)
        if not doc.is_current:
            raise ConflictError(
                copy.DOCUMENT_RECORDS["not_current"], details={"code": "not_current"}
            )
        gen = await self._r.generated.by_document(doc.id, lock=True)
        if gen is None or doc.source != DocumentSource.GENERATED.value:
            raise ConflictError(
                copy.DOCUMENT_RECORDS["revise_upload"], details={"code": "not_generated"}
            )
        if doc.locked_at is None:
            raise ConflictError(
                copy.DOCUMENT_RECORDS["revise_not_final"], details={"code": "not_finalized"}
            )
        amendment: uuid.UUID | None = None
        if gen.document_type_code == ComposeDocType.CI.value and gen.shipment_id is not None:
            # --- #650: the CI must match the shipment's filed export declaration (ADR 0102).
            from app.services.declaration_lock import (
                DOCUMENT_LOCKED,
                check_amendment,
                lock_for_shipment,
            )

            db = self._r.generated.db
            lock = await lock_for_shipment(db, gen.shipment_id)
            if lock is not None:
                event = await check_amendment(
                    db,
                    lock,
                    declaration_amendment_event_id,
                    after=doc.locked_at,
                    code=DOCUMENT_LOCKED,
                )
                amendment = event.id
        doc_type = ComposeDocType(gen.document_type_code)
        template = await self._template_of(gen)
        loaded = await SnapshotLoader(self._r, self._ctx.tenant_id).for_request(
            doc_type,
            shipment_id=gen.shipment_id,
            sales_order_id=None if gen.shipment_id else gen.sales_order_id,
            letterhead_lines=template.letterhead_lines,
            language=template.locale,
            quotation_id=gen.quotation_id,
            purchase_order_id=gen.purchase_order_id,
            inspection_id=gen.inspection_id,
            realisation_request_id=gen.realisation_request_id,  # --- #291
            purpose=stored_purpose(gen.context),  # --- #680
        )
        stored_vgm = (gen.context.get("master") or {}).get("vgm")
        if stored_vgm:
            # A container's VGM declaration (ADR 0091) keeps the declaration it was drafted from;
            # a new declaration is made on the container, not by revising its document.
            vgm = VgmSnap.model_validate(stored_vgm)
            loaded = replace(loaded, master=loaded.master.model_copy(update={"vgm": vgm}))
        lc = loaded.master.lc
        base_ctx = ComposeContext(
            doc_type=doc_type,
            doc_number=gen.doc_number,
            doc_date=gen.doc_date,
            master=loaded.master,
            goods_description=lc.goods_description
            if doc_type in LC_DESCRIPTION_TYPES and lc is not None and lc.goods_description
            else None,
            **_issued_variant(gen.context),  # --- #311
        )
        base = base_ctx.model_dump(mode="json")
        kept, dropped = ov.carried(base, dict(gen.overrides))
        ctx = self._validated(self._effective(base, kept))
        html = await self._render(template, ctx)
        rendered = await self._to_file(html)
        stored = await self._documents.store_revision(
            doc,
            GeneratedFile(
                document_type_code=doc_type.value,
                data=rendered.data,
                mime_type=rendered.mime_type,
                filename=safe_name(doc_type, gen.doc_number, rendered.extension),
                doc_number=gen.doc_number,
                shipment_id=gen.shipment_id,
                sales_order_id=gen.sales_order_id,
                quotation_id=gen.quotation_id,
                purchase_order_id=gen.purchase_order_id,
            ),
            reason=reason,
        )
        await self._supersede(doc.lineage_id, keep=stored.id)
        printed = first_values(extract_fields(html))
        new = await self._r.generated.add(
            GeneratedDocument(
                tenant_id=self._ctx.tenant_id,
                document_id=stored.id,
                lineage_id=stored.lineage_id,
                document_type_code=doc_type.value,
                shipment_id=gen.shipment_id,
                sales_order_id=gen.sales_order_id,
                quotation_id=gen.quotation_id,
                purchase_order_id=gen.purchase_order_id,
                inspection_id=gen.inspection_id,
                realisation_request_id=gen.realisation_request_id,  # --- #291
                doc_number=gen.doc_number,
                doc_date=ctx.doc_date,
                status=GeneratedStatus.PROPOSED.value,
                template_id=template.template_id,
                template_ref=template.ref,
                variant=template.variant,
                locale=template.locale,
                context=ctx.model_dump(mode="json"),
                context_sha256=context_sha256(ctx),
                html=html,
                fields=printed,
                blocking_count=0,
                findings=[],
                base_context=base if kept else None,
                overrides=kept,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        if kept:
            note = copy.DOCUMENT_RECORDS["revised"].format(
                name=doc_name(doc_type.value),
                number=gen.doc_number,
                version=stored.version,
                reason=reason,
            )
            new_doc = await self._document(stored.id)
            await self._log(
                new_doc, new, ov.changes(base, ctx.model_dump(mode="json"), set(kept)), note
            )
        await self._check(new, base_ctx, printed)
        await self._propose(new)
        line = copy.DOCUMENT_RECORDS["revised"].format(
            name=doc_name(doc_type.value),
            number=gen.doc_number,
            version=stored.version,
            reason=reason,
        )
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=GENERATED_SUBJECT,
            subject_id=new.id,
            summary=line[:500],
            changes={
                "revision_reason": {"from": None, "to": reason},
                **(
                    {"declaration_amendment_event_id": {"from": None, "to": str(amendment)}}
                    if amendment is not None
                    else {}
                ),
            },
        )
        current = await self._document(stored.id)
        return RevisionRead(
            document=DocumentRead.model_validate(current),
            generated_document=await self._read(new),
            previous_document_id=doc.id,
            dropped_overrides=dropped,
        )

    # ================================================================ versions and diff (DOC-08)

    async def versions(self, document_id: uuid.UUID) -> builtins.list[DocumentVersionRead]:
        doc = await self._document(document_id)
        out: builtins.list[DocumentVersionRead] = []
        lineage = await self._records.lineage(doc.lineage_id)
        generated = await self._records.generated_for([v.id for v in lineage])
        for version in lineage:
            gen = generated.get(version.id)
            out.append(
                DocumentVersionRead(
                    id=version.id,
                    version=version.version,
                    is_current=version.is_current,
                    source=DocumentSource(version.source),
                    status=DocumentStatus(version.status),
                    doc_number=version.doc_number,
                    original_filename=version.original_filename,
                    sha256=version.sha256,
                    locked_at=version.locked_at,
                    locked_by=version.locked_by,
                    revision_reason=version.revision_reason,
                    archived_at=version.archived_at,
                    created_at=version.created_at,
                    created_by=version.created_by,
                    generated_document_id=gen.id if gen else None,
                    generated_status=GeneratedStatus(gen.status) if gen else None,
                    override_count=len(gen.overrides) if gen else 0,
                )
            )
        return out

    async def diff(self, document_id: uuid.UUID, against_id: uuid.UUID | None) -> DocumentDiffRead:
        doc = await self._document(document_id)
        if against_id is None:
            if doc.supersedes_id is None:
                raise ConflictError(
                    copy.DOCUMENT_RECORDS["against_missing"], details={"code": "no_earlier_version"}
                )
            against_id = doc.supersedes_id
        other = await self._document(against_id)
        if other.lineage_id != doc.lineage_id:
            raise UnprocessableError(
                copy.DOCUMENT_RECORDS["against_other"], details={"field": "against"}
            )
        mine = await self._r.generated.by_document(doc.id)
        theirs = await self._r.generated.by_document(other.id)
        if mine is not None and theirs is not None:
            basis = "data"
            changes = [
                DiffChange(path=c.path, label=_label(c.path), old=c.old, new=c.new)
                for c in ov.diff(dict(theirs.context), dict(mine.context))
            ]
        else:
            basis = "fields"
            changes = await self._field_diff(other.id, doc.id)
        return DocumentDiffRead(
            document_id=doc.id,
            version=doc.version,
            against_id=other.id,
            against_version=other.version,
            basis=basis,
            changes=changes,
        )

    async def _field_diff(self, old_id: uuid.UUID, new_id: uuid.UUID) -> builtins.list[DiffChange]:
        fields = self._r.documents.fields

        def keyed(rows: builtins.list[Any]) -> dict[str, Any]:
            return {
                f"{r.field_key}"
                + (f".{r.row_index}" if r.row_index is not None else ""): r.value_text
                for r in rows
            }

        old = keyed(await fields.for_document(old_id))
        new = keyed(await fields.for_document(new_id))
        registry = await self._r.documents.fields_registry.by_keys(
            k.split(".")[0] if k.split(".")[-1].isdigit() else k for k in {*old, *new}
        )
        out: builtins.list[DiffChange] = []
        for key in sorted({*old, *new}):
            if old.get(key) == new.get(key):
                continue
            base_key = key.rsplit(".", 1)[0] if key.rsplit(".", 1)[-1].isdigit() else key
            label = registry[base_key].label if base_key in registry else key
            out.append(DiffChange(path=key, label=label, old=old.get(key), new=new.get(key)))
        return out

    # ================================================================ helpers

    async def _document(self, document_id: uuid.UUID, *, lock: bool = False) -> Document:
        doc = await self._r.documents.documents.get_doc(document_id, lock=lock)
        if doc is None:
            raise NotFoundError(
                copy.DOCUMENTS["not_found"], context={"document_id": str(document_id)}
            )
        await ensure_document_visible(
            CostDocumentRepository(self._r.documents.documents.db),
            doc.id,
            costs_visible=self._settings.costs_visible,
        )
        return doc

    async def _generated(self, doc: Document, *, lock: bool = False) -> GeneratedDocument:
        gen = await self._r.generated.by_document(doc.id, lock=lock)
        if gen is None:
            raise ConflictError(
                copy.DOCUMENT_RECORDS["not_generated"], details={"code": "not_generated"}
            )
        return gen

    async def _documents_changed(self, shipment_id: uuid.UUID | None) -> None:
        await self._documents.shipment_facts_changed(shipment_id)

    # --- #331 signing (ADR 0362)
    async def finalize_and_sign(
        self,
        document_id: uuid.UUID,
        actor: CurrentUser,
        sign: SignRequest,
        signing: SigningService,
    ) -> FinalizeResult:
        """Finalise, then sign the finalised PDF with the signatory's certificate. Who may sign
        and with which certificate is checked first, so a refused signature locks nothing; the
        whole request is one transaction. The signed file becomes the next version of the same
        lineage (`signed: true`); a generated document's record follows it, so revising works
        from the signed version as it did from the finalised one."""
        plan = await signing.authorise(document_id, sign, actor)
        result = await self.finalize(document_id, actor)
        signed, created = await signing.sign_finalised(result.document.id, plan)
        if not created:
            return result.model_copy(update={"document": signed})
        gen = await self._r.generated.by_document(result.document.id, lock=True)
        if gen is not None:
            gen.document_id = signed.id
            gen.updated_by = actor.user_id
            await self._r.generated.flush()
        await self._documents_changed(signed.shipment_id)
        return result.model_copy(
            update={
                "document": signed,
                "generated_document": await self._read(gen) if gen else None,
            }
        )

    # --- end #331


__all__ = ["DocumentEditorService"]

# --- #331 signing (ADR 0362): types of `finalize_and_sign`
from app.schemas.signing import SignRequest  # noqa: E402
from app.services.signing_service import SigningService  # noqa: E402

# --- end #331


# --- #311 buyer variant: a revision keeps the variant its document was issued under
def _issued_variant(stored: dict[str, Any]) -> dict[str, Any]:
    """`layout`, `buyer_wording` and `buyer_variant` of the stored context; a context from before
    variants existed lacks them and gets the defaults (no spurious change)."""
    return {k: stored[k] for k in ("layout", "buyer_wording", "buyer_variant") if stored.get(k)}


# --- end #311
