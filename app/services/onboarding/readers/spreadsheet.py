"""Spreadsheets become a normal import (IMX-02, ADR 0724 decision 1; #684).

A customer's Excel/CSV sheet is not turned into proposals: it becomes an `imports` row in the
existing wizard (map columns, fix rows, confirm), linked from the batch. The kind (parties,
products or contacts) is picked from the headers by rules only, never by a model. AI column
mapping still runs inside `ImportService.create` when its switch is on, exactly as in the wizard.
The sheet's cells are copied as text; nothing in them is followed.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from app.ai.readers.import_column_mapping import ImportColumnMappingReader
from app.core.ai_features import AIFeature
from app.core.integration_constants import REQUIRED_FIELDS, ImportKind
from app.core.onboarding_constants import FileReason, FileStatus
from app.core.permissions import Permission
from app.db.session import tenant_session
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.imports import (
    ImportRepository,
    ImportRowRepository,
    MasterDataLookupRepository,
)
from app.repositories.party import ContactRepository, PartyAddressRepository, PartyRepository
from app.repositories.product import ProductDGRepository, ProductRepository
from app.repositories.reliability import TimerRepository
from app.services.import_service import (
    SAMPLE_VALUES,
    ColumnMapper,
    ImportService,
    NoColumnMapper,
    ReaderColumnMapper,
)
from app.services.imports.mapping import deterministic_proposal, resolve_conflicts
from app.services.imports.tabular import TabularError, read_table
from app.services.onboarding.handlers import (
    FileFacts,
    FileHandler,
    FileJob,
    HandlerDeps,
    HandlerResult,
)
from app.services.party_service import PartyService
from app.services.product_service import ProductService

# Order breaks nothing: a tie between two qualifying kinds is "unclear".
SHEET_KINDS = (ImportKind.PARTIES, ImportKind.PRODUCTS, ImportKind.CONTACTS)


def pick_kind(
    headers: Sequence[str], samples: Mapping[int, Sequence[str]] | None = None
) -> ImportKind | None:
    """The kind whose required fields the headers map, the one mapping the most columns; None on
    a tie between kinds or when none qualifies. Pure, deterministic."""
    values = samples or {}
    scored: list[tuple[int, ImportKind]] = []
    for kind in SHEET_KINDS:
        proposal = resolve_conflicts(deterministic_proposal(headers, values, kind))
        mapped = [p for p in proposal if p.mapped]
        fields = {p.field for p in mapped}
        if REQUIRED_FIELDS[kind] <= fields:
            scored.append((len(mapped), kind))
    if not scored:
        return None
    scored.sort(key=lambda item: item[0], reverse=True)
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        return None
    return scored[0][1]


def build_spreadsheet_handler(deps: HandlerDeps) -> FileHandler:
    """Reads the sheet, picks the kind, creates the linked import (`read` + `import_id`)."""
    settings = deps.settings

    async def handle(job: FileJob) -> HandlerResult:
        try:
            table = read_table(
                job.filename,
                job.data,
                max_bytes=settings.import_max_bytes,
                max_rows=settings.import_max_rows,
                max_columns=settings.import_max_columns,
            )
        except TabularError:
            return HandlerResult(
                status=FileStatus.NEEDS_MANUAL, reason=FileReason.SPREADSHEET_UNREADABLE
            )
        samples = {i: table.column(i)[:SAMPLE_VALUES] for i in range(len(table.headers))}
        kind = pick_kind(table.headers, samples)
        if kind is None:
            return HandlerResult(
                status=FileStatus.NEEDS_MANUAL, reason=FileReason.SPREADSHEET_KIND_UNCLEAR
            )
        mapper: ColumnMapper = (
            ReaderColumnMapper(ImportColumnMappingReader(deps.router))
            if await deps.features.enabled(job.ctx, AIFeature.IMPORT_MAPPING)
            else NoColumnMapper()
        )
        async with tenant_session(job.ctx, deps.sessions) as db:
            audit, events = AuditRepository(db), EventRepository(db)
            service = ImportService(
                job.ctx,
                ImportRepository(db),
                ImportRowRepository(db),
                MasterDataLookupRepository(db),
                PartyService(
                    job.ctx,
                    PartyRepository(db),
                    PartyAddressRepository(db),
                    ContactRepository(db),
                    audit,
                    events,
                ),
                ProductService(
                    job.ctx,
                    ProductRepository(db),
                    ProductDGRepository(db),
                    audit,
                    events,
                    TimerRepository(db),
                ),
                audit,
                events,
                storage=deps.storage,
                mapper=mapper,
                max_bytes=settings.import_max_bytes,
                max_rows=settings.import_max_rows,
                max_columns=settings.import_max_columns,
                permissions=frozenset({Permission.MASTER_WRITE}),
                opening=None,
            )
            created = await service.create(kind=kind, filename=job.filename, data=job.data)
        return HandlerResult(
            status=FileStatus.READ,
            import_id=created.id,
            facts=FileFacts(doc_type=f"sheet:{kind.value}"),
        )

    return handle
