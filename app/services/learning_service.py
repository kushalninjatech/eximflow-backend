"""Learning from feedback (BUILD_PROMPT §11.3, ADR 0061).

Deterministic, no model: the learning signal is what people changed.

- Approval edits (`feedback` rows of kind `edit`, with the structured word-level diff) and document
  field corrections become `Correction`s keyed by party, action type and field.
- Corrections cluster on what was changed into what; a cluster seen in at least
  `LEARNING_THRESHOLD` (3) distinct corrections proposes ONE memory item, with the corrections as
  evidence ("Busan Textile wants Shah & Co. CHA as notify party — from 3 of your corrections").
  The proposal carries a dedupe key, so re-running never proposes the same pattern twice, and it
  is never used until a person confirms it.
- Discrepancies that kept being fixed for the same destination, rule and document propose a rule
  suggestion (rules module) with the discrepancies as evidence.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from pydantic import BaseModel

from app.core import clock, copy
from app.core.purser_constants import LEARNING_THRESHOLD, MemoryKind, MemoryScope, MemorySource
from app.core.rules_constants import (
    RequirementLevel,
    RequirementStage,
    RuleProvider,
    RuleSuggestionSource,
)
from app.core.tenancy import TenantContext
from app.repositories.learning import ApprovalEdit, DiscrepancyFix, FieldFix, LearningRepository
from app.repositories.purser import PurserLookupRepository
from app.rules.requirements import RuleConditions, RuleSpec
from app.schemas.memory import MemoryProposal, ProvenanceEntry
from app.schemas.rule_pack import RuleSuggestionCreate, SuggestionEvidence
from app.services.memory_service import MemoryService, decimal_confidence
from app.services.rule_pack_service import RulePackService

LOOKBACK = timedelta(days=180)
_DOC_CODE = re.compile(r"^[A-Z][A-Z0-9_]{1,31}$")
_SLUG = re.compile(r"[^a-z0-9_.-]+")


@dataclass(frozen=True)
class Correction:
    """One thing a person changed in something the AI drafted or read."""

    source: str  # "approval_edit" | "field_correction"
    ref: uuid.UUID
    party_id: uuid.UUID | None
    action: str
    field_key: str
    before: str | None
    after: str
    at: datetime
    # Field corrections key on the value people want; text edits on the change itself.
    keyed_on_after_only: bool = False


@dataclass
class Pattern:
    party_id: uuid.UUID | None
    action: str
    field_key: str
    before: str | None
    after: str
    corrections: list[Correction] = field(default_factory=list)
    keyed_on_after_only: bool = False

    @property
    def count(self) -> int:
        return len({c.ref for c in self.corrections})

    @property
    def dedupe_key(self) -> str:
        material = "|".join(
            [
                str(self.party_id),
                self.action,
                self.field_key,
                "" if self.keyed_on_after_only else _norm(self.before or ""),
                _norm(self.after),
            ]
        )
        return "learn:" + hashlib.sha256(material.encode()).hexdigest()[:40]


class LearningReport(BaseModel):
    corrections: int = 0
    memories_proposed: int = 0
    rule_suggestions_proposed: int = 0


def _norm(text: str) -> str:
    return " ".join(text.split()).casefold()


def corrections_from_edits(edits: Iterable[ApprovalEdit]) -> list[Correction]:
    out: list[Correction] = []
    for e in edits:
        for fld, change in sorted(e.diff.items()):
            if not isinstance(change, dict):
                continue
            ops = change.get("ops")
            if isinstance(ops, list):
                for op in ops:
                    if not isinstance(op, dict):
                        continue
                    before = str(op.get("from") or "").strip()
                    after = str(op.get("to") or "").strip()
                    if not before and not after:
                        continue  # whitespace-only change
                    out.append(
                        Correction(
                            "approval_edit",
                            e.approval_id,
                            e.party_id,
                            e.action_type,
                            fld,
                            before or None,
                            after,
                            e.at,
                        )
                    )
            else:
                after_value = change.get("to")
                if after_value is None:
                    continue
                before_value = change.get("from")
                out.append(
                    Correction(
                        "approval_edit",
                        e.approval_id,
                        e.party_id,
                        e.action_type,
                        fld,
                        _text(before_value),
                        _text(after_value) or "",
                        e.at,
                        keyed_on_after_only=True,
                    )
                )
    return out


def corrections_from_fields(fixes: Iterable[FieldFix]) -> list[Correction]:
    return [
        Correction(
            "field_correction",
            f.correction_id,
            f.party_id,
            f"document:{f.document_type}",
            f.field_key,
            f.before,
            f.after.strip(),
            f.at,
            keyed_on_after_only=True,
        )
        for f in fixes
        if f.after and f.after.strip()
    ]


def cluster(
    corrections: Iterable[Correction], *, threshold: int = LEARNING_THRESHOLD
) -> list[Pattern]:
    """Group corrections that changed the same thing the same way; keep repeated ones."""
    groups: dict[tuple[Any, ...], Pattern] = {}
    for c in corrections:
        key = (
            c.party_id,
            c.action,
            c.field_key,
            None if c.keyed_on_after_only else _norm(c.before or ""),
            _norm(c.after),
        )
        pattern = groups.get(key)
        if pattern is None:
            pattern = groups[key] = Pattern(
                c.party_id,
                c.action,
                c.field_key,
                c.before,
                c.after,
                keyed_on_after_only=c.keyed_on_after_only,
            )
        pattern.corrections.append(c)
    found = [p for p in groups.values() if p.count >= threshold]
    return sorted(found, key=lambda p: (-p.count, p.dedupe_key))


@dataclass
class DiscrepancyPattern:
    country: str
    rule_key: str
    rule_name: str
    field_key: str
    document_type: str
    fixes: list[DiscrepancyFix] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len({f.shipment_id for f in self.fixes})

    @property
    def suggested_rule_key(self) -> str:
        slug = _SLUG.sub("_", self.rule_key.lower()).strip("_.-") or "check"
        return f"learned.{slug[:60]}.{self.country.lower()}"


def cluster_discrepancies(
    fixes: Iterable[DiscrepancyFix], *, threshold: int = LEARNING_THRESHOLD
) -> list[DiscrepancyPattern]:
    groups: dict[tuple[str, str, str, str], DiscrepancyPattern] = {}
    for f in fixes:
        doc = (f.subject_source or "").upper()
        if not _DOC_CODE.fullmatch(doc):
            continue
        key = (f.destination_country, f.rule_key, f.field_key, doc)
        pattern = groups.get(key)
        if pattern is None:
            pattern = groups[key] = DiscrepancyPattern(
                f.destination_country, f.rule_key, f.rule_name, f.field_key, doc
            )
        pattern.fixes.append(f)
    return [p for p in groups.values() if p.count >= threshold]


def _text(value: object) -> str | None:
    if value is None:
        return None
    return value if isinstance(value, str) else str(value)


def _field_label(key: str) -> str:
    return copy.FIELD_LABELS.get(key, key.replace("_", " ")).lower()


def _clip(text: str, limit: int = 80) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


class LearningService:
    def __init__(
        self,
        ctx: TenantContext,
        learning: LearningRepository,
        lookups: PurserLookupRepository,
        memory: MemoryService,
        rules: RulePackService,
    ) -> None:
        self._ctx = ctx
        self._learning = learning
        self._lookups = lookups
        self._memory = memory
        self._rules = rules

    async def run(self, *, threshold: int = LEARNING_THRESHOLD) -> LearningReport:
        since = clock.now() - LOOKBACK
        corrections = corrections_from_edits(await self._learning.approval_edits(since=since))
        corrections += corrections_from_fields(await self._learning.field_fixes(since=since))
        report = LearningReport(corrections=len(corrections))
        patterns = cluster(corrections, threshold=threshold)
        names = await self._lookups.party_names(
            sorted({p.party_id for p in patterns if p.party_id is not None})
        )
        for pattern in patterns:
            if await self._propose_memory(pattern, names):
                report.memories_proposed += 1
        fixes = await self._learning.discrepancy_fixes(since=since)
        for dp in cluster_discrepancies(fixes, threshold=threshold):
            if await self._propose_rule(dp):
                report.rule_suggestions_proposed += 1
        return report

    async def _propose_memory(self, p: Pattern, names: dict[uuid.UUID, str]) -> bool:
        party = names.get(p.party_id, "") if p.party_id else copy.MEMORY["all_parties"]
        if p.keyed_on_after_only:
            text = copy.MEMORY["learned_notify"].format(
                party=party, value=_clip(p.after), field=_field_label(p.field_key), count=p.count
            )
        else:
            text = copy.MEMORY["learned_edit"].format(
                party=party, before=_clip(p.before or ""), after=_clip(p.after), count=p.count
            )
        if await self._memory.exists(p.dedupe_key):
            return False
        evidence = sorted(p.corrections, key=lambda c: (c.at, c.ref))
        await self._memory.propose(
            MemoryProposal(
                scope=MemoryScope.PARTY if p.party_id else MemoryScope.TENANT,
                scope_id=p.party_id,
                kind=MemoryKind.PREFERENCE,
                text=text[:1000],
                structured={
                    "pattern": "field_value" if p.keyed_on_after_only else "text_edit",
                    "action": p.action,
                    "field": p.field_key,
                    "value": p.after,
                    "before": p.before,
                    "count": p.count,
                },
                source=MemorySource.LEARNING,
                provenance=[
                    ProvenanceEntry(
                        kind=c.source,
                        ref=str(c.ref),
                        summary=_clip(
                            f"{_field_label(c.field_key)}: “{c.before or ''}” → “{c.after}”", 480
                        ),
                        at=c.at,
                    )
                    for c in evidence[:50]
                ],
                confidence=decimal_confidence(p.count),
                dedupe_key=p.dedupe_key,
            )
        )
        return True

    async def _propose_rule(self, p: DiscrepancyPattern) -> bool:
        if await self._learning.rule_suggestion_exists(p.suggested_rule_key):
            return False
        note = copy.MEMORY["learned_discrepancy"].format(
            rule=p.rule_name, country=p.country, count=p.count
        )
        await self._rules.create_suggestion(
            RuleSuggestionCreate(
                title=_clip(note, 300),
                proposed_rule=RuleSpec(
                    rule_key=p.suggested_rule_key,
                    name=_clip(note, 200),
                    document_type_code=p.document_type,
                    conditions=RuleConditions(destination_countries=[p.country]),
                    provider=RuleProvider.SELLER,
                    needed_by_stage=RequirementStage.DOCS,
                    level=RequirementLevel.CONDITIONAL,
                    note=f"{note}. Check {_field_label(p.field_key)} before sending.",
                ),
                evidence=[
                    SuggestionEvidence(
                        kind="discrepancy_fix",
                        ref=str(f.discrepancy_id),
                        summary=_clip(f"{f.rule_name} ({f.field_key}) fixed", 1000),
                    )
                    for f in sorted(p.fixes, key=lambda f: (f.at, f.discrepancy_id))[:50]
                ],
                source=RuleSuggestionSource.FEEDBACK,
            )
        )
        return True
