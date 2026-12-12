"""Government data files (ADR 0396): draft a file for a government portal from records, and read
the portal's response file back to record the references it gives.

Packs are resolved per record from its legal entity's country (never the workspace's): `kinds`
is the union over the workspace's entities' packs. Drafting checks access per record, assembles
plain inputs, checks completeness (the kind's `required_fields`, then its `check`) and only then
calls the pack's pure `build`; the file is stored once as a `GOV_FILE` document and linked to each
record. A response file is read (spreadsheets by the core, JSON/XML by the pack), and each row's
reference is applied through `InvoiceTaxService.record_e_invoice` inside its own savepoint, never
overwriting a different reference. Nothing is ever sent anywhere: this module has no network
client, and a person uploads the file on the portal.
"""

from __future__ import annotations

import builtins
import csv
import io
import re
import uuid
from collections.abc import Sequence
from datetime import date
from typing import Any

from pydantic import ValidationError

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    UnprocessableError,
)
from app.core.logging import get_logger
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.entity import LegalEntity  # --- #340
from app.models.gov_file import GovFileRun
from app.models.payments import Invoice
from app.models.shipment import Shipment
from app.packs.base import CountryPack
from app.packs.gov_files import (
    GovFileDirection,
    GovFileFormat,
    GovFileFormatError,
    GovFileInputProblem,
    GovFileKind,
    GovFileRecordType,
    GovFileResponseRow,
    GovFileUpload,
)
from app.packs.registry import get_pack
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.entity import LegalEntityRepository
from app.repositories.gov_file import GovFileRepository
from app.repositories.unit_of_work import UnitOfWork
from app.schemas.document import GeneratedFile
from app.schemas.gov_files import (
    PROBLEM_OUTCOMES,
    GovFileKindRead,
    GovFileOutcome,
    GovFileRowRead,
    GovFileRunRead,
)
from app.schemas.invoice_tax import EInvoiceRecord
from app.schemas.pagination import Page
from app.schemas.records import FileLinkCreate
from app.services.document_service import DocumentService
from app.services.file_service import FileService
from app.services.gov_files.inputs import Assembled, InputAssembler, problems_for
from app.services.imports.tabular import XLSX_MAGIC, TabularError, read_table
from app.services.invoice_tax.service import InvoiceTaxService
from app.services.subject_access import SubjectAccess

log = get_logger("gov_files")

SUBJECT = "gov_file_run"
DOCUMENT_TYPE = "GOV_FILE"
GENERATED = "gov_file.generated"
IMPORTED = "gov_file.imported"
MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 1000
MAX_COLUMNS = 60
_TABULAR = (".xlsx", ".csv", ".txt", ".tsv")
_FORMATS: dict[GovFileFormat, tuple[str, str]] = {
    GovFileFormat.JSON: ("application/json", "json"),
    GovFileFormat.XML: ("application/xml", "xml"),
    GovFileFormat.XLSX: (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "xlsx",
    ),
    GovFileFormat.CSV: ("text/csv", "csv"),
}


def _error(key: str, **details: Any) -> UnprocessableError:
    return UnprocessableError(copy.GOV_FILES[key], details={"code": key, **details})


def _unreadable(reason: str, detail: str) -> UnprocessableError:
    return UnprocessableError(
        copy.GOV_FILES["gov_file_unreadable"].format(detail=detail),
        details={"code": "gov_file_unreadable", "reason": reason},
    )


def pack_label(pack: CountryPack) -> str:
    """The country a pack instance serves (`IT` for the EU pack narrowed to Italy), else its code."""
    return pack.country or pack.code


def _kind_read(pack: CountryPack, kind: GovFileKind) -> GovFileKindRead:
    return GovFileKindRead(
        code=kind.code,
        name=kind.name,
        direction=kind.direction,
        record_type=kind.record_type,
        format=kind.format,
        schema_version=kind.schema_version,
        status=kind.status,
        pack=pack_label(pack),
        member_state=kind.member_state,
        required_fields=list(kind.required_fields),
    )


def _row(
    row: GovFileResponseRow,
    outcome: GovFileOutcome,
    record_id: uuid.UUID | None = None,
    message: str | None = None,
) -> GovFileRowRead:
    return GovFileRowRead(
        line=row.line,
        identifier=row.identifier,
        record_id=record_id,
        outcome=outcome,
        message=message,
    )


def _run_read(run: GovFileRun, rows: list[GovFileRowRead] | None = None) -> GovFileRunRead:
    return GovFileRunRead(
        id=run.id,
        kind_code=run.kind_code,
        pack=run.pack_code,
        direction=GovFileDirection(run.direction),
        record_type=GovFileRecordType(run.record_type),
        record_ids=list(run.record_ids),
        document_id=run.document_id,
        row_count=run.row_count,
        applied_count=run.applied_count,
        problem_count=run.problem_count,
        problems=[GovFileRowRead.model_validate(p) for p in run.problems],
        rows=rows,
        created_by=run.created_by,
        created_at=run.created_at,
    )


# Spreadsheet formula injection (OWASP "CSV injection"): a text cell starting with one of these is
# read as a formula by spreadsheet programs, so the core prefixes it with `'`. Plain numbers
# (a negative amount) are left alone.
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
_PLAIN_NUMBER = re.compile(r"[+-]?\d+(?:\.\d+)?")


def neutral_cell(value: str) -> str:
    if value.startswith(_FORMULA_START) and not _PLAIN_NUMBER.fullmatch(value):
        return f"'{value}"
    return value


def _neutral_csv(data: bytes) -> bytes:
    """Rewritten with the file's own delimiter and standard (RFC 4180) quoting."""
    text = data.decode("utf-8-sig")
    try:
        delimiter = csv.Sniffer().sniff(text[:20_000], delimiters=",;\t|").delimiter
    except csv.Error:
        delimiter = ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows = [[neutral_cell(c) for c in row] for row in reader]
    out = io.StringIO()
    csv.writer(out, delimiter=delimiter, lineterminator="\r\n").writerows(rows)
    return out.getvalue().encode("utf-8")


def _neutral_xlsx(data: bytes) -> bytes:
    from openpyxl import load_workbook

    book = load_workbook(io.BytesIO(data))
    for sheet in book.worksheets:
        for row in sheet.iter_rows():
            for cell in row:
                if isinstance(cell.value, str):
                    cell.value = neutral_cell(cell.value)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def neutralise_formulas(fmt: GovFileFormat, data: bytes) -> bytes:
    """A generated spreadsheet file with every formula-looking text cell made inert."""
    if fmt is GovFileFormat.CSV:
        return _neutral_csv(data)
    if fmt is GovFileFormat.XLSX:
        return _neutral_xlsx(data)
    return data


class GovFileService:
    def __init__(
        self,
        ctx: TenantContext,
        access: SubjectAccess,
        runs: GovFileRepository,
        entities: LegalEntityRepository,
        assembler: InputAssembler,
        documents: DocumentService,
        files: FileService,
        invoice_tax: InvoiceTaxService,
        uow: UnitOfWork,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._access = access
        self._runs = runs
        self._entities = entities
        self._assembler = assembler
        self._documents = documents
        self._files = files
        self._invoice_tax = invoice_tax
        self._uow = uow
        self._audit = audit
        self._events = events

    # ================================================================ kinds

    async def _workspace_packs(self) -> builtins.list[CountryPack]:
        """One pack per country of the workspace's live legal entities (default entity first)."""
        countries = dict.fromkeys(
            e.country.strip().upper() for e in await self._entities.all_live()
        )
        return [get_pack(country) for country in countries]

    def _readable(self) -> builtins.list[GovFileRecordType]:
        return [t for t in GovFileRecordType if self._access.can(SubjectType(t.value))]

    async def kinds(self, record_type: GovFileRecordType | None = None) -> list[GovFileKindRead]:
        """The kinds the packs of the workspace's entities declare, in force today, for the record
        types the caller can read."""
        today = clock.now().date()
        readable = set(self._readable())
        seen: set[tuple[str, str]] = set()
        out: list[GovFileKindRead] = []
        for pack in await self._workspace_packs():
            for kind in pack.gov_file_kinds:
                if not kind.in_force(today) or kind.record_type not in readable:
                    continue
                if record_type is not None and kind.record_type is not record_type:
                    continue
                key = (pack_label(pack), kind.code)
                if key not in seen:
                    seen.add(key)
                    out.append(_kind_read(pack, kind))
        return out

    async def _kind(
        self, code: str, direction: GovFileDirection, on: date
    ) -> tuple[CountryPack, GovFileKind]:
        """A kind some entity's pack declares (422 `gov_file_kind_unknown`), going this way (422
        `gov_file_wrong_direction`)."""
        key = code.strip().upper()
        found = [
            (pack, kind)
            for pack in await self._workspace_packs()
            if (kind := pack.gov_file_kind(key, on)) is not None
        ]
        if not found:
            raise _error("gov_file_kind_unknown", kind_code=key)
        if found[0][1].direction is not direction:
            raise _error("gov_file_wrong_direction", kind_code=key)
        return found[0]

    # ================================================================ generate

    async def _records(
        self, record_type: GovFileRecordType, ids: Sequence[uuid.UUID]
    ) -> builtins.list[Invoice | Shipment]:
        rows: dict[uuid.UUID, Invoice | Shipment] = {}
        if record_type is GovFileRecordType.INVOICE:
            rows.update(await self._runs.invoices(ids))
        else:
            rows.update(await self._runs.shipments(ids))
        missing = [i for i in ids if i not in rows]
        if missing:
            raise NotFoundError(
                copy.GOV_FILES["record_not_found"],
                context={"record_ids": [str(i) for i in missing]},
            )
        return [rows[i] for i in ids]

    async def generate(self, kind_code: str, record_ids: Sequence[uuid.UUID]) -> GovFileRunRead:
        today = clock.now().date()
        _, kind = await self._kind(kind_code, GovFileDirection.EXPORT_FILE, today)
        subject = SubjectType(kind.record_type.value)
        self._access.require_kind(subject, write=True)
        for record_id in record_ids:
            await self._access.require(subject, record_id, write=True)
        records = await self._records(kind.record_type, record_ids)
        entities = await self._assembler.entity_of(r.entity_id for r in records)

        # The kind as each record's own pack declares it; all must be the same kind.
        per_record = [
            get_pack(entities[r.entity_id].country).gov_file_kind(kind.code, today) for r in records
        ]
        own = per_record[0] or next((k for k in per_record if k is not None), None)
        if own is not None:
            kind = own
            if kind.direction is not GovFileDirection.EXPORT_FILE:
                raise _error("gov_file_wrong_direction", kind_code=kind.code)
        outside = [r for r, k in zip(records, per_record, strict=True) if k != kind]
        if outside:
            raise UnprocessableError(
                copy.GOV_FILES["gov_file_kind_not_in_pack"],
                details={
                    "code": "gov_file_kind_not_in_pack",
                    "records": [{"record_id": str(r.id), "record_ref": r.ref} for r in outside],
                },
            )

        assembled: builtins.list[Assembled]
        if kind.record_type is GovFileRecordType.INVOICE:
            invoices = [r for r in records if isinstance(r, Invoice)]
            assembled = await self._assembler.invoices(invoices, entities)
        else:
            shipments = [r for r in records if isinstance(r, Shipment)]
            assembled = await self._assembler.shipments(shipments, entities)
        problems = problems_for(assembled, kind, copy.GOV_FILES[f"cancelled_{subject.value}"])
        if problems:
            raise self._incomplete(problems, assembled)

        assert kind.build is not None  # an export kind builds (GovFileKind checks it)
        data = neutralise_formulas(
            kind.format, kind.build(tuple(a.input for a in assembled), today)
        )
        mime, ext = _FORMATS[kind.format]
        stored = await self._documents.store_generated(
            GeneratedFile(
                document_type_code=DOCUMENT_TYPE,
                data=data,
                mime_type=mime,
                filename=f"{kind.code.lower()}-{today:%Y%m%d}.{ext}",
                doc_number=kind.code,
                own_lineage=True,
            )
        )
        document_id = stored.document.id
        for record_id in record_ids:
            await self._files.link(
                FileLinkCreate(
                    document_id=document_id,
                    subject_type=subject,
                    subject_id=record_id,
                    label=kind.name[:120],
                )
            )
        pack = pack_label(get_pack(entities[records[0].entity_id].country))
        run = await self._add_run(
            kind,
            pack,
            record_ids=list(record_ids),
            document_id=document_id,
            row_count=len(records),
            applied=0,
            problems=[],
        )
        await self._record(
            run,
            GENERATED,
            copy.GOV_FILES["generated"].format(name=kind.name, count=len(records)),
            {"count": len(records), "document_id": str(document_id)},
        )
        url = await self._documents.download_url(document_id)
        read = _run_read(run)
        return read.model_copy(update={"download_url": url.url, "expires_at": url.expires_at})

    @staticmethod
    def _incomplete(
        problems: Sequence[GovFileInputProblem], assembled: Sequence[Assembled]
    ) -> UnprocessableError:
        refs = {a.input.record_id: a.input.ref for a in assembled}
        return UnprocessableError(
            copy.GOV_FILES["gov_file_inputs_incomplete"],
            details={
                "code": "gov_file_inputs_incomplete",
                "records": [
                    {
                        "record_id": str(p.record_id),
                        "record_ref": refs.get(p.record_id),
                        "missing": list(p.missing),
                        "message": p.message,
                        "code": p.code,
                    }
                    for p in problems
                ],
            },
        )

    # ================================================================ import

    def _upload(self, kind: GovFileKind, filename: str, data: bytes) -> GovFileUpload:
        if len(data) > MAX_BYTES:
            raise UnprocessableError(
                copy.GOV_FILES["gov_file_too_large"].format(limit_mb=MAX_BYTES // 2**20),
                details={"code": "gov_file_too_large"},
            )
        if not data.strip():
            raise _unreadable("empty", copy.GOV_FILES["reason_empty"])
        if kind.format not in (GovFileFormat.XLSX, GovFileFormat.CSV):
            return GovFileUpload(data=data, filename=filename)
        name = filename.lower().rsplit("/", 1)[-1]
        if not name.endswith(_TABULAR):
            name = "upload.xlsx" if data.startswith(XLSX_MAGIC) else "upload.csv"
        try:
            table = read_table(
                name, data, max_bytes=MAX_BYTES, max_rows=MAX_ROWS, max_columns=MAX_COLUMNS
            )
        except TabularError as err:
            reason = copy.GOV_FILES.get(f"reason_{err.code}", copy.GOV_FILES["reason_unreadable"])
            params = {"limit": "", "limit_mb": "", **{k: str(v) for k, v in err.params.items()}}
            raise _unreadable(err.code, reason.format(**params)) from err
        return GovFileUpload(
            data=data,
            filename=filename,
            headers=table.headers,
            rows=tuple((r.number, tuple(c or "" for c in r.cells)) for r in table.rows),
        )

    def _parse(self, kind: GovFileKind, upload: GovFileUpload) -> tuple[GovFileResponseRow, ...]:
        assert kind.parse is not None  # a response kind parses (GovFileKind checks it)
        try:
            rows = kind.parse(upload)
        except GovFileFormatError as err:
            raise _unreadable(err.code, err.detail) from err
        except Exception as err:
            # The pack's reader choked on a malformed or hostile file (a parser error, entities
            # refused by defusedxml, nesting too deep). Log the class only, never the content.
            log.info("gov_file_parse_failed", kind_code=kind.code, error=type(err).__name__)
            raise _unreadable("unreadable", copy.GOV_FILES["reason_unreadable"]) from err
        if not rows:
            raise _unreadable("empty", copy.GOV_FILES["reason_empty"])
        if len(rows) > MAX_ROWS:
            raise _unreadable(
                "too_many_rows", copy.GOV_FILES["reason_too_many_rows"].format(limit=MAX_ROWS)
            )
        return rows

    async def import_file(self, kind_code: str, filename: str, data: bytes) -> GovFileRunRead:
        today = clock.now().date()
        declaring, kind = await self._kind(kind_code, GovFileDirection.IMPORT_RESPONSE, today)
        if kind.e_invoice_scheme is None or kind.record_type is not GovFileRecordType.INVOICE:
            raise _error("gov_file_kind_not_supported", kind_code=kind.code)
        self._access.require_kind(SubjectType.INVOICE, write=True)
        rows = self._parse(kind, self._upload(kind, filename, data))

        refs = [r.identifier.strip() for r in rows if r.identifier and r.identifier.strip()]
        invoices = await self._runs.invoices_by_ref(refs)
        entities = await self._assembler.entity_of(i.entity_id for i in invoices.values())
        packs: dict[uuid.UUID | None, CountryPack] = {
            entity_id: get_pack(entity.country) for entity_id, entity in entities.items()
        }
        out: list[GovFileRowRead] = []
        registered: dict[tuple[uuid.UUID, str], set[str]] = {}  # --- #340
        for row in rows:
            out.append(await self._apply(kind, row, invoices, packs, today, entities, registered))

        applied = [r for r in out if r.outcome is GovFileOutcome.APPLIED]
        problems = [r for r in out if r.outcome in PROBLEM_OUTCOMES]
        matched = list(dict.fromkeys(r.record_id for r in out if r.record_id is not None))
        run = await self._add_run(
            kind,
            pack_label(declaring),
            record_ids=matched,
            document_id=None,
            row_count=len(out),
            applied=len(applied),
            problems=[p.model_dump(mode="json") for p in problems],
        )
        await self._record(
            run,
            IMPORTED,
            copy.GOV_FILES["imported"].format(
                name=kind.name, applied=len(applied), problems=len(problems)
            ),
            {"rows": len(out), "applied": len(applied), "problems": len(problems)},
        )
        return _run_read(run, out)

    async def _apply(
        self,
        kind: GovFileKind,
        row: GovFileResponseRow,
        invoices: dict[str, Invoice],
        packs: dict[uuid.UUID | None, CountryPack],
        today: date,
        entities: dict[uuid.UUID | None, LegalEntity] | None = None,
        registered: dict[tuple[uuid.UUID, str], set[str]] | None = None,
    ) -> GovFileRowRead:
        if row.problem is not None:
            return _row(row, GovFileOutcome.INVALID, message=row.problem)
        identifier = (row.identifier or "").strip()
        if not identifier:
            return _row(row, GovFileOutcome.INVALID, message=copy.GOV_FILES["row_no_identifier"])
        invoice = invoices.get(identifier)
        # The kind as the invoice's own entity pack declares it decides the scheme.
        own = (
            packs[invoice.entity_id].gov_file_kind(kind.code, today)
            if invoice is not None
            else None
        )
        if invoice is None or own is None:
            return _row(row, GovFileOutcome.NOT_FOUND, message=copy.GOV_FILES["row_not_found"])
        if own.direction is not GovFileDirection.IMPORT_RESPONSE or own.e_invoice_scheme is None:
            return _row(row, GovFileOutcome.INVALID, invoice.id, copy.GOV_FILES["row_other_kind"])
        # --- #340: the document the portal registered must be this invoice, not a namesake.
        if (mismatch := await self._mismatch(own, row, invoice, entities, registered)) is not None:
            return _row(row, GovFileOutcome.INVALID, message=copy.GOV_FILES[mismatch])
        reference = (row.reference or "").strip()
        if not reference:
            return _row(row, GovFileOutcome.INVALID, invoice.id, copy.GOV_FILES["row_no_reference"])
        try:
            record = EInvoiceRecord(scheme=own.e_invoice_scheme, reference=reference, qr=row.qr)
        except ValidationError:
            return _row(row, GovFileOutcome.INVALID, invoice.id, copy.GOV_FILES["row_invalid"])
        try:
            async with self._uow.savepoint():
                locked = await self._runs.lock_invoice(invoice.id)
                if locked is None:  # gone since it was matched
                    return _row(
                        row, GovFileOutcome.NOT_FOUND, message=copy.GOV_FILES["row_not_found"]
                    )
                if locked.e_invoice_reference is not None:
                    same = (
                        # --- #340: references compare without case (IRNs are hexadecimal)
                        locked.e_invoice_reference.casefold() == reference.casefold()
                        and (locked.e_invoice_scheme or "").upper() == record.scheme
                    )
                    if same:
                        return _row(
                            row,
                            GovFileOutcome.ALREADY_RECORDED,
                            invoice.id,
                            copy.GOV_FILES["row_already_recorded"],
                        )
                    return _row(
                        row, GovFileOutcome.CONFLICT, invoice.id, copy.GOV_FILES["row_conflict"]
                    )
                await self._invoice_tax.record_e_invoice(
                    invoice.id, record, expected_version=locked.version
                )
        except ConflictError:
            return _row(row, GovFileOutcome.CONFLICT, invoice.id, copy.GOV_FILES["row_locked"])
        except UnprocessableError as err:
            return _row(row, GovFileOutcome.INVALID, invoice.id, err.message)
        return _row(row, GovFileOutcome.APPLIED, invoice.id)

    # --- #340
    async def _mismatch(
        self,
        own: GovFileKind,
        row: GovFileResponseRow,
        invoice: Invoice,
        entities: dict[uuid.UUID | None, LegalEntity] | None,
        registered: dict[tuple[uuid.UUID, str], set[str]] | None,
    ) -> str | None:
        """Why the row's document isn't this invoice (a copy key), or None. Generic: the kind
        names which document types are invoices and which registration identifies the seller."""
        if own.invoice_document_types and (
            (row.document_type or "").strip().upper() not in own.invoice_document_types
        ):
            return "row_not_invoice"
        if own.seller_tax_id_type is not None:
            entity = (entities or {}).get(invoice.entity_id)
            ids: set[str] = set()
            if entity is not None:
                key = (entity.id, own.seller_tax_id_type)
                cache = registered if registered is not None else {}
                if key not in cache:
                    cache[key] = await self._runs.registered_tax_ids(*key)
                ids = cache[key]
            if (row.seller_tax_id or "").strip().upper() not in ids:
                return "row_other_seller"
        if row.document_date is not None and row.document_date != invoice.issue_date:
            return "row_other_date"
        return None

    # ================================================================ runs

    async def runs(
        self, *, kind_code: str | None, cursor: str | None, limit: int | None
    ) -> Page[GovFileRunRead]:
        readable = [t.value for t in self._readable()]
        if not readable:
            return Page(items=[], next_cursor=None)
        rows, next_cursor = await self._runs.search(
            kind_code=kind_code.strip().upper() if kind_code else None,
            record_types=readable,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=[_run_read(r) for r in rows], next_cursor=next_cursor)

    # ================================================================ helpers

    async def _add_run(
        self,
        kind: GovFileKind,
        pack: str,
        *,
        record_ids: list[uuid.UUID],
        document_id: uuid.UUID | None,
        row_count: int,
        applied: int,
        problems: list[dict[str, Any]],
    ) -> GovFileRun:
        run = await self._runs.add(
            GovFileRun(
                tenant_id=self._ctx.tenant_id,
                kind_code=kind.code,
                pack_code=pack[:16],
                direction=kind.direction.value,
                record_type=kind.record_type.value,
                record_ids=record_ids,
                document_id=document_id,
                row_count=row_count,
                applied_count=applied,
                problem_count=len(problems),
                problems=problems,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._runs.refresh(run)
        return run

    async def _record(
        self, run: GovFileRun, event: str, summary: str, counts: dict[str, Any]
    ) -> None:
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=run.id,
            summary=summary[:500],
        )
        await self._events.append(
            self._ctx,
            type=event,
            subject_type=SUBJECT,
            subject_id=run.id,
            payload={
                "label": copy.GOV_FILE_EVENTS[event],
                "kind_code": run.kind_code,
                "pack": run.pack_code,
                "record_type": run.record_type,
                **counts,
            },
        )


__all__ = ["GovFileService", "pack_label"]
