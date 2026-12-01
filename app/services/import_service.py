"""Excel/CSV imports of parties and products with AI column mapping (BUILD_PROMPT §13, M1).

Upload -> mapping proposal (deterministic header matching first, the `import_column_mapping`
reader only for what's left) -> a person confirms the mapping -> rows are imported through the
Party/Product services (so audit and events are the same as manual entry), with dedupe against
existing records (tax id, email domain, fuzzy name) and within the file. Duplicates are reported,
never merged or overwritten. Every row gets a status and readable errors.
"""

from __future__ import annotations

import builtins
import hashlib
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from app.ai.readers.import_column_mapping import ImportColumnMappingReader, mapping_input
from app.clients.storage.base import ObjectStorage
from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.core.integration_constants import (
    REQUIRED_FIELDS,
    ImportField,
    ImportKind,
    ImportRowStatus,
    ImportStatus,
    fields_for,
)
from app.core.logging import get_logger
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
    ImportResult,
    RowResult,
)
from app.schemas.pagination import Page
from app.services.imports.dedupe import (
    PartyKey,
    ProductKey,
    find_party_duplicate,
    find_product_duplicate,
    party_key,
)
from app.services.imports.mapping import (
    AISuggestion,
    Proposal,
    deterministic_proposal,
    merge_ai,
    resolve_conflicts,
)
from app.services.imports.tabular import Table, TabularError, read_table
from app.services.imports.values import build_party, build_product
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
    """Deterministic matching first; only weak, unmapped or ambiguous columns go to the AI."""
    samples = {i: table.column(i)[:SAMPLE_VALUES] for i in range(len(table.headers))}
    proposal = resolve_conflicts(deterministic_proposal(table.headers, samples, kind))
    pending = [p for p in proposal if p.needs_ai]
    if not pending:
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

    # ---------------------------------------------------------------- read

    def _read(self, imp: Import) -> ImportRead:
        proposal = [ColumnProposal.model_validate(p) for p in imp.proposal]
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
                "summary": imp.summary,
                "created_at": imp.created_at,
                "completed_at": imp.completed_at,
                "message": summary_message(proposal),
            }
        )

    async def get(self, import_id: uuid.UUID) -> ImportResult:
        imp = await self._require(import_id)
        rows = await self._rows.for_import(import_id)
        return ImportResult.model_validate(
            {**self._read(imp).model_dump(), "rows": [RowResult.model_validate(r) for r in rows]}
        )

    async def list(self, *, cursor: str | None, limit: int | None) -> Page[ImportRead]:
        items, next_cursor = await self._imports.list_recent(cursor=cursor, limit=limit)
        return Page(items=[self._read(i) for i in items], next_cursor=next_cursor)

    # ---------------------------------------------------------------- upload + proposal

    async def create(self, *, kind: ImportKind, filename: str, data: bytes) -> ImportRead:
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
                summary={},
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

    # ---------------------------------------------------------------- confirm + import

    async def confirm(self, import_id: uuid.UUID, data: ConfirmMapping) -> ImportResult:
        imp = await self._require(import_id, lock=True)
        if imp.status != ImportStatus.MAPPING_PROPOSED.value:
            raise ConflictError(copy.IMPORTS["already_done"])
        kind = ImportKind(imp.kind)
        mapping = self._validate_mapping(imp, kind, data)
        rows = await self._rows.for_import(import_id)
        counts = {s.value: 0 for s in ImportRowStatus if s is not ImportRowStatus.PENDING}
        if kind is ImportKind.PARTIES:
            await self._import_parties(rows, mapping, counts)
        else:
            await self._import_products(rows, mapping, counts)
        imp.mapping = {str(c): f.value for c, f in sorted(mapping.items())}
        imp.status = ImportStatus.COMPLETED.value
        imp.summary = counts
        imp.completed_at = clock.now()
        imp.updated_by = self._ctx.actor_id
        await self._imports.flush()
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=imp.id,
            summary=(
                f"Imported {counts['created']} {kind.value}; {counts['duplicate']} duplicates, "
                f"{counts['error']} with errors"
            ),
            changes={"summary": counts},
        )
        await self._events.append(
            self._ctx,
            type="import.completed",
            subject_type=SUBJECT,
            subject_id=imp.id,
            payload={"kind": kind.value, **counts},
        )
        return await self.get(import_id)

    def _validate_mapping(
        self, imp: Import, kind: ImportKind, data: ConfirmMapping
    ) -> dict[int, ImportField]:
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
        missing = REQUIRED_FIELDS[kind] - set(mapping.values())
        if missing:
            raise BadRequestError(
                copy.IMPORTS["missing_required"].format(
                    fields=", ".join(sorted(f.value for f in missing))
                )
            )
        return mapping

    async def _import_parties(
        self, rows: Sequence[ImportRow], mapping: Mapping[int, ImportField], counts: dict[str, int]
    ) -> None:
        existing: builtins.list[PartyKey] = [
            party_key(
                id=p.id,
                legal_name=p.legal_name,
                country=p.country,
                tax_values=[str(t.get("value", "")) for t in p.tax_ids],
                domains=p.email_domains,
            )
            for p in await self._lookup.parties_for_dedupe()
        ]
        for row in rows:
            built = build_party(mapping, tuple(row.cells))
            if built.party is None or built.errors:
                self._finish_row(row, ImportRowStatus.ERROR, counts, errors=built.errors)
                continue
            email = built.contact.email if built.contact else None
            candidate = party_key(
                id=None,
                legal_name=built.party.legal_name,
                country=built.party.country,
                tax_values=[t.value for t in built.party.tax_ids],
                domains=[*built.party.email_domains, email],
            )
            duplicate = find_party_duplicate(candidate, existing)
            if duplicate is not None:
                self._finish_row(
                    row,
                    ImportRowStatus.DUPLICATE,
                    counts,
                    entity_id=duplicate.of.id,
                    reason=duplicate.reason,
                )
                continue
            party = await self._parties.create(built.party)
            if built.contact is not None:
                await self._parties.add_contact(party.id, built.contact)
            if built.address is not None:
                await self._parties.add_address(party.id, built.address)
            existing.append(
                PartyKey(
                    party.id,
                    candidate.legal_name,
                    candidate.country,
                    candidate.tax_ids,
                    candidate.domains,
                )
            )
            self._finish_row(row, ImportRowStatus.CREATED, counts, entity_id=party.id)
        await self._rows.flush()

    async def _import_products(
        self, rows: Sequence[ImportRow], mapping: Mapping[int, ImportField], counts: dict[str, int]
    ) -> None:
        existing = [
            ProductKey(p.id, p.sku, p.name, p.hs_code)
            for p in await self._lookup.products_for_dedupe()
        ]
        for row in rows:
            built = build_product(mapping, tuple(row.cells))
            if built.product is None or built.errors:
                self._finish_row(row, ImportRowStatus.ERROR, counts, errors=built.errors)
                continue
            candidate = ProductKey(
                None, built.product.sku, built.product.name, built.product.hs_code
            )
            duplicate = find_product_duplicate(candidate, existing)
            if duplicate is not None:
                other, reason = duplicate
                self._finish_row(
                    row, ImportRowStatus.DUPLICATE, counts, entity_id=other.id, reason=reason
                )
                continue
            product = await self._products.create(built.product)
            existing.append(ProductKey(product.id, product.sku, product.name, product.hs_code))
            self._finish_row(row, ImportRowStatus.CREATED, counts, entity_id=product.id)
        await self._rows.flush()

    @staticmethod
    def _finish_row(
        row: ImportRow,
        status: ImportRowStatus,
        counts: dict[str, int],
        *,
        errors: Sequence[str] = (),
        entity_id: uuid.UUID | None = None,
        reason: str | None = None,
    ) -> None:
        row.status = status.value
        row.errors = list(errors)[:20]
        row.entity_id = entity_id
        row.duplicate_reason = reason[:200] if reason else None
        counts[status.value] += 1

    async def _require(self, import_id: uuid.UUID, *, lock: bool = False) -> Import:
        imp = await (
            self._imports.get_for_update(import_id) if lock else self._imports.get(import_id)
        )
        if imp is None:
            raise NotFoundError(copy.IMPORTS["not_found"], context={"import_id": str(import_id)})
        return imp
