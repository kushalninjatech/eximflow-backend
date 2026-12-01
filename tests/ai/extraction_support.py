"""In-memory harness for the ExtractionGraph: pages as word boxes, the real task config and
prompts, scripted fake providers per family, and ports that record what the graph wrote."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from app.ai.graphs.extraction import (
    DocumentSnapshot,
    ExtractionGraph,
    ExtractionSettings,
    ExtractionState,
    PageInput,
    PageWords,
)
from app.ai.router.recording import InMemoryRecorder
from app.clients.llm.fake import FakeLLMProvider
from app.clients.ocr.base import OcrEngine, OcrPage, OcrWord
from app.core.constants import ActorType
from app.core.document_constants import DocumentSource, EvidenceSource
from app.core.evidence import WordBox
from app.core.tenancy import TenantContext
from app.schemas.document import ExtractedFieldIn, ExtractionWriteResult
from app.services.extraction_service import readers_for
from evals.suites.extraction.runner import build_router, registry

FAMILIES = ("anthropic", "openai", "google")
PRIMARY = "claude-haiku-5-5"  # fast tier primary (tasks.yaml)
SECOND = "gpt-6.2-astra"  # second-opinion task primary


def words_for(lines: Sequence[str], *, top: float = 0.05) -> list[WordBox]:
    words = []
    for n, line in enumerate(lines):
        x = 0.05
        y0 = top + n * 0.03
        for token in line.split():
            width = 0.012 * len(token)
            words.append(WordBox(token, x, y0, min(x + width, 1.0), y0 + 0.02, n))
            x = min(x + width + 0.01, 0.98)
    return words


def ocr_words(lines: Sequence[str], confidence: float = 0.9) -> list[OcrWord]:
    return [OcrWord(w.text, w.x0, w.y0, w.x1, w.y1, w.line, confidence) for w in words_for(lines)]


def reading(
    fields: Sequence[tuple[str, str, str]] = (),
    rows: Sequence[tuple[str, int, Sequence[tuple[str, str, str]]]] = (),
    *,
    confidence: float = 0.95,
    page: int = 1,
    instructions: bool = False,
) -> dict[str, Any]:
    """(key, value, quote) triples -> a DocumentReading JSON object."""

    def cell(k: str, v: str, q: str) -> dict[str, Any]:
        return {"key": k, "value": v, "quote": q, "page": page, "confidence": confidence}

    return {
        "fields": [cell(*f) for f in fields],
        "rows": [
            {"table": table, "row": row, "cells": [cell(*c) for c in cells]}
            for table, row, cells in rows
        ],
        "contains_instructions_to_ai": instructions,
    }


@dataclass
class Page:
    lines: list[str]
    text_layer: bool = True
    png: bytes = b""


@dataclass
class Ports:
    pages: list[Page]
    declared: str = "BL_DRAFT"
    source: DocumentSource = DocumentSource.RECEIVED
    shipment_id: uuid.UUID | None = field(default_factory=uuid.uuid4)
    render_ready: bool = True
    threshold_map: dict[str, Decimal] = field(default_factory=dict)
    written: list[ExtractedFieldIn] = field(default_factory=list)
    checks: list[tuple[uuid.UUID, uuid.UUID]] = field(default_factory=list)
    saved_ocr: dict[int, OcrPage] = field(default_factory=dict)
    exists: bool = True

    async def load_document(self, document_id: uuid.UUID) -> DocumentSnapshot | None:
        if not self.exists:
            return None
        return DocumentSnapshot(
            document_id=document_id,
            document_type_code=self.declared,
            source=self.source,
            shipment_id=self.shipment_id,
            render_ready=self.render_ready,
            pages=[
                PageInput(
                    page_number=n,
                    image_key=f"p/{n}",
                    has_text_layer=p.text_layer,
                    has_words=p.text_layer,
                )
                for n, p in enumerate(self.pages, start=1)
            ],
        )

    async def page_words(self, document_id: uuid.UUID, page_number: int) -> PageWords:
        page = self.pages[page_number - 1]
        if page.text_layer:
            return PageWords(words_for(page.lines), EvidenceSource.TEXT)
        saved = self.saved_ocr.get(page_number)
        if saved is None:
            return PageWords([], EvidenceSource.TEXT)
        return PageWords(saved.word_boxes, EvidenceSource.OCR, [w.confidence for w in saved.words])

    async def page_image(self, image_key: str) -> bytes:
        n = int(image_key.split("/")[1])
        return self.pages[n - 1].png or f"png-{n}".encode()

    async def save_ocr_words(self, document_id: uuid.UUID, page_number: int, page: OcrPage) -> None:
        self.saved_ocr[page_number] = page

    async def thresholds(self, field_keys: Sequence[str]) -> dict[str, Decimal]:
        return {k: v for k, v in self.threshold_map.items() if k in field_keys}

    async def write_fields(
        self, document_id: uuid.UUID, items: list[ExtractedFieldIn]
    ) -> ExtractionWriteResult:
        self.written = list(items)
        auto = sum(1 for i in items if i.auto_accept_threshold is not None)
        return ExtractionWriteResult(
            written=len(items),
            auto_accepted=auto,
            needs_review=len(items) - auto,
            skipped=[],
            unboxed_evidence=0,
        )

    async def trigger_check(self, shipment_id: uuid.UUID, document_id: uuid.UUID) -> None:
        self.checks.append((shipment_id, document_id))


@dataclass
class Harness:
    ports: Ports
    providers: dict[str, FakeLLMProvider]
    recorder: InMemoryRecorder
    graph: ExtractionGraph
    ctx: TenantContext

    @property
    def a(self) -> FakeLLMProvider:
        return self.providers["anthropic"]

    @property
    def o(self) -> FakeLLMProvider:
        return self.providers["openai"]

    @property
    def g(self) -> FakeLLMProvider:
        return self.providers["google"]

    async def run(self) -> ExtractionState:
        return await self.graph.run(ExtractionState(run_id=uuid.uuid4(), document_id=uuid.uuid4()))

    def tasks_called(self) -> list[str]:
        return [c.request.task for p in self.providers.values() for c in p.calls]


def make_harness(
    ports: Ports,
    *,
    families: Sequence[str] = FAMILIES,
    ocr: OcrEngine | None = None,
    settings: ExtractionSettings | None = None,
) -> Harness:
    providers = {f: FakeLLMProvider(provider_name=f) for f in families}
    router, recorder = build_router(providers)
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.AI)
    graph = ExtractionGraph(ctx, ports, readers_for(router), registry(), ocr=ocr, settings=settings)
    return Harness(ports, providers, recorder, graph, ctx)


BL_LINES = [
    "DRAFT BILL OF LADING",
    "B/L No: SYNL123456789",
    "Consignee: Rhein Chemie Synthetic GmbH",
    "Notify party: Rhein Chemie Synthetic GmbH",
    "Gross weight: 12,450.00 KGS",
    "HS code: 2914.11",
    "Port of discharge: Hamburg (DEHAM)",
    "Container Seal Type",
    "MSCU1234566 ML-998877 22G1",
]
BL_FIELDS = (
    ("transport.bl_number", "SYNL123456789", "B/L No: SYNL123456789"),
    ("consignee.text", "Rhein Chemie Synthetic GmbH", "Consignee: Rhein Chemie Synthetic GmbH"),
    ("goods.gross_weight_kg", "12,450.00 KGS", "Gross weight: 12,450.00 KGS"),
    ("goods.hs_code", "2914.11", "HS code: 2914.11"),
    ("transport.pod", "Hamburg (DEHAM)", "Port of discharge: Hamburg (DEHAM)"),
)
BL_ROWS = (
    (
        "equipment",
        0,
        (
            ("equipment.container_number", "MSCU1234566", "MSCU1234566 ML-998877 22G1"),
            ("equipment.seal_number", "ML-998877", "MSCU1234566 ML-998877 22G1"),
            ("equipment.type", "22G1", "MSCU1234566 ML-998877 22G1"),
        ),
    ),
)
