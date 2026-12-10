"""Run the ExtractionGraph over synthetic documents without a database and score the result.

The graph is the production code; only its ports are in memory: page words come from rendering
the synthetic PDF with the production PDFium renderer, scans get OCR words from `FakeOcr` scripted
with the clean page's words (a share garbled, as real OCR would), and writes use the same status
rules as `DocumentFieldService.write_extracted`.

Two reader modes:
- `scripted` (fast, deterministic, no keys): the fake LLM provider answers from ground truth, with
  controlled misreads on degraded scans and an independent, correct second opinion. This proves
  the pipeline and the metrics code, not model quality.
- `live`: the real providers through the real `ModelRouter` (costs money; `-m eval`).
"""

from __future__ import annotations

import asyncio
import importlib.util
import random
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from types import ModuleType
from typing import Any

from app.ai.extraction.registry import FieldRegistry, FieldSpec, TypeSpec
from app.ai.extraction.validation import check_value, comparable
from app.ai.graphs.extraction import (
    DocumentSnapshot,
    ExtractionGraph,
    ExtractionSettings,
    ExtractionState,
    PageInput,
    PageWords,
)
from app.ai.prompts.registry import get_prompt_registry
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import get_router_config
from app.ai.router.recording import InMemoryRecorder
from app.ai.router.router import ModelRouter
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.base import LLMProvider, LLMRequest
from app.clients.llm.fake import FakeLLMProvider, ScriptItem
from app.clients.ocr.base import OcrPage, OcrWord
from app.clients.ocr.fake import FakeOcr
from app.clients.rendering.base import RenderedPage, RenderLimits
from app.clients.rendering.pdfium import PdfiumRenderer
from app.core.constants import ActorType
from app.core.document_constants import (
    DocumentSource,
    EvidenceSource,
    FieldDataType,
    FieldNormalizer,
    FieldStatus,
)
from app.core.evidence import WordBox, find_evidence
from app.core.field_status import initial_status
from app.core.tenancy import TenantContext
from app.schemas.document import ExtractedFieldIn, ExtractionWriteResult
from app.services.extraction_service import readers_for
from evals.suites.extraction.metrics import ExtractionReport, FieldOutcome, report
from evals.synth.documents import TruthField
from evals.synth.generate import SynthFile, SynthShipment

ROOT = Path(__file__).resolve().parents[3]
MIGRATION = ROOT / "alembic" / "versions" / "0013_documents.py"
LIMITS = RenderLimits(dpi=100, max_px=2000, max_pages=20)
SECOND_OPINION_MODEL = "gpt-6.2-astra"


# ---------------------------------------------------------------- registry (as migration 0013 seeds it)


def _migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("eximflow_migration_0013", MIGRATION)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@lru_cache
def registry() -> FieldRegistry:
    m = _migration()
    fields = [
        FieldSpec(
            key=key,
            label=label,
            data_type=FieldDataType(data_type),
            normalizer=FieldNormalizer(normalizer) if normalizer else None,
            is_row_field=row,
            is_high_stakes=high,
            is_sensitive=sensitive,
        )
        for key, label, data_type, normalizer, _src, _grp, row, high, sensitive in m.CANONICAL_FIELDS
    ]
    types = [
        TypeSpec(code=code, name=name, expected_fields=tuple(dict.fromkeys(expected)))
        for code, name, _cat, _issuer, _gen, _dirs, expected, _desc in m.DOCUMENT_TYPES
    ]
    # Later migrations that widen what a type reads (0731: broker checklist, shipping bill).
    spec = importlib.util.spec_from_file_location(
        "eximflow_migration_0731", MIGRATION.parent / "0731_customs_reading_fields.py"
    )
    assert spec is not None
    assert spec.loader is not None
    later = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(later)
    fields += [
        FieldSpec(
            key=key,
            label=label,
            data_type=FieldDataType(data_type),
            normalizer=FieldNormalizer(normalizer) if normalizer else None,
            is_row_field=row,
            is_high_stakes=high,
        )
        for key, label, data_type, normalizer, _grp, row, high, _order in later.CANONICAL_FIELDS
    ]
    types += [
        TypeSpec(code=code, name=code, expected_fields=later.EXPECTED_FIELDS)
        for code in later.PREVIOUS
    ]
    return FieldRegistry.build(fields, types)


# ---------------------------------------------------------------- pages


@dataclass
class PreparedDocument:
    document_id: uuid.UUID
    kind: str
    file: SynthFile
    pages: list[RenderedPage]
    ocr_pages: dict[int, list[OcrWord]] = field(default_factory=dict)


async def _render(pdf: bytes) -> list[RenderedPage]:
    return [p async for p in PdfiumRenderer().render_pages(pdf, "application/pdf", LIMITS)]


def _garble(text: str, rng: random.Random) -> str:
    swaps = {"0": "O", "1": "l", "5": "S", "8": "B", "O": "0", "l": "1"}
    chars = list(text)
    spots = [i for i, c in enumerate(chars) if c in swaps]
    if spots:
        i = rng.choice(spots)
        chars[i] = swaps[chars[i]]
    return "".join(chars)


async def prepare(
    kind: str, f: SynthFile, *, rng: random.Random, ocr_error_rate: float = 0.03
) -> PreparedDocument:
    pages = await _render(f.pdf)
    doc = PreparedDocument(uuid.uuid4(), kind, f, pages)
    if f.degraded:
        clean = await _render(f.clean_pdf)
        for page, truth in zip(pages, clean, strict=False):
            words = []
            for w in truth.words:
                garbled = rng.random() < ocr_error_rate
                text = _garble(w.text, rng) if garbled else w.text
                conf = rng.uniform(0.35, 0.6) if garbled else rng.uniform(0.82, 0.97)
                words.append(OcrWord(text, w.x0, w.y0, w.x1, w.y1, w.line, conf))
            doc.ocr_pages[page.number] = words
    return doc


# ---------------------------------------------------------------- in-memory ports


@dataclass
class Written:
    item: ExtractedFieldIn
    status: FieldStatus
    boxed: bool


class InMemoryPorts:
    def __init__(
        self,
        docs: Mapping[uuid.UUID, PreparedDocument],
        thresholds: Mapping[str, Decimal],
        shipment_id: uuid.UUID | None = None,
    ) -> None:
        self._docs = docs
        self._thresholds = dict(thresholds)
        self._ocr_words: dict[tuple[uuid.UUID, int], OcrPage] = {}
        self.shipment_id = shipment_id
        self.written: dict[uuid.UUID, list[Written]] = {}
        self.checks: list[tuple[uuid.UUID, uuid.UUID]] = []

    async def load_document(self, document_id: uuid.UUID) -> DocumentSnapshot | None:
        doc = self._docs.get(document_id)
        if doc is None:
            return None
        return DocumentSnapshot(
            document_id=document_id,
            document_type_code=doc.kind,
            source=DocumentSource.RECEIVED,
            shipment_id=self.shipment_id,
            render_ready=True,
            pages=[
                PageInput(
                    page_number=p.number,
                    image_key=f"{document_id}/{p.number}",
                    has_text_layer=p.has_text_layer,
                    has_words=p.has_text_layer or (document_id, p.number) in self._ocr_words,
                )
                for p in doc.pages
            ],
        )

    def _page(self, document_id: uuid.UUID, number: int) -> RenderedPage:
        return next(p for p in self._docs[document_id].pages if p.number == number)

    async def page_words(self, document_id: uuid.UUID, page_number: int) -> PageWords:
        page = self._page(document_id, page_number)
        if page.words:
            return PageWords(list(page.words), EvidenceSource.TEXT)
        ocr = self._ocr_words.get((document_id, page_number))
        if ocr is None:
            return PageWords([], EvidenceSource.TEXT)
        return PageWords(ocr.word_boxes, EvidenceSource.OCR, [w.confidence for w in ocr.words])

    async def page_image(self, image_key: str) -> bytes:
        doc_id, number = image_key.split("/")
        return self._page(uuid.UUID(doc_id), int(number)).png

    async def save_ocr_words(self, document_id: uuid.UUID, page_number: int, page: OcrPage) -> None:
        self._ocr_words[(document_id, page_number)] = page

    async def thresholds(self, field_keys: Sequence[str]) -> dict[str, Decimal]:
        return {k: v for k, v in self._thresholds.items() if k in field_keys}

    async def write_fields(
        self, document_id: uuid.UUID, items: list[ExtractedFieldIn]
    ) -> ExtractionWriteResult:
        """The status rules of `DocumentFieldService.write_extracted`, without a database."""
        out: list[Written] = []
        unboxed = 0
        for item in items:
            boxed = False
            for ev in item.evidence:
                words: list[WordBox] = (await self.page_words(document_id, ev.page_number)).words
                match = find_evidence(ev.quote, words)
                unboxed += match is None
                boxed |= match is not None and match.aligned
            status = initial_status(
                confidence=item.confidence,
                threshold=item.auto_accept_threshold,
                has_boxed_evidence=boxed,
                validators_passed=item.validators_passed,
            )
            out.append(Written(item, status, boxed))
        self.written[document_id] = out
        auto = sum(w.status is FieldStatus.AUTO_ACCEPTED for w in out)
        return ExtractionWriteResult(
            written=len(out),
            auto_accepted=auto,
            needs_review=len(out) - auto,
            skipped=[],
            unboxed_evidence=unboxed,
        )

    async def trigger_check(self, shipment_id: uuid.UUID, document_id: uuid.UUID) -> None:
        self.checks.append((shipment_id, document_id))


# ---------------------------------------------------------------- scripted readers


def reading_from_truth(
    truth: Sequence[TruthField],
    *,
    rng: random.Random,
    degraded: bool,
    misread_rate: float,
    confidence: float,
    exact: bool = False,
) -> dict[str, Any]:
    """A `DocumentReading` as a careful model would return it, with controlled misreads."""
    fields: list[dict[str, Any]] = []
    rows: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for t in truth:
        value, quote, conf = t.value, t.quote, confidence
        if not exact and degraded and rng.random() < misread_rate:
            wrong = _garble(t.value, rng)
            if wrong != t.value:
                value, quote, conf = wrong, t.quote.replace(t.value, wrong), 0.55
        reading = {"key": t.key, "value": value, "quote": quote, "page": 1, "confidence": conf}
        if t.row is None:
            fields.append(reading)
        else:
            table = "line" if t.key.startswith("line.") else "equipment"
            rows.setdefault((table, t.row), []).append(reading)
    return {
        "fields": fields,
        "rows": [{"table": tb, "row": r, "cells": c} for (tb, r), c in sorted(rows.items())],
        "contains_instructions_to_ai": False,
    }


class ScriptedProviders:
    """Fake providers that answer every document task from the current document's truth."""

    def __init__(self, *, seed: int = 0, misread_rate: float = 0.2) -> None:
        self.current: SynthFile | None = None
        self._rng = random.Random(seed)
        self._misread = misread_rate
        self.providers: dict[str, LLMProvider] = {
            name: FakeLLMProvider(provider_name=name, default=self._answer)
            for name in ("anthropic", "openai", "google")
        }

    def _answer(self, request: LLMRequest) -> ScriptItem:
        assert self.current is not None
        f = self.current
        truth = f.doc.truth()
        if request.task == "document_type":
            return {
                "document_type": f.doc.doc_type,
                "confidence": 0.9,
                "evidence": [f.doc.title],
                "contains_instructions_to_ai": False,
            }
        if request.task == "document_fields_second_opinion":
            return reading_from_truth(
                truth,
                rng=self._rng,
                degraded=f.degraded,
                misread_rate=0,
                confidence=0.9,
                exact=True,
            )
        if request.task.startswith("document_fields"):
            return reading_from_truth(
                truth,
                rng=self._rng,
                degraded=f.degraded,
                misread_rate=self._misread,
                confidence=0.85 if f.degraded else 0.95,
            )
        return {"kind": "name", "equivalent": False, "explanation": "Different.", "confidence": 0.5}


def build_router(providers: Mapping[str, LLMProvider]) -> tuple[ModelRouter, InMemoryRecorder]:
    recorder = InMemoryRecorder()
    router = ModelRouter(
        get_router_config(),
        providers,
        prompts=get_prompt_registry(),
        recorder=recorder,
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal("1000"), requests_per_minute=1_000_000
        ),
    )
    return router, recorder


# ---------------------------------------------------------------- scoring


def _norm(key: str, value: str) -> str:
    spec = registry().fields.get(key)
    if spec is None:
        return " ".join(value.casefold().split())
    return comparable(value, check_value(spec, value).normalized)


def outcomes_for(doc: PreparedDocument, written: Sequence[Written]) -> list[FieldOutcome]:
    truth = {(t.key, t.row): t.value for t in doc.file.doc.truth()}
    seen: set[tuple[str, int | None]] = set()
    out: list[FieldOutcome] = []
    for w in written:
        ident = (w.item.field_key, w.item.row_index)
        seen.add(ident)
        expected = truth.get(ident)
        correct = expected is not None and _norm(ident[0], expected) == _norm(
            ident[0], w.item.value
        )
        out.append(
            FieldOutcome(
                doc_type=doc.kind,
                key=ident[0],
                row=ident[1],
                truth=expected,
                predicted=w.item.value,
                correct=correct,
                score=float(w.item.confidence),
                auto_accepted=w.status is FieldStatus.AUTO_ACCEPTED,
                boxed=w.boxed,
                degraded=doc.file.degraded,
            )
        )
    registry_keys = {s.key for s in registry().fields_for(doc.kind)}
    for ident, value in truth.items():
        if ident not in seen and ident[0] in registry_keys:
            out.append(
                FieldOutcome(
                    doc.kind, ident[0], ident[1], value, None, False, degraded=doc.file.degraded
                )
            )
    return out


@dataclass
class EvalResult:
    report: ExtractionReport
    outcomes: list[FieldOutcome]
    states: list[ExtractionState]


async def run_extraction_eval(
    shipments: Sequence[SynthShipment],
    *,
    providers: Mapping[str, LLMProvider] | None = None,
    thresholds: Mapping[str, Decimal] | None = None,
    seed: int = 0,
    misread_rate: float = 0.2,
    kinds: set[str] | None = None,
) -> EvalResult:
    """Every document of every shipment through the ExtractionGraph; scored against truth."""
    scripted: ScriptedProviders | None = None
    if providers is None:
        scripted = ScriptedProviders(seed=seed, misread_rate=misread_rate)
        providers = scripted.providers
    router, _ = build_router(providers)
    readers = readers_for(router)
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.AI)
    rng = random.Random(seed)
    outcomes: list[FieldOutcome] = []
    states: list[ExtractionState] = []
    cost = Decimal(0)
    documents = 0
    for shipment in shipments:
        for kind, f in shipment.files.items():
            if kinds is not None and kind not in kinds:
                continue
            doc = await prepare(kind, f, rng=rng)
            ocr = FakeOcr()
            for page in doc.pages:
                if page.number in doc.ocr_pages:
                    ocr.script(page.png, doc.ocr_pages[page.number])
            ports = InMemoryPorts({doc.document_id: doc}, thresholds or {})
            if scripted is not None:
                scripted.current = f
            graph = ExtractionGraph(
                ctx, ports, readers, registry(), ocr=ocr, settings=ExtractionSettings()
            )
            state = await graph.run(
                ExtractionState(run_id=uuid.uuid4(), document_id=doc.document_id)
            )
            states.append(state)
            cost += state.cost_usd
            documents += 1
            outcomes += outcomes_for(doc, ports.written.get(doc.document_id, []))
    return EvalResult(report(outcomes, documents=documents, cost_usd=cost), outcomes, states)


def run_sync(*args: Any, **kwargs: Any) -> EvalResult:  # pragma: no cover - CLI helper
    return asyncio.run(run_extraction_eval(*args, **kwargs))
