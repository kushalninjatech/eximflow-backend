"""Template candidates of an onboarding import (IMX-05, ADR 0724, #692).

For each kind of document a customer issues (invoice, packing list, ...) that appears at least
twice among the read files, one representative file is offered for template from a sample. Rules
only, over the metadata the reading stored; no file content is read (uploaded files are data,
never instructions) and no model is called.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from app.core import copy
from app.core.exceptions import NotFoundError
from app.core.onboarding_constants import FileStatus, SourceKind
from app.repositories.onboarding_import import OnboardingRepositories
from app.schemas.onboarding_templates import TemplateCandidateRead

CANDIDATE_TYPES: Final = (
    "commercial_invoice",
    "proforma_invoice",
    "packing_list",
    "quotation",
    "certificate_of_origin",
)
MIN_FILES: Final = 2
MIN_PAGES: Final = 1
MAX_PAGES: Final = 5

_SPACE = re.compile(r"[\s_]+")
# Invoices someone else issued to the customer are not layouts the customer would reuse.
_THIRD_PARTY = ("freight", "supplier", "vendor", "purchase")


@dataclass(frozen=True, slots=True)
class CandidateFile:
    """What the reading stored about one file."""

    id: uuid.UUID
    filename: str
    doc_type: str | None
    status: str
    source_kind: str
    page_count: int | None
    proposals_count: int
    read_at: datetime | None


@dataclass(frozen=True, slots=True)
class TemplateCandidate:
    doc_type: str
    files: int
    sample: CandidateFile


def canonical_doc_type(raw: str | None) -> str | None:
    """A stored document type (a type code or a title) as one of `CANDIDATE_TYPES`; None for
    anything the customer does not issue (shipping bills, bills of lading, unknown types)."""
    if not raw:
        return None
    text = _SPACE.sub(" ", raw.casefold().replace("-", " ").strip())
    if not text:
        return None
    if text == "pi" or "proforma" in text or "pro forma" in text:
        return "proforma_invoice"
    if any(word in text for word in _THIRD_PARTY):
        return None
    if "invoice" in text or text == "ci":
        return "commercial_invoice"
    if "packing" in text or text == "pl":
        return "packing_list"
    if "quotation" in text or "quote" in text or "offer" in text:
        return "quotation"
    if "certificate of origin" in text or "eur.1" in text or text in {"coo", "coo pref", "co"}:
        return "certificate_of_origin"
    return None


def _qualifies(f: CandidateFile) -> bool:
    return (
        f.status == FileStatus.READ.value
        and f.source_kind == SourceKind.PDF.value
        and f.page_count is not None
        and MIN_PAGES <= f.page_count <= MAX_PAGES
    )


def _sample_order(f: CandidateFile) -> tuple[int, float, str]:
    # Most proposals, then the latest read, then the smallest id.
    read = f.read_at.timestamp() if f.read_at is not None else float("-inf")
    return (-f.proposals_count, -read, str(f.id))


def pick_candidates(files: Sequence[CandidateFile]) -> list[TemplateCandidate]:
    """One candidate per type with at least `MIN_FILES` qualifying files, in `CANDIDATE_TYPES`
    order: read single-or-few-page PDFs (no scans), the sample being the one with the most
    proposals (tie: latest `read_at`, then smallest id)."""
    by_type: dict[str, list[CandidateFile]] = {}
    for f in files:
        kind = canonical_doc_type(f.doc_type)
        if kind is not None and _qualifies(f):
            by_type.setdefault(kind, []).append(f)
    return [
        TemplateCandidate(kind, len(group), min(group, key=_sample_order))
        for kind in CANDIDATE_TYPES
        if len(group := by_type.get(kind, [])) >= MIN_FILES
    ]


class TemplateCandidateService:
    """Reads a batch's read files and picks the candidates (404 for another tenant's batch: the
    session is tenant-scoped)."""

    def __init__(self, repos: OnboardingRepositories) -> None:
        self._r = repos

    async def candidates(self, onboarding_import_id: uuid.UUID) -> list[TemplateCandidateRead]:
        if await self._r.imports.get(onboarding_import_id) is None:
            raise NotFoundError(
                copy.ONBOARDING_IMPORT["not_found"],
                details={"code": "onboarding_import_not_found"},
            )
        files: list[CandidateFile] = []
        cursor: str | None = None
        while True:
            rows, cursor = await self._r.files.for_batch(
                onboarding_import_id, statuses=[FileStatus.READ], cursor=cursor, limit=200
            )
            files.extend(
                CandidateFile(
                    r.id,
                    r.filename,
                    r.doc_type,
                    r.status,
                    r.source_kind,
                    r.page_count,
                    r.proposals_count,
                    r.read_at,
                )
                for r in rows
            )
            if cursor is None:
                return [
                    TemplateCandidateRead(
                        doc_type=c.doc_type,
                        files=c.files,
                        sample_file_id=c.sample.id,
                        filename=c.sample.filename,
                        page_count=c.sample.page_count or 0,
                    )
                    for c in pick_candidates(files)
                ]
