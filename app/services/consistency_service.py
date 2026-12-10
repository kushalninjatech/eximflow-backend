"""The consistency view (DOC-09, ADR 0125): the shipment's documents side by side, field by field.

One read, computed when asked (deterministic, no AI, nothing stored):

1. the field matrix the document check works on: `MASTER` (the shipment's master data exactly as
   generated documents print it), `BOOKING`, every current document of the shipment (generated
   ones by the values they printed, received ones by the fields a person or calibrated
   auto-accept vouched for), the transport document record, the letter of credit's terms (`LC`)
   and the export declaration (`EXPORT_DECL`) as recorded;
2. the check engine over that matrix with the workspace's check rules (or the starter rules) and
   the LC terms, as `POST /shipments/{id}/check-runs` would run it;
3. every finding pinned to the cells it is about, joined with the discrepancy a check run
   recorded for it (to accept, dismiss or request a correction from the screen).

Roles that may not see costs never get a cost-bearing document's column (ADR 0025).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Literal

from app.core import clock, copy
from app.core.compose_constants import ComposeDocType
from app.core.customs_constants import CustomsDeclarationStatus
from app.core.document_constants import OTHER_DOCUMENT_TYPE
from app.core.exceptions import NotFoundError
from app.core.rules_constants import DiscrepancyStatus, Severity
from app.core.tenancy import TenantContext
from app.models.check import Discrepancy
from app.models.customs import CustomsDeclaration, CustomsDeclarationLine
from app.models.document import Document
from app.models.letter_of_credit import LetterOfCredit
from app.models.shipment import Shipment
from app.models.shipment_execution import TransportDocument
from app.repositories.compose import ComposeRepositories
from app.repositories.cost_documents import CostDocumentRepository
from app.repositories.customs import (
    CustomsDeclarationLineRepository,
    CustomsDeclarationRepository,
)
from app.rules.checks.engine import display, run_checks
from app.rules.checks.model import CheckInput, CheckRuleSpec, FieldData, Finding, SourceValue
from app.rules.starter import starter_check_rules
from app.schemas.consistency import (
    CellStatus,
    CellValue,
    ColumnKind,
    ConsistencyCell,
    ConsistencyColumn,
    ConsistencyFlag,
    ConsistencyRead,
    ConsistencyRow,
    ConsistencySummary,
)
from app.services.check_service import check_rule_spec, without_presence_on
from app.services.compose.context import ComposeContext, MasterSnapshot
from app.services.compose.loader import SnapshotLoader
from app.services.compose.matrix import (
    Source,
    booking_values,
    build_matrix,
    document_values,
    master_values,
    stored_field_value,
)
from app.services.letter_of_credit_service import terms_of

# The columns DOC-09 always shows (invoice, packing list, bill of lading, letter of credit,
# export declaration), present or not.
CORE_SOURCES: tuple[str, ...] = ("CI", "PL", "BL", "LC", "EXPORT_DECL")
_TRANSPORT_TYPES = ("BL_DRAFT", "BL", "SWB", "AWB", "CMR", "CIM")
_COLUMN_ORDER = ("MASTER", "BOOKING", "CI", "PL", *_TRANSPORT_TYPES, "LC", "EXPORT_DECL")
# Rows in reading order: parties, references, transport, goods, values, dates.
_ROW_ORDER = (
    "consignee.text",
    "notify.text",
    "shipper.name",
    "buyer.name",
    "lc.number",
    "invoice.number",
    "transport.bl_number",
    "transport.awb_number",
    "booking.number",
    "customs.declaration_number",
    "customs.declaration_date",
    "transport.vessel",
    "transport.voyage",
    "transport.pol",
    "transport.pod",
    "transport.etd",
    "transport.eta",
    "transport.shipped_on_board_date",
    "transport.bl_issue_date",
    "goods.description",
    "goods.hs_code",
    "goods.packages_count",
    "goods.net_weight_kg",
    "goods.gross_weight_kg",
    "container.numbers",
    "container.seals",
    "container.equipment",
    "incoterm",
    "invoice.currency",
    "invoice.amount",
    "customs.value",
    "presentation.date",
)
_SEVERITY_RANK = {Severity.BLOCKING: 0, Severity.WARNING: 1, Severity.INFO: 2}
_DECIDED = (DiscrepancyStatus.OPEN, DiscrepancyStatus.ACCEPTED, DiscrepancyStatus.DISMISSED)
_DRAFT_STATES = ("draft", "draft_approved")


@dataclass
class _Column:
    source: str
    kind: ColumnKind
    label: str
    values: dict[str, FieldData] = field(default_factory=dict)
    evidence: dict[str, str] = field(default_factory=dict)
    document_id: uuid.UUID | None = None
    document_version: int | None = None
    document_number: str | None = None
    document_status: str | None = None
    generated: bool = False
    locked: bool = False
    record_id: uuid.UUID | None = None
    record_ref: str | None = None
    # A document's own source of values (the engine includes it even when it carries none).
    is_document: bool = False
    # Received documents: each value's review status (auto_accepted, needs_review, ...).
    field_status: dict[str, str] = field(default_factory=dict)

    def fill(self, values: Mapping[str, FieldData | None], evidence: str) -> None:
        """Add values this column doesn't have yet (a document's own fields win)."""
        for key, value in values.items():
            if value is None or value in ("", [], {}) or key in self.values:
                continue
            self.values[key] = value
            self.evidence[key] = f"{evidence}.{key}"[:500]

    def source_value(self) -> Source:
        return Source(
            key=self.source,
            values=self.values,
            document_id=self.document_id,
            evidence=self.evidence,
        )


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


@dataclass(frozen=True)
class ShipmentMatrix:
    """What a document check run takes: the field matrix, the document sources in it, the LC."""

    fields: dict[str, dict[str, SourceValue]]
    documents: list[str]
    lc_id: uuid.UUID | None
    # Columns that are records without their document (no presence findings about them).
    record_only: frozenset[str] = frozenset()


def _record_only(columns: Iterable[_Column]) -> frozenset[str]:
    return frozenset(
        c.source
        for c in columns
        if c.kind in ("transport_document", "customs_declaration") and c.document_id is None
    )


def _json_value(value: FieldData | None) -> CellValue:
    if isinstance(value, Decimal):
        return format(value, "f")
    return value


def _field_label(key: str) -> str:
    label = copy.FIELD_LABELS.get(key) or copy.CONSISTENCY["fields"].get(key) or key
    return label[:1].upper() + label[1:]


def _source_label(source: str) -> str:
    kind, _, suffix = source.partition("#")
    label = copy.CONSISTENCY["columns"].get(kind) or copy.DOCUMENT_TYPES.get(kind, kind)
    return f"{label} ({suffix})" if suffix else label


def master_columns(
    master: MasterSnapshot | None, shipment: Shipment
) -> tuple[dict[str, FieldData], dict[str, FieldData]]:
    """(MASTER, BOOKING) values: the shipment's data exactly as generated documents print it."""
    if master is None:
        # No goods yet (or goods in several currencies): what the shipment itself records.
        lines = [ln.strip() for ln in (shipment.consignee_text or "").splitlines() if ln.strip()]
        notify = [ln.strip() for ln in (shipment.notify_text or "").splitlines() if ln.strip()]
        out: dict[str, FieldData] = {"incoterm": shipment.incoterm}
        for key, value in (
            ("consignee.text", "\n".join(lines)),
            ("notify.text", "\n".join(notify)),
            ("transport.pol", shipment.pol),
            ("transport.pod", shipment.pod),
            ("invoice.currency", shipment.value_currency),
        ):
            if value:
                out[key] = value
        return out, {}
    ctx = ComposeContext(
        doc_type=ComposeDocType.COO, doc_number="-", doc_date=clock.now().date(), master=master
    )
    values = master_values(ctx)
    # The consignee and notify party count as master data only where the shipment names them
    # (text or party): a buyer's address standing in for an unnamed consignee is no reason to
    # demand one on the bill of lading (the document check's glue matrix did the same).
    if not (shipment.consignee_text or shipment.consignee_id):
        values.pop("consignee.text", None)
    if not (shipment.notify_text or shipment.notify_party_id):
        values.pop("notify.text", None)
    if master.incoterm:
        values["incoterm"] = master.incoterm
    values["shipper.name"] = master.seller.name
    booking = booking_values(ctx)
    b = master.booking
    if b is not None:
        if b.voyage_no:
            booking["transport.voyage"] = b.voyage_no
        if b.booking_number:
            booking["booking.number"] = b.booking_number
        if b.eta is not None:
            booking["transport.eta"] = b.eta.date().isoformat()
    return values, booking


def lc_values(lc: LetterOfCredit) -> dict[str, FieldData | None]:
    """The credit's terms under the field keys documents print them as (UCP 600 terms)."""
    return {
        "lc.number": lc.lc_number,
        "invoice.currency": lc.currency,
        "invoice.amount": lc.amount,
        "transport.pol": lc.port_of_loading,
        "transport.pod": lc.port_of_discharge,
        "goods.description": lc.goods_description,
        "transport.shipped_on_board_date": _iso(lc.latest_shipment_date),
        "presentation.date": _iso(lc.expiry_date),
    }


LC_TAGS = {
    "lc.number": "20",
    "invoice.currency": "32B",
    "invoice.amount": "32B/39A",
    "transport.pol": "44E",
    "transport.pod": "44F",
    "goods.description": "45A",
    "transport.shipped_on_board_date": "44C",
    "presentation.date": "31D",
}


def declaration_values(
    declaration: CustomsDeclaration, lines: Sequence[CustomsDeclarationLine], incoterm: str
) -> dict[str, FieldData | None]:
    """An export declaration as recorded. Its value counts as the invoice amount only when it is
    declared on the shipment's own terms (an FOB value against an FOB invoice)."""
    codes = {ln.tariff_code for ln in lines if ln.tariff_code}
    same_basis = (declaration.value_basis or "").upper() == incoterm.upper()
    return {
        "customs.declaration_number": declaration.number,
        "customs.declaration_date": _iso(declaration.declaration_date),
        "invoice.currency": declaration.currency,
        "customs.value": declaration.value,
        "invoice.amount": declaration.value if same_basis else None,
        "goods.hs_code": codes.pop()
        if len(codes) == 1 and all(ln.tariff_code for ln in lines)
        else None,
    }


def transport_values(record: TransportDocument) -> dict[str, FieldData | None]:
    number_key = (
        "transport.awb_number" if record.document_type_code == "AWB" else ("transport.bl_number")
    )
    return {
        number_key: record.number,
        "transport.shipped_on_board_date": _iso(record.on_board_date),
        "transport.bl_issue_date": _iso(record.issue_date),
        "transport.freight_terms": record.freight_terms,
    }


def _transport_key(record: TransportDocument) -> str:
    if record.document_type_code == "BL" and record.status in _DRAFT_STATES:
        return "BL_DRAFT"
    return record.document_type_code


class ConsistencyService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: ComposeRepositories,
        declarations: CustomsDeclarationRepository,
        declaration_lines: CustomsDeclarationLineRepository,
        cost_documents: CostDocumentRepository,
        *,
        costs_visible: bool,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._declarations = declarations
        self._declaration_lines = declaration_lines
        self._costs = cost_documents
        self._costs_visible = costs_visible

    async def view(self, shipment_id: uuid.UUID) -> ConsistencyRead:
        shipment = await self._shipment(shipment_id)
        columns, lc = await self._gather(shipment, costs_visible=self._costs_visible)
        matrix = build_matrix(c.source_value() for c in columns)
        documents = [c.source for c in columns if c.is_document]
        check_input = CheckInput(fields=matrix, documents=documents)
        rules_source, specs = await self._specs()
        as_of = clock.now().date()
        findings = without_presence_on(
            run_checks(check_input, specs, lc=terms_of(lc) if lc else None, as_of=as_of),
            _record_only(columns),
        )
        recorded = await self._r.discrepancies.for_shipment(shipment.id)
        latest = await self._r.check_runs.latest_for_shipment(shipment.id)
        raw = json.dumps(check_input.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        out_columns = self._column_reads(columns)
        statuses = {c.source: c.field_status for c in columns}
        rows, summary = _rows(out_columns, matrix, findings, recorded, statuses)
        return ConsistencyRead(
            shipment_id=shipment.id,
            shipment_ref=shipment.ref,
            computed_at=clock.now(),
            as_of=as_of,
            rules_source=rules_source,
            letter_of_credit_id=lc.id if lc else None,
            last_check_run_id=latest.id if latest else None,
            last_check_run_at=latest.finished_at if latest else None,
            matrix_sha256=hashlib.sha256(raw.encode()).hexdigest(),
            columns=out_columns,
            rows=rows,
            summary=summary,
        )

    async def matrix(self, shipment_id: uuid.UUID) -> ShipmentMatrix:
        """The field matrix a document check run records its findings from: the same one the
        view shows, every document included (checks are about the paperwork, not who looks)."""
        shipment = await self._shipment(shipment_id)
        columns, lc = await self._gather(shipment, costs_visible=True)
        return ShipmentMatrix(
            fields=build_matrix(c.source_value() for c in columns),
            documents=[c.source for c in columns if c.is_document],
            lc_id=lc.id if lc else None,
            record_only=_record_only(columns),
        )

    async def _shipment(self, shipment_id: uuid.UUID) -> Shipment:
        shipment = await self._r.shipments.shipments.get_live(shipment_id)
        if shipment is None:
            raise NotFoundError(copy.SHIPMENT["not_found"])
        return shipment

    async def _gather(
        self, shipment: Shipment, *, costs_visible: bool
    ) -> tuple[list[_Column], LetterOfCredit | None]:
        columns = await self._columns(shipment, costs_visible=costs_visible)
        lc = await self._r.lookups.letter_of_credit(shipment.lc_id) if shipment.lc_id else None
        if lc is not None:
            col = _Column("LC", "letter_of_credit", _source_label("LC"), record_id=lc.id)
            col.record_ref = lc.lc_number
            for key, value in lc_values(lc).items():
                if value is not None and value != "":
                    col.values[key] = value
                    col.evidence[key] = f"lc:{LC_TAGS[key]}"
            columns.append(col)
        return columns, lc

    # ---------------------------------------------------------------- sources

    async def _columns(self, shipment: Shipment, *, costs_visible: bool) -> list[_Column]:
        master = await SnapshotLoader(self._r, self._ctx.tenant_id).matrix_master(shipment)
        master_vals, booking_vals = master_columns(master, shipment)
        if not booking_vals:
            booking = await self._r.shipments.bookings.current_for(shipment.id)
            if booking is not None:
                for key, value in (
                    ("transport.vessel", booking.vessel_name),
                    ("transport.voyage", booking.voyage_no),
                    ("booking.number", booking.booking_number),
                    ("transport.etd", booking.etd.date().isoformat() if booking.etd else None),
                    ("transport.eta", booking.eta.date().isoformat() if booking.eta else None),
                ):
                    if value:
                        booking_vals[key] = value
        columns = [
            _Column("MASTER", "master", _source_label("MASTER"), values=dict(master_vals)),
            _Column("BOOKING", "booking", _source_label("BOOKING"), values=dict(booking_vals)),
        ]
        for col in columns:
            col.evidence = {k: f"{col.source.lower()}:{k}" for k in col.values}
        by_document = await self._document_columns(
            shipment, master.currency if master else None, costs_visible=costs_visible
        )
        columns += list(by_document.values())
        await self._transport_columns(shipment, columns, by_document)
        await self._declaration_columns(shipment, columns)
        return columns

    async def _document_columns(
        self, shipment: Shipment, currency: str | None, *, costs_visible: bool
    ) -> dict[uuid.UUID, _Column]:
        docs = [
            d
            for d in await self._r.lookups.current_documents(shipment.id)
            if d.document_type_code != OTHER_DOCUMENT_TYPE and d.archived_at is None
        ]
        if not costs_visible:
            hidden = await self._costs.cost_bearing(d.id for d in docs)
            docs = [d for d in docs if d.id not in hidden]
        generated = await self._r.lookups.generated_by_documents([d.id for d in docs])
        # Every stored value, those still waiting for review included: nothing slips through
        # while it waits (ADR 0047); the cell says which ones a person hasn't confirmed.
        fields = await self._r.lookups.document_fields(
            [d.id for d in docs if d.id not in generated]
        )
        received: dict[uuid.UUID, dict[str, FieldData]] = defaultdict(dict)
        evidence: dict[uuid.UUID, dict[str, str]] = defaultdict(dict)
        status: dict[uuid.UUID, dict[str, str]] = defaultdict(dict)
        for f in fields:
            if f.row_index is not None:
                continue
            value = stored_field_value(f.normalized, f.value_text)
            if value is not None and f.field_key not in received[f.document_id]:
                received[f.document_id][f.field_key] = value
                evidence[f.document_id][f.field_key] = f"field:{f.id} status:{f.status}"
                status[f.document_id][f.field_key] = f.status
        counts: dict[str, int] = {}
        out: dict[uuid.UUID, _Column] = {}
        for doc in docs:
            code = doc.document_type_code
            n = counts[code] = counts.get(code, 0) + 1
            key = code if n == 1 else f"{code}#{n}"
            col = self._document_column(key, doc)
            gen = generated.get(doc.id)
            if gen is not None:
                cur = (gen.context.get("master") or {}).get("currency") or currency
                col.values = dict(document_values(gen.fields, cur))
                col.evidence = {k: f"printed:{k}" for k in col.values}
                col.generated = True
            else:
                col.values = received[doc.id]
                col.evidence = evidence[doc.id]
                col.field_status = status[doc.id]
            out[doc.id] = col
        return out

    @staticmethod
    def _document_column(key: str, doc: Document) -> _Column:
        return _Column(
            key,
            "document",
            _source_label(key),
            document_id=doc.id,
            document_version=doc.version,
            document_number=doc.doc_number,
            document_status=doc.status,
            locked=doc.locked_at is not None,
            is_document=True,
        )

    async def _transport_columns(
        self, shipment: Shipment, columns: list[_Column], by_document: dict[uuid.UUID, _Column]
    ) -> None:
        """The transport document record (SHP-14) fills its document's column, or stands as its
        own column (BL_DRAFT while a draft, BL once issued) when no file is attached."""
        records = await self._r.shipments.transport_documents.for_shipment(shipment.id)
        records = sorted(records, key=lambda r: (r.level != "master", r.created_at, r.id))
        for record in records:
            linked = next(
                (
                    by_document[d]
                    for d in (record.document_id, record.draft_document_id)
                    if d is not None and d in by_document
                ),
                None,
            )
            key = _transport_key(record)
            col = linked or next((c for c in columns if c.source == key), None)
            if col is None:
                col = _Column(key, "transport_document", _source_label(key), is_document=True)
                columns.append(col)
            if col.record_id is None:
                col.record_id = record.id
                col.record_ref = record.number
            col.fill(transport_values(record), "transport_documents")

    async def _declaration_columns(self, shipment: Shipment, columns: list[_Column]) -> None:
        rows = [
            d
            for d in await self._declarations.for_shipment(shipment.id)
            if d.trade_direction == "export"
            and d.status != CustomsDeclarationStatus.CANCELLED.value
        ]
        if not rows:
            return
        lines = await self._declaration_lines.for_declarations([d.id for d in rows])
        for n, declaration in enumerate(sorted(rows, key=lambda d: (d.created_at, d.id)), 1):
            key = "EXPORT_DECL" if n == 1 else f"EXPORT_DECL#{n}"
            col = next((c for c in columns if c.source == key), None)
            if col is None:
                col = _Column(key, "customs_declaration", _source_label(key), is_document=True)
                columns.append(col)
            col.record_id = declaration.id
            col.record_ref = declaration.number
            col.fill(
                declaration_values(declaration, lines.get(declaration.id, []), shipment.incoterm),
                "customs_declarations",
            )

    async def _specs(self) -> tuple[Literal["tenant", "starter"], list[CheckRuleSpec]]:
        rows = await self._r.check_rules.all_rules()
        if not rows:
            return "starter", list(starter_check_rules())
        return "tenant", [check_rule_spec(r) for r in rows]

    @staticmethod
    def _column_reads(columns: list[_Column]) -> list[ConsistencyColumn]:
        by_source = {c.source: c for c in columns}
        keys = list(by_source)
        for fixed in CORE_SOURCES:
            if fixed not in by_source and not (fixed == "BL" and "BL_DRAFT" in by_source):
                keys.append(fixed)

        def rank(key: str) -> tuple[int, str]:
            kind = key.split("#", 1)[0]
            return (
                _COLUMN_ORDER.index(kind) if kind in _COLUMN_ORDER else len(_COLUMN_ORDER),
                key,
            )

        out: list[ConsistencyColumn] = []
        for key in sorted(keys, key=rank):
            col = by_source.get(key)
            kind = key.split("#", 1)[0]
            core = kind in CORE_SOURCES or kind == "BL_DRAFT"
            if col is None:
                missing_kind: ColumnKind = (
                    "letter_of_credit"
                    if key == "LC"
                    else "customs_declaration"
                    if key == "EXPORT_DECL"
                    else "document"
                )
                out.append(
                    ConsistencyColumn(
                        source=key,
                        kind=missing_kind,
                        label=_source_label(key),
                        core=True,
                        present=False,
                    )
                )
                continue
            out.append(
                ConsistencyColumn(
                    source=col.source,
                    kind=col.kind,
                    label=col.label,
                    core=core,
                    present=True,
                    document_id=col.document_id,
                    document_version=col.document_version,
                    document_number=col.document_number,
                    document_status=col.document_status,
                    generated=col.generated,
                    locked=col.locked,
                    record_id=col.record_id,
                    record_ref=col.record_ref,
                )
            )
        return out


# ---------------------------------------------------------------- rows (pure)


def _decisions(
    recorded: Iterable[Discrepancy],
) -> tuple[dict[str, Discrepancy], dict[tuple[str, str, str | None], Discrepancy]]:
    by_fingerprint: dict[str, Discrepancy] = {}
    by_rule: dict[tuple[str, str, str | None], Discrepancy] = {}
    for d in recorded:
        if d.status not in _DECIDED:
            continue
        by_fingerprint[d.fingerprint] = d
        key = (d.rule_key, d.field_key, d.subject_source)
        # An open one wins over a decided one of the same rule, field and document.
        if key not in by_rule or d.status == DiscrepancyStatus.OPEN:
            by_rule[key] = d
    return by_fingerprint, by_rule


def _rows(
    columns: Sequence[ConsistencyColumn],
    matrix: Mapping[str, Mapping[str, SourceValue]],
    findings: Sequence[Finding],
    recorded: Sequence[Discrepancy],
    field_status: Mapping[str, Mapping[str, str]] | None = None,
) -> tuple[list[ConsistencyRow], ConsistencySummary]:
    by_fingerprint, by_rule = _decisions(recorded)
    flags: dict[tuple[str, str], list[ConsistencyFlag]] = defaultdict(list)
    unrecorded = 0
    for f in findings:
        found = by_fingerprint.get(f.fingerprint) or by_rule.get(
            (f.rule_key, f.field_key, f.subject_source)
        )
        if found is None:
            unrecorded += 1
        roles: dict[str, Literal["subject", "reference", "lc"]] = {}
        for ev in f.sources:
            if ev.role != "lc":
                roles.setdefault(ev.source, ev.role)
        if f.subject_source is not None:
            roles[f.subject_source] = "subject"
        if any(ev.role == "lc" for ev in f.sources) and "LC" in {c.source for c in columns}:
            roles.setdefault("LC", "lc")
        for source, role in roles.items():
            flags[(f.field_key, source)].append(
                ConsistencyFlag(
                    rule_key=f.rule_key,
                    rule_name=f.rule_name,
                    severity=f.severity,
                    role=role,
                    explanation=f.explanation,
                    suggested_fix=f.suggested_fix,
                    reference=f.reference,
                    discrepancy_id=found.id if found else None,
                    decision=DiscrepancyStatus(found.status) if found else None,
                )
            )
    document_sources = {c.source for c in columns if c.kind not in ("master", "booking")}
    keys = {
        key
        for key, by_source in matrix.items()
        if any(s in document_sources and not sv.is_empty for s, sv in by_source.items())
    } | {key for key, _ in flags}

    def order(key: str) -> tuple[int, str]:
        return (_ROW_ORDER.index(key) if key in _ROW_ORDER else len(_ROW_ORDER), key)

    rows: list[ConsistencyRow] = []
    blocking = warnings = info = mismatched = 0
    for key in sorted(keys, key=order):
        cells: list[ConsistencyCell] = []
        for col in columns:
            sv = matrix.get(key, {}).get(col.source)
            cell_flags = sorted(
                flags.get((key, col.source), []),
                key=lambda fl: (_SEVERITY_RANK[fl.severity], fl.rule_key),
            )
            subject = [fl for fl in cell_flags if fl.role == "subject"]
            has_value = sv is not None and not sv.is_empty
            status: CellStatus
            if subject and not has_value:
                status = "missing"
            elif any(fl.severity is not Severity.INFO for fl in subject):
                status = "mismatch"
            elif subject:
                status = "info"
            else:
                status = "ok" if has_value else "empty"
            for fl in subject:
                if fl.severity is Severity.BLOCKING:
                    blocking += 1
                elif fl.severity is Severity.WARNING:
                    warnings += 1
                else:
                    info += 1
            cells.append(
                ConsistencyCell(
                    source=col.source,
                    value=display(sv.value) if has_value and sv is not None else None,
                    raw=_json_value(sv.value) if sv is not None else None,
                    document_id=sv.document_id if sv is not None else None,
                    evidence_ref=sv.evidence_ref if sv is not None else None,
                    status=status,
                    severity=subject[0].severity if subject else None,
                    flags=cell_flags,
                    field_status=(field_status or {}).get(col.source, {}).get(key)
                    if has_value
                    else None,
                )
            )
        severities = [c.severity for c in cells if c.severity is not None]
        worst = min(severities, key=lambda s: _SEVERITY_RANK[s]) if severities else None
        row_status: Literal["ok", "mismatch", "info"] = (
            "ok" if worst is None else "info" if worst is Severity.INFO else "mismatch"
        )
        mismatched += row_status == "mismatch"
        rows.append(
            ConsistencyRow(
                field_key=key,
                label=_field_label(key),
                status=row_status,
                severity=worst,
                cells=cells,
            )
        )
    summary = ConsistencySummary(
        fields=len(rows),
        mismatched_fields=mismatched,
        blocking=blocking,
        warnings=warnings,
        info=info,
        unrecorded=unrecorded,
        open_discrepancies=sum(1 for d in recorded if d.status == DiscrepancyStatus.OPEN),
    )
    return rows, summary
