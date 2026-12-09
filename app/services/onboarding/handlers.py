"""The contract between the onboarding dispatcher (#682) and the file handlers (ADR 0724).

A handler reads one file of a batch and returns what it found as raw proposals; it never writes
records. File content is untrusted: only quarantined readers see it, every value quotes the file
verbatim, and nothing is created without a person (CLAUDE.md hard rule 3).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from decimal import Decimal
from typing import NamedTuple, Protocol

from app.ai.router.router import ModelRouter
from app.clients.ocr.base import OcrEngine
from app.clients.rendering.base import DocumentRenderer
from app.clients.storage.base import ObjectStorage
from app.core.config import Settings
from app.core.onboarding_constants import (
    FileReason,
    FileStatus,
    ProposalKind,
    ProposalSource,
    SourceKind,
)
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker
from app.services.ai_feature_service import AIFeatureGate


@dataclass(frozen=True, slots=True)
class PageText:
    number: int  # 1-based
    text: str  # reading order, one line per text line
    has_text_layer: bool


@dataclass(frozen=True, slots=True)
class EvidenceItem:
    field: str
    quote: str
    page: int | None = None


@dataclass(frozen=True, slots=True)
class RawProposal:
    kind: ProposalKind
    source: ProposalSource
    values: Mapping[str, str]  # keys from PROPOSAL_FIELDS[kind]
    evidence: tuple[EvidenceItem, ...] = ()
    field_confidence: Mapping[str, float] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class FileFacts:
    """What a document says about itself (all optional, strings as printed)."""

    doc_type: str | None = None
    number: str | None = None
    date: str | None = None
    currency: str | None = None
    incoterm: str | None = None
    incoterm_place: str | None = None
    port_of_loading: str | None = None
    port_of_discharge: str | None = None
    payment_terms: str | None = None

    def as_json(self) -> dict[str, str]:
        """The fields that are set (the `facts` column)."""
        out: dict[str, str] = {}
        for f in fields(self):
            value = getattr(self, f.name)
            if value is not None:
                out[f.name] = value
        return out


@dataclass(frozen=True, slots=True)
class FileJob:
    ctx: TenantContext  # SYSTEM actor of the tenant
    onboarding_import_id: uuid.UUID
    file_id: uuid.UUID
    filename: str
    mime_type: str
    source_kind: SourceKind
    data: bytes
    home_country: str
    company_names: tuple[str, ...]  # tenant name, legal name, trade name (non-empty ones)
    budget_left_usd: Decimal
    uploaded_by: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class HandlerResult:
    status: FileStatus  # read | needs_manual | failed
    reason: FileReason | None = None
    proposals: tuple[RawProposal, ...] = ()
    facts: FileFacts | None = None
    pages: tuple[PageText, ...] = ()  # text-layer/OCR pages, for company facts (#688)
    page_count: int | None = None
    ai_run_ids: tuple[uuid.UUID, ...] = ()
    cost_usd: Decimal = Decimal(0)
    import_id: uuid.UUID | None = None  # spreadsheets: the linked import


@dataclass(frozen=True)
class HandlerDeps:
    """What the dispatcher (#682) builds once per task."""

    sessions: SessionMaker
    storage: ObjectStorage
    router: ModelRouter
    renderer: DocumentRenderer
    ocr: OcrEngine | None
    features: AIFeatureGate
    settings: Settings


class FileHandler(Protocol):
    async def __call__(self, job: FileJob) -> HandlerResult: ...


class ConsolidationSummary(NamedTuple):
    """What `consolidate()` did."""

    proposed: int
    merged: int
    duplicates: int
    invalid: int


def not_supported_yet() -> HandlerResult:
    """The stub result: a person handles the file until its handler ships."""
    return HandlerResult(status=FileStatus.NEEDS_MANUAL, reason=FileReason.NOT_SUPPORTED_YET)
