"""LC clause review (#200, BM-122/127): the 46A/47A clauses read against the order and shipment.

Pure: no database, no router call of its own (the reader does that).

- `clauses_of` numbers the clauses as the LC stores them: one per 46A required-document row and
  one per 47A condition row (`46A.<position>`, `47A.<position>`), else the stored 46A/47A text
  split the way the MT700 parser splits it. Each clause keeps its verbatim text.
- `review_input` builds the reader's two untrusted blocks: the clauses (from a bank's message)
  and the facts from our records (`key: value` lines; names in them are data too).
- `verify` keeps a finding only when its clause was offered and its quote is verbatim (whitespace
  collapsed) in that clause *and* in the stored 46A/47A text of its tag, at least
  `MIN_QUOTE_CHARS` long. One finding per clause, the first kept. Related fields are limited to
  the fact keys offered. Nothing here decides anything about the LC: findings become open AI
  suggestions for a person, and the deterministic scrutiny checklist is not touched.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import ClassVar

from app.ai.readers.base import Reader, ReaderInput, UntrustedText, content_ref
from app.ai.router.router import RouterResult, RunContext
from app.ai.router.selector import narrow_choices
from app.ai.schemas.lc_clause_review import ClauseFinding, ClauseSeverity, LcClauseReview
from app.core.tenancy import TenantContext
from app.rules.lc.mt700 import split_clauses

TASK = "lc_clause_review"
CLAUSES_SOURCE = "lc_clauses"
RECORDS_SOURCE = "records"
TAGS = ("46A", "47A")
MAX_CLAUSES = 60
# A quote shorter than this ("ORIGINAL") is in almost any clause and proves nothing.
MIN_QUOTE_CHARS = 8
_SPACE = re.compile(r"\s+")


def norm(text: str) -> str:
    return _SPACE.sub(" ", text).strip()


@dataclass(frozen=True, slots=True)
class Clause:
    clause_id: str  # "46A.1"
    tag: str  # "46A" | "47A"
    text: str  # verbatim


@dataclass(frozen=True, slots=True)
class KeptFinding:
    clause_id: str
    tag: str
    quote: str
    finding: str
    severity: ClauseSeverity
    related_fields: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Verified:
    kept: list[KeptFinding]
    dropped: list[str]  # clause ids (or "?") of findings thrown away


def clauses_of(
    documents: Sequence[tuple[int, str]],
    conditions: Sequence[tuple[int, str]],
    documents_text: str | None,
    conditions_text: str | None,
) -> list[Clause]:
    """`documents` / `conditions` are the stored rows as (position, raw clause)."""
    out: list[Clause] = []
    for tag, rows, text in (
        ("46A", documents, documents_text),
        ("47A", conditions, conditions_text),
    ):
        if rows:
            out += [Clause(f"{tag}.{p}", tag, raw) for p, raw in sorted(rows) if raw.strip()]
        else:
            out += [Clause(f"{tag}.{n}", tag, raw) for n, raw in enumerate(split_clauses(text), 1)]
    return out[:MAX_CLAUSES]


def clauses_block(clauses: Sequence[Clause]) -> str:
    return "\n".join(f"[{c.clause_id}] {norm(c.text)}" for c in clauses)


def facts_block(facts: Mapping[str, str]) -> str:
    return "\n".join(f"{k}: {norm(v)}" for k, v in facts.items() if v.strip())


def review_input(clauses: Sequence[Clause], facts: Mapping[str, str], ref: str) -> ReaderInput:
    items = [UntrustedText(clauses_block(clauses), CLAUSES_SOURCE, f"{ref}#clauses")]
    if any(v.strip() for v in facts.values()):
        items.append(UntrustedText(facts_block(facts), RECORDS_SOURCE, f"{ref}#records"))
    return ReaderInput(items=items)


def output_type_for(clauses: Sequence[Clause], fact_keys: Sequence[str]) -> type[LcClauseReview]:
    choices: dict[str, list[str]] = {"findings.clause_id": [c.clause_id for c in clauses]}
    if fact_keys:
        choices["findings.related_fields"] = list(dict.fromkeys(fact_keys))
    return narrow_choices(LcClauseReview, choices)


def verify(
    findings: Sequence[ClauseFinding],
    clauses: Sequence[Clause],
    stored: Mapping[str, str | None],
    fact_keys: Sequence[str] = (),
) -> Verified:
    """`stored`: the LC's stored text per tag (`46A`, `47A`); None when the LC has none (an LC
    entered by hand keeps only its clause rows), then the clause text alone is the reference."""
    by_id = {c.clause_id: c for c in clauses}
    allowed_facts = set(fact_keys)
    kept: list[KeptFinding] = []
    dropped: list[str] = []
    seen: set[str] = set()
    for f in findings:
        clause = by_id.get(f.clause_id)
        quote = norm(f.quote)
        if clause is None or f.clause_id in seen or len(quote) < MIN_QUOTE_CHARS:
            dropped.append(f.clause_id if clause is not None else "?")
            continue
        whole = stored.get(clause.tag)
        if quote not in norm(clause.text) or (whole is not None and quote not in norm(whole)):
            dropped.append(f.clause_id)
            continue
        seen.add(f.clause_id)
        kept.append(
            KeptFinding(
                clause_id=f.clause_id,
                tag=clause.tag,
                quote=quote,
                finding=f.finding.strip(),
                severity=f.severity,
                related_fields=tuple(k for k in f.related_fields if k in allowed_facts),
            )
        )
    return Verified(kept, dropped)


class LcClauseReviewReader(Reader[LcClauseReview]):
    """Quarantined reader (ADR 0016): the clauses and facts in, typed findings out, no tools."""

    task: ClassVar[str] = TASK
    output_type = LcClauseReview

    async def review(
        self,
        ctx: TenantContext,
        data: ReaderInput,
        *,
        output_type: type[LcClauseReview],
        workflow: str,
        node: str,
        shipment_id: uuid.UUID | None = None,
    ) -> RouterResult[LcClauseReview]:
        return await self._router.run(
            ctx,
            self.task,
            messages=self.build_messages(data),
            output_type=output_type,
            meta=RunContext(
                workflow=workflow,
                node=node,
                input_refs={f"item_{i}": content_ref(item) for i, item in enumerate(data.items)},
                shipment_id=shipment_id,
            ),
        )
