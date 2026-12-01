"""Excel/CSV imports of master data with AI column mapping (BUILD_PROMPT §13; ADR 0037, 0106,
0107).

Upload -> mapping proposal (deterministic header matching first; the `import_column_mapping`
reader only for what's left, only for the kinds it covers and only while Import column mapping is
on) -> a person confirms the mapping and every row is validated (nothing is created) -> a person
fixes invalid rows in place -> confirm creates the valid rows through the Party/Product services
(so audit and events are the same as manual entry), deciding duplicates against live data
(tax id, email domain, fuzzy name; SKU; a party's contact email or phone). Duplicates are
reported, never merged or overwritten. Confirming again creates nothing new.

Open balances (ADR 0112-0114): price lists, open orders, open shipments, open invoices, open
realisation entries and open LCs are created through their modules' services; rows of a price
list, order or shipment are its lines and are decided and created a record at a time. Each kind
needs the permission creating such a record by hand needs.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from app.ai.readers.import_column_mapping import ImportColumnMappingReader, mapping_input
from app.clients.storage.base import ObjectStorage
from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.http import ensure_version
from app.core.integration_constants import (
    ImportField,
    ImportKind,
    ImportRowStatus,
    ImportStatus,
    ImportTemplateFormat,
    fields_for,
)
from app.core.logging import get_logger
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.models.imports import Import, ImportRow
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.imports import (
    ImportRepository,
    ImportRowRepository,
    MasterDataLookupRepository,
)
from app.schemas.imports import (
    ColumnProposal,
    ConfirmMapping,
    ImportRead,
    ImportRowRead,
    ImportRowUpdate,
    ImportSummary,
    ImportTemplate,
    ImportTemplateField,
    RowError,
)
from app.schemas.pagination import Page
from app.services.imports.importers import (
    ContactImporter,
    Decision,
    Importer,
    PartyImporter,
    ProductImporter,
    RowInput,
)
from app.services.imports.kinds import kinds_for, label, spec_for
from app.services.imports.mapping import (
    AISuggestion,
    Proposal,
    deterministic_proposal,
    merge_ai,
    resolve_conflicts,
)
from app.services.imports.opening.kit import OpeningKit
from app.services.imports.tabular import Table, TabularError, read_table
from app.services.imports.templates import RenderedTemplate, columns, render
from app.services.imports.values import effective_values, mapped_values
from app.services.party_service import PartyService
from app.services.product_service import ProductService

log = get_logger("imports")

SUBJECT = "import"
SAMPLE_VALUES = 20


@dataclass(frozen=True, slots=True)
class MappingSuggestions:
    suggestions: tuple[AISuggestion, ...]
    model: str | None
    prompt_version: str | None
    run_id: uuid.UUID | None


class ColumnMapper(Protocol):
    async def suggest(
        self,
        ctx: TenantContext,
        kind: ImportKind,
        columns: Sequence[tuple[int, str, Sequence[str]]],
        *,
        ref: str,
    ) -> MappingSuggestions: ...


class NoColumnMapper:
    """`ColumnMapper` while Import column mapping is off (ADR 0080): deterministic matches only;
    the rest wait for a person to map them."""

    async def suggest(
        self,
        ctx: TenantContext,
        kind: ImportKind,
        columns: Sequence[tuple[int, str, Sequence[str]]],
        *,
        ref: str,
    ) -> MappingSuggestions:
        return MappingSuggestions((), None, None, None)


class ReaderColumnMapper:
    """`ColumnMapper` over the quarantined reader. Any non-success leaves the columns unmapped."""

    def __init__(self, reader: ImportColumnMappingReader) -> None:
        self._reader = reader

    async def suggest(
        self,
        ctx: TenantContext,
        kind: ImportKind,
        columns: Sequence[tuple[int, str, Sequence[str]]],
        *,
        ref: str,
    ) -> MappingSuggestions:
        result = await self._reader.read(
            ctx, mapping_input(kind.value, columns, ref=ref), workflow="import", node="map_columns"
        )
        if not result.ok or result.output is None:
            log.info(
                "import_mapping_ai_unavailable", status=result.status.value, reason=result.reason
            )
            return MappingSuggestions((), None, result.prompt_version, result.run.id)
        wanted = {c[0] for c in columns}
        suggestions = tuple(
            AISuggestion(
                column=c.column,
                field=c.field,
                confidence=c.confidence,
                ambiguous=c.ambiguous,
                alternatives=tuple(c.alternatives),
                reason=c.reason,
            )
            for c in result.output.columns
            if c.column in wanted
        )
        return MappingSuggestions(suggestions, result.model, result.prompt_version, result.run.id)


def _proposal_read(p: Proposal) -> ColumnProposal:
    return ColumnProposal(
        column=p.column,
        header=p.header,
        field=p.field,
        confidence=round(p.confidence, 3),
        source=p.source,
        ambiguous=p.ambiguous,
        alternatives=list(p.alternatives),
        examples=list(p.examples),
        note=p.note,
        model=p.model,
        prompt_version=p.prompt_version,
    )


def summary_message(proposal: Sequence[ColumnProposal]) -> str:
    mapped = sum(
        1
        for p in proposal
        if p.field is not None and p.field is not ImportField.IGNORE and not p.ambiguous
    )
    text = copy.IMPORTS["mapped_summary"].format(mapped=mapped, total=len(proposal))
    ambiguous = [p for p in proposal if p.ambiguous]
    if len(ambiguous) == 1:
        text += "; " + copy.IMPORTS["ambiguous_one"].format(header=ambiguous[0].header)
    elif ambiguous:
        text += "; " + copy.IMPORTS["ambiguous_many"].format(count=len(ambiguous))
    return text


async def propose_mapping(
    ctx: TenantContext, table: Table, kind: ImportKind, mapper: ColumnMapper, *, ref: str
) -> tuple[list[Proposal], uuid.UUID | None]:
    """Deterministic matching first; only weak, unmapped or ambiguous columns go to the AI, and
    only for kinds its prompt covers (ADR 0107 §6)."""
    samples = {i: table.column(i)[:SAMPLE_VALUES] for i in range(len(table.headers))}
    proposal = resolve_conflicts(deterministic_proposal(table.headers, samples, kind))
    pending = [p for p in proposal if p.needs_ai]
    if not pending or not spec_for(kind).ai_mapping:
        return proposal, None
    columns = [(p.column, p.header, samples[p.column][:3]) for p in pending]
    result = await mapper.suggest(ctx, kind, columns, ref=ref)
    merged = merge_ai(
        proposal, result.suggestions, kind, model=result.model, prompt_version=result.prompt_version
    )
    return merged, result.run_id


def _safe_filename(name: str) -> str:
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    return re.sub(r"[^A-Za-z0-9._-]+", "_", base)[:120] or "upload"


class ImportService:
    def __init__(
        self,
        ctx: TenantContext,
        imports: ImportRepository,
        rows: ImportRowRepository,
        lookup: MasterDataLookupRepository,
        parties: PartyService,
        products: ProductService,
        audit: AuditRepository,
        events: EventRepository,
        *,
        storage: ObjectStorage,
        mapper: ColumnMapper,
        max_bytes: int,
        max_rows: int,
        max_columns: int,
        permissions: frozenset[Permission],
        opening: OpeningKit | None = None,
    ) -> None:
        self._ctx = ctx
        self._imports = imports
        self._rows = rows
        self._lookup = lookup
        self._parties = parties
        self._products = products
        self._audit = audit
        self._events = events
        self._storage = storage
        self._mapper = mapper
        self._limits = (max_bytes, max_rows, max_columns)
        self._kinds = kinds_for(permissions)
        self._opening = opening

    # ---------------------------------------------------------------- read

    def _read(self, imp: Import) -> ImportRead:
        proposal = [ColumnProposal.model_validate(p) for p in imp.proposal]
        summary = ImportSummary.model_validate(imp.summary or {})
        return ImportRead.model_validate(
            {
                "id": imp.id,
                "kind": imp.kind,
                "status": imp.status,
                "filename": imp.filename,
                "row_count": imp.row_count,
                "headers": imp.headers,
                "proposal": proposal,
                "mapping": imp.mapping,
                "summary": summary,
                "created_at": imp.created_at,
                "completed_at": imp.completed_at,
                "message": _message(imp.status, proposal, summary),
            }
        )

    async def get(self, import_id: uuid.UUID) -> ImportRead:
        return self._read(await self._require(import_id))

    async def list(self, *, cursor: str | None, limit: int | None) -> Page[ImportRead]:
        """Imports of the kinds the caller may import (ADR 0112 §8)."""
        items, next_cursor = await self._imports.list_recent(
            cursor=cursor, limit=limit, kinds=sorted(k.value for k in self._kinds)
        )
        return Page(items=[self._read(i) for i in items], next_cursor=next_cursor)

    async def list_rows(
        self,
        import_id: uuid.UUID,
        *,
        statuses: Collection[ImportRowStatus] | None,
        cursor: str | None,
        limit: int | None,
    ) -> Page[ImportRowRead]:
        imp = await self._require(import_id)
        rows, next_cursor = await self._rows.page_for_import(
            import_id,
            statuses=[s.value for s in statuses] if statuses else None,
            cursor=cursor,
            limit=limit,
        )
        mapping = _mapping(imp)
        return Page(items=[_row_read(mapping, r) for r in rows], next_cursor=next_cursor)

    def template(
        self, kind: ImportKind, fmt: ImportTemplateFormat
    ) -> RenderedTemplate | ImportTemplate:
        """The kind's template, for a caller who may import the kind (ADR 0112 §8)."""
        self._ensure_kind(kind)
        return self.render_template(kind, fmt)

    @staticmethod
    def render_template(
        kind: ImportKind, fmt: ImportTemplateFormat
    ) -> RenderedTemplate | ImportTemplate:
        """The kind's template file, or its field list (`json`)."""
        if fmt is not ImportTemplateFormat.JSON:
            return render(kind, fmt)
        spec = spec_for(kind)
        return ImportTemplate(
            kind=kind,
            fields=[
                ImportTemplateField(
                    field=c.field,
                    header=c.header,
                    required=c.required,
                    note=c.note,
                    example=c.example,
                )
                for c in columns(kind)
            ],
            mapping_required=sorted(spec.mapping_required),
            mapping_one_of=[sorted(group) for group in spec.mapping_one_of],
            ai_mapping=spec.ai_mapping,
        )

    # ---------------------------------------------------------------- upload + proposal

    async def create(self, *, kind: ImportKind, filename: str, data: bytes) -> ImportRead:
        self._ensure_kind(kind)
        max_bytes, max_rows, max_columns = self._limits
        try:
            table = read_table(
                filename, data, max_bytes=max_bytes, max_rows=max_rows, max_columns=max_columns
            )
        except TabularError as exc:
            raise BadRequestError(copy.IMPORTS[exc.code].format(**exc.params)) from exc
        digest = hashlib.sha256(data).hexdigest()
        safe_name = _safe_filename(filename)
        file_key = f"imports/{digest[:2]}/{digest}/{safe_name}"
        await self._storage.put(self._ctx, file_key, data, "application/octet-stream")

        proposal, run_id = await propose_mapping(
            self._ctx, table, kind, self._mapper, ref=f"sha256:{digest}"
        )
        imp = await self._imports.add(
            Import(
                tenant_id=self._ctx.tenant_id,
                kind=kind.value,
                status=ImportStatus.MAPPING_PROPOSED.value,
                filename=safe_name,
                file_key=file_key,
                file_sha256=digest,
                size_bytes=len(data),
                row_count=len(table.rows),
                headers=list(table.headers),
                proposal=[_proposal_read(p).model_dump(mode="json") for p in proposal],
                summary=ImportSummary(pending=len(table.rows)).model_dump(),
                ai_run_id=run_id,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._rows.add_many(
            [
                ImportRow(
                    tenant_id=self._ctx.tenant_id,
                    import_id=imp.id,
                    row_number=r.number,
                    cells=list(r.cells),
                    edits={},
                    status=ImportRowStatus.PENDING.value,
                    errors=[],
                )
                for r in table.rows
            ]
        )
        read = self._read(imp)
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=imp.id,
            summary=f"Uploaded {safe_name} ({len(table.rows)} rows of {kind.value})",
        )
        await self._events.append(
            self._ctx,
            type="import.mapping_proposed",
            subject_type=SUBJECT,
            subject_id=imp.id,
            payload={"kind": kind.value, "rows": len(table.rows), "message": read.message},
        )
        return read

    # ---------------------------------------------------------------- mapping -> validation

    async def confirm_mapping(self, import_id: uuid.UUID, data: ConfirmMapping) -> ImportRead:
        """A person's mapping; every row is validated, nothing is created (ADR 0106 §1). Allowed
        again until a confirm has created something (a person's fixes are kept)."""
        imp = await self._require(import_id, lock=True)
        if imp.status not in (ImportStatus.MAPPING_PROPOSED, ImportStatus.VALIDATED):
            raise ConflictError(copy.IMPORTS["already_done"], details={"code": "already_done"})
        kind = ImportKind(imp.kind)
        mapping = self._validate_mapping(imp, kind, data)
        importer = self._importer(imp)
        await importer.load()
        rows = await self._rows.for_import(import_id)
        decisions = importer.assess_rows([_input(mapping, r) for r in rows])
        for row in rows:
            decision = decisions.get(row.row_number)
            if decision is not None and _apply(row, decision):
                row.version += 1
        await self._rows.flush()
        before = imp.mapping
        imp.mapping = {str(c): f.value for c, f in sorted(mapping.items())}
        imp.status = ImportStatus.VALIDATED.value
        summary = await self._refresh_summary(imp)
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=imp.id,
            summary=f"Mapped columns: {_counts_line(summary)}",
            changes={"mapping": {"from": before, "to": imp.mapping}},
        )
        await self._events.append(
            self._ctx,
            type="import.validated",
            subject_type=SUBJECT,
            subject_id=imp.id,
            payload={
                "kind": kind.value,
                "valid": summary.valid,
                "invalid": summary.invalid,
                "duplicate": summary.duplicate,
            },
        )
        return self._read(imp)

    def _validate_mapping(
        self, imp: Import, kind: ImportKind, data: ConfirmMapping
    ) -> dict[int, ImportField]:
        spec = spec_for(kind)
        allowed = fields_for(kind) | {ImportField.IGNORE}
        mapping: dict[int, ImportField] = {}
        for choice in data.columns:
            if choice.column >= len(imp.headers):
                raise BadRequestError(copy.IMPORTS["unknown_column"].format(column=choice.column))
            if choice.field not in allowed:
                raise BadRequestError(
                    copy.IMPORTS["field_not_allowed"].format(
                        field=choice.field.value, kind=kind.value
                    )
                )
            mapping[choice.column] = choice.field
        mapped = set(mapping.values())
        missing = spec.mapping_required - mapped
        if missing:
            raise BadRequestError(copy.IMPORTS["missing_required"].format(fields=_labels(missing)))
        for group in spec.mapping_one_of:
            if not group & mapped:
                raise BadRequestError(copy.IMPORTS["missing_one_of"].format(fields=_labels(group)))
        return mapping

    # ---------------------------------------------------------------- fixing a row

    async def update_row(
        self,
        import_id: uuid.UUID,
        row_number: int,
        data: ImportRowUpdate,
        *,
        expected_version: int,
    ) -> ImportRowRead:
        """A person's values for some fields of one row, validated at once (ADR 0106 §3). The
        import is locked so a fix and a confirm never interleave."""
        imp = await self._require(import_id, lock=True)
        row = await self._rows.get_by_number(import_id, row_number, lock=True)
        if row is None:
            raise NotFoundError(
                copy.IMPORTS["row_not_found"].format(row=row_number),
                context={"import_id": str(import_id), "row_number": row_number},
            )
        if imp.status not in (ImportStatus.VALIDATED, ImportStatus.COMPLETED):
            raise ConflictError(
                copy.IMPORTS["mapping_not_confirmed"], details={"code": "mapping_not_confirmed"}
            )
        if row.status == ImportRowStatus.CREATED:
            raise ConflictError(
                copy.IMPORTS["row_already_imported"].format(row=row_number),
                details={"code": "row_already_imported", "entity_id": str(row.entity_id)},
            )
        ensure_version(expected_version, row.version)
        kind = ImportKind(imp.kind)
        allowed = fields_for(kind)
        refused = sorted(f for f in data.values if f not in allowed)
        if refused:
            raise UnprocessableError(
                copy.IMPORTS["edit_field_not_allowed"].format(
                    field=label(refused[0]), kind=kind.value
                ),
                details={"code": "field_not_allowed", "fields": [f.value for f in refused]},
            )

        mapping = _mapping(imp)
        mapped = mapped_values(mapping, row.cells)
        before = effective_values(mapping, row.cells, row.edits)
        edits = {**row.edits, **{f.value: (v or "").strip() for f, v in data.values.items()}}
        # A fix that equals the uploaded cell is no fix: the field reads as not edited.
        edits = {k: v for k, v in edits.items() if v != mapped.get(ImportField(k), "")}
        after = effective_values(mapping, row.cells, edits)

        importer = self._importer(imp)
        await importer.load()
        old_status = row.status
        row.edits = edits
        if importer.grouped:
            # A row of a list, order or shipment decides its whole group (ADR 0112 §2).
            others = await self._rows.for_import(import_id)
            decisions = importer.assess_rows([_input(mapping, r) for r in others])
            for other in others:
                decision = decisions.get(other.row_number)
                changed = decision is not None and _apply(other, decision)
                if changed and other.row_number != row_number:
                    other.version += 1
        else:
            # Earlier rows that will be created first, so a fix that copies one reads as a
            # duplicate.
            for earlier in await self._rows.for_import(
                import_id, statuses=[ImportRowStatus.VALID.value], before=row_number
            ):
                importer.assess(
                    effective_values(mapping, earlier.cells, earlier.edits), earlier.row_number
                )
            _apply(row, importer.assess(after, row_number))
        row.version += 1
        await self._rows.flush()
        await self._refresh_summary(imp)

        changes: dict[str, Any] = {
            f"row.{row_number}.{f.value}": {"from": before.get(f), "to": after.get(f)}
            for f in sorted(set(before) | set(after))
            if before.get(f) != after.get(f)
        }
        if old_status != row.status:
            changes[f"row.{row_number}.status"] = {"from": old_status, "to": row.status}
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=imp.id,
            summary=f"Fixed row {row_number} of {imp.filename}"[:500],
            changes=changes,
        )
        await self._events.append(
            self._ctx,
            type="import.row_updated",
            subject_type=SUBJECT,
            subject_id=imp.id,
            payload={"row_number": row_number, "status": row.status},
        )
        return _row_read(mapping, row)

    # ---------------------------------------------------------------- confirm

    async def confirm(self, import_id: uuid.UUID) -> ImportRead:
        """Create the valid rows (ADR 0106 §4). Idempotent: created rows are skipped, so a
        second confirm creates nothing and records nothing; rows fixed since are created."""
        imp = await self._require(import_id, lock=True)
        if imp.status not in (ImportStatus.VALIDATED, ImportStatus.COMPLETED):
            raise ConflictError(
                copy.IMPORTS["mapping_not_confirmed"], details={"code": "mapping_not_confirmed"}
            )
        kind = ImportKind(imp.kind)
        mapping = _mapping(imp)
        importer = self._importer(imp)
        wanted = (ImportRowStatus.VALID.value, ImportRowStatus.DUPLICATE.value)
        rows = await self._rows.for_import(import_id)
        created = changed = 0
        # Grouped kinds need every row (one invalid line holds back its record); the others only
        # the rows that can be created.
        if any(r.status in wanted for r in rows):
            await importer.load()
            decisions = await importer.commit_rows(
                [_input(mapping, r) for r in rows], self._rows.savepoint
            )
        else:
            decisions = {}
        for row in rows:
            decision = decisions.get(row.row_number)
            if decision is None:
                continue
            if _apply(row, decision):
                row.version += 1
                changed += 1
            created += decision.status is ImportRowStatus.CREATED
        if imp.status == ImportStatus.COMPLETED and not changed:
            return self._read(imp)
        await self._rows.flush()
        imp.status = ImportStatus.COMPLETED.value
        imp.completed_at = clock.now()
        summary = await self._refresh_summary(imp)
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=imp.id,
            summary=(
                f"Imported {created} {kind.value}; {summary.duplicate} duplicates, "
                f"{summary.invalid} with errors"
            ),
            changes={"summary": summary.model_dump(), "created_now": created},
        )
        await self._events.append(
            self._ctx,
            type="import.completed",
            subject_type=SUBJECT,
            subject_id=imp.id,
            payload={"kind": kind.value, "created_now": created, **summary.model_dump()},
        )
        return self._read(imp)

    # ---------------------------------------------------------------- helpers

    def _importer(self, imp: Import) -> Importer:
        kind = ImportKind(imp.kind)
        if kind is ImportKind.PARTIES:
            return PartyImporter(self._lookup, self._parties)
        if kind is ImportKind.PRODUCTS:
            return ProductImporter(self._lookup, self._products)
        if kind is ImportKind.CONTACTS:
            return ContactImporter(self._lookup, self._parties)
        if self._opening is None:  # pragma: no cover - wiring error
            raise RuntimeError("open-balance imports are not wired for this service")
        return self._opening.importer(self._ctx, imp)

    def _ensure_kind(self, kind: ImportKind) -> None:
        """The caller may import this kind: the permission creating it by hand needs."""
        if kind not in self._kinds:
            raise PermissionDeniedError(
                copy.IMPORTS["kind_forbidden"].format(kind=label_of_kind(kind)),
                context={"kind": kind.value, "permission": spec_for(kind).permission.value},
            )

    async def _refresh_summary(self, imp: Import) -> ImportSummary:
        summary = ImportSummary.model_validate(await self._rows.counts(imp.id))
        imp.summary = summary.model_dump()
        imp.updated_by = self._ctx.actor_id
        await self._imports.flush()
        return summary

    async def _require(self, import_id: uuid.UUID, *, lock: bool = False) -> Import:
        imp = await (
            self._imports.get_for_update(import_id) if lock else self._imports.get(import_id)
        )
        if imp is None:
            raise NotFoundError(copy.IMPORTS["not_found"], context={"import_id": str(import_id)})
        self._ensure_kind(ImportKind(imp.kind))
        return imp


def label_of_kind(kind: ImportKind) -> str:
    return copy.IMPORT_KIND_LABELS[kind.value]


def _input(mapping: Mapping[int, ImportField], row: ImportRow) -> RowInput:
    return RowInput(
        number=row.row_number,
        values=effective_values(mapping, row.cells, row.edits),
        status=ImportRowStatus(row.status),
        entity_id=row.entity_id,
    )


def _mapping(imp: Import) -> dict[int, ImportField]:
    return {int(c): ImportField(f) for c, f in (imp.mapping or {}).items()}


def _labels(fields: Collection[ImportField]) -> str:
    return ", ".join(sorted(label(f) for f in fields))


def _apply(row: ImportRow, decision: Decision) -> bool:
    """Write a decision onto the row; True when anything changed."""
    errors = [e.as_json() for e in decision.errors][:20]
    reason = decision.reason[:200] if decision.reason else None
    new = (decision.status.value, errors, decision.entity_id, decision.parent_id, reason)
    old = (row.status, row.errors, row.entity_id, row.parent_id, row.duplicate_reason)
    if new == old:
        return False
    row.status, row.errors, row.entity_id, row.parent_id, row.duplicate_reason = new
    return True


def _row_read(mapping: Mapping[int, ImportField], row: ImportRow) -> ImportRowRead:
    edited = {ImportField(k) for k in row.edits}
    column_of: dict[ImportField, int] = {
        f: c for c, f in mapping.items() if f is not ImportField.IGNORE
    }
    errors = []
    for e in row.errors:
        target = ImportField(e["field"]) if e.get("field") else None
        column = column_of.get(target) if target is not None and target not in edited else None
        errors.append(
            RowError(field=target, column=column, code=str(e["code"]), message=str(e["message"]))
        )
    return ImportRowRead(
        row_number=row.row_number,
        status=ImportRowStatus(row.status),
        version=row.version,
        cells=list(row.cells),
        values=effective_values(mapping, row.cells, row.edits),
        edited=sorted(edited),
        errors=errors,
        entity_id=row.entity_id,
        parent_id=row.parent_id,
        duplicate_reason=row.duplicate_reason,
    )


def _counts_line(summary: ImportSummary) -> str:
    return copy.IMPORTS["validated_summary"].format(
        valid=summary.valid, invalid=summary.invalid, duplicate=summary.duplicate
    )


def _message(status: str, proposal: Sequence[ColumnProposal], summary: ImportSummary) -> str:
    if status == ImportStatus.MAPPING_PROPOSED:
        return summary_message(proposal)
    if status == ImportStatus.COMPLETED:
        return copy.IMPORTS["completed_summary"].format(
            created=summary.created, invalid=summary.invalid, duplicate=summary.duplicate
        )
    return _counts_line(summary)
