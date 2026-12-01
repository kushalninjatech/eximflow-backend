"""Reading a supplier's certificate of analysis into a quality check (QC-01; ADR 0135).

AI path (Document reading switch): the certificate attached to the inspection is read by a
quarantined reader (`CoaReader`) from its pages' text. Every value goes to the document's fields
only through `DocumentFieldService.write_extracted` with the quoted span and page (hard rule 5);
values are never auto-accepted. The document's results rows (`coa.*`) are then matched to the
spec's parameters: by name first (exact, ignoring case, spacing and punctuation), else by the
reader's suggestion when it names a parameter on our list. Matched results enter the inspection
marked for review, linked to their field. Results a person typed or checked are kept.

Manual twin: the results are typed into the inspection (`PATCH /inspections/{id}`), or the
document's fields are entered by hand on the document and read from there.
"""

from __future__ import annotations

import builtins
import re
import uuid
from decimal import Decimal

from app.ai.readers.base import ReaderInput, UntrustedText
from app.ai.readers.coa import CoaReader
from app.ai.schemas.coa_reading import CoaReading, CoaValue
from app.core import copy
from app.core.document_constants import HUMAN_FIELD_STATUSES, EvidenceSource, FieldStatus
from app.core.evidence import WordBox
from app.core.exceptions import ConflictError, UnprocessableError
from app.core.quality_constants import InspectionStatus
from app.core.tenancy import TenantContext
from app.models.document import DocumentField
from app.models.quality import ProductSpecParameter
from app.repositories.document import DocumentRepositories
from app.repositories.quality import QualityRepositories
from app.schemas.document import ExtractedEvidenceIn, ExtractedFieldIn
from app.schemas.quality import CoaReadResult
from app.services.document_field_service import DocumentFieldService
from app.services.document_render_service import words_from_json
from app.services.inspection_service import InspectionService
from app.services.subject_access import ensure_not_archived

WORKFLOW = "quality"
COA_TYPES = frozenset({"COA", "INSP"})
ROW_PREFIX = "coa."
_HEADER_KEYS = {
    "batch_number": "analysis.batch_number",
    "manufacture_date": "analysis.manufacture_date",
    "expiry_date": "analysis.expiry_date",
    "certificate_number": "certificate.number",
    "issue_date": "certificate.issue_date",
    "issuer": "certificate.issuer",
}
_ROW_KEYS = ("parameter", "method", "unit", "specification", "result")


def name_key(name: str) -> str:
    """Names compared without case, spacing or punctuation ("Water (KF)" = "water kf")."""
    return " ".join(re.sub(r"[^\w%]+", " ", name.casefold()).split())


class SupplierCoaService:
    def __init__(
        self,
        ctx: TenantContext,
        inspections: InspectionService,
        repos: QualityRepositories,
        documents: DocumentRepositories,
        reader: CoaReader,
    ) -> None:
        self._ctx = ctx
        self._inspections = inspections
        self._r = repos
        self._documents = documents
        self._reader = reader

    async def read(self, inspection_id: uuid.UUID) -> CoaReadResult:
        inspection = await self._inspections.require(inspection_id, lock=True)
        if inspection.status != InspectionStatus.DRAFT.value:
            raise ConflictError(
                copy.QUALITY["inspection_closed"].format(
                    status=copy.INSPECTION_STATUS_LABELS[inspection.status].lower()
                ),
                details={"code": "inspection_closed"},
            )
        if inspection.supplier_coa_document_id is None:
            raise ConflictError(
                copy.QUALITY["supplier_coa_required"], details={"code": "supplier_coa_required"}
            )
        document_id = inspection.supplier_coa_document_id
        doc = (await self._r.lookups.documents([document_id]))[document_id]
        ensure_not_archived(doc.archived_at)
        if doc.document_type_code not in COA_TYPES:
            raise UnprocessableError(
                copy.QUALITY["supplier_coa_type"], details={"code": "supplier_coa_type"}
            )
        pages = await self._documents.pages.for_document(doc.id)
        texts: builtins.list[str] = []
        sources: dict[int, EvidenceSource] = {}
        for page in pages:
            words = words_from_json(page.words or [])
            if not words:
                continue
            sources[page.page_number] = (
                EvidenceSource.TEXT if page.has_text_layer else EvidenceSource.OCR
            )
            texts.append(f"=== page {page.page_number} ===\n" + "\n".join(_lines(words)))
        if not texts:
            raise ConflictError(
                copy.QUALITY["supplier_coa_no_text"], details={"code": "supplier_coa_no_text"}
            )
        product = await self._r.lookups.product(inspection.product_id)
        assert product is not None
        parameters = await self._r.parameters.for_spec(inspection.spec_id)
        result = await self._reader.read(
            self._ctx,
            ReaderInput([UntrustedText("\n\n".join(texts), "pdf", str(doc.id))]),
            workflow=WORKFLOW,
            node="read_coa",
            shipment_id=inspection.shipment_id,
            prompt_vars={
                "product": product.name,
                "parameters": "\n".join(f"- {p.name}: {p.unit or '-'}" for p in parameters),
            },
        )
        if not result.ok or result.output is None:
            raise UnprocessableError(
                copy.QUALITY["supplier_coa_unreadable"],
                details={"code": "supplier_coa_unreadable", "status": result.status.value},
            )
        reading = result.output
        model = (result.model or "unknown")[:100]
        items = self._items(
            reading,
            model=model,
            prompt_version=result.prompt_version or "unknown",
            ai_run_id=result.run.id,
            sources=sources,
        )
        written = await DocumentFieldService(self._ctx, self._documents).write_extracted(
            doc.id, items
        )
        readings, unmatched = self._match(
            await self._r.lookups.document_rows(doc.id, ROW_PREFIX), reading, parameters
        )
        kept, changes = await self._inspections.put_read_results(inspection, parameters, readings)
        await self._inspections.record_read(
            inspection, changes, document_name=doc.original_filename
        )
        return CoaReadResult(
            inspection=await self._inspections.read(inspection),
            rows_read=len(reading.rows),
            results_filled=len(readings) - len(kept),
            unmatched_parameters=unmatched,
            kept_parameters=kept,
            fields_written=written.written,
            evidence_unboxed=written.unboxed_evidence,
            instructions_detected=reading.contains_instructions_to_ai,
        )

    @staticmethod
    def _items(
        reading: CoaReading,
        *,
        model: str,
        prompt_version: str,
        ai_run_id: uuid.UUID,
        sources: dict[int, EvidenceSource],
    ) -> builtins.list[ExtractedFieldIn]:
        def item(key: str, v: CoaValue, row: int | None) -> ExtractedFieldIn:
            return ExtractedFieldIn(
                field_key=key,
                row_index=row,
                value=v.value,
                confidence=Decimal(str(round(v.confidence, 4))),
                model=model,
                prompt_version=prompt_version[:64],
                ai_run_id=ai_run_id,
                evidence=[
                    ExtractedEvidenceIn(
                        page_number=v.page,
                        quote=v.quote,
                        source=sources.get(v.page, EvidenceSource.TEXT),
                        reader_model=model,
                    )
                ],
                # Never auto-accepted (no calibrated threshold, ADR 0031 §4).
                auto_accept_threshold=None,
            )

        out: builtins.list[ExtractedFieldIn] = []
        for attr, key in _HEADER_KEYS.items():
            value = getattr(reading, attr)
            if value is not None:
                out.append(item(key, value, None))
        seen: set[int] = set()
        for row in reading.rows:
            if row.row in seen:
                continue
            seen.add(row.row)
            for attr in _ROW_KEYS:
                value = getattr(row, attr)
                if value is not None:
                    out.append(item(f"{ROW_PREFIX}{attr}", value, row.row))
        return out

    @staticmethod
    def _match(
        fields: builtins.list[DocumentField],
        reading: CoaReading,
        parameters: builtins.list[ProductSpecParameter],
    ) -> tuple[
        dict[uuid.UUID, tuple[str, str | None, uuid.UUID, uuid.UUID, bool]], builtins.list[str]
    ]:
        """Rows of the document's results table -> spec parameters (each at most once)."""
        rows: dict[int, dict[str, DocumentField]] = {}
        for f in fields:
            if f.row_index is not None:
                rows.setdefault(f.row_index, {})[f.field_key.removeprefix(ROW_PREFIX)] = f
        by_name = {name_key(p.name): p for p in parameters}
        suggested = {r.row: r.matches for r in reading.rows if r.matches}
        readings: dict[uuid.UUID, tuple[str, str | None, uuid.UUID, uuid.UUID, bool]] = {}
        unmatched: builtins.list[str] = []
        for index in sorted(rows):
            cells = rows[index]
            name_field, result_field = cells.get("parameter"), cells.get("result")
            if name_field is None or not name_field.value_text:
                continue
            param = by_name.get(name_key(name_field.value_text))
            if param is None and index in suggested:
                param = by_name.get(name_key(suggested[index] or ""))
            if param is None or param.id in readings:
                unmatched.append(name_field.value_text)
                continue
            if result_field is None or not result_field.value_text:
                continue
            unit_field = cells.get("unit")
            human = FieldStatus(result_field.status) in HUMAN_FIELD_STATUSES
            readings[param.id] = (
                result_field.value_text,
                unit_field.value_text if unit_field is not None else None,
                result_field.document_id,
                result_field.id,
                human,
            )
        return readings, unmatched


def _lines(words: builtins.list[WordBox]) -> builtins.list[str]:
    """A page's words back into its printed lines."""
    lines: builtins.list[builtins.list[str]] = []
    current: int | None = None
    for w in words:
        if current is None or w.line != current:
            lines.append([])
            current = w.line
        lines[-1].append(w.text)
    return [" ".join(parts) for parts in lines]
