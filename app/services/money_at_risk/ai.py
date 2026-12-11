"""Money at risk, AI layer (#671, ADR 0701 "AI layer"): rank the open items and explain each in one
sentence (at snapshot time, never on a read), and draft the next step of one item for Approvals.

The model sees only structured facts from our records (kind, amounts, dates, days left, the
record's reference; for a draft the recipient's and the company's names and the person's note),
never message bodies or document text (ADR 0059). It may only reorder and word:

- a ranking is refused as a whole, and the deterministic order kept, when a key is unknown or
  repeated, the ranks are not 1..n, or a sentence carries a number that is not one of the input's
  amounts, dates, days or references (no invented numbers); every refusal is logged with its run;
- a draft is replaced by the copy template when it carries a number that is not in its facts,
  looks like bank details, or does not name the record's reference and amount.

With the `collections` AI feature off the router refuses before any call
(`AIFeatureDisabledError`): no rank, and the draft is the template (the manual twin).
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import ClassVar, Final, Literal

import structlog

from app.ai.readers.base import Reader, ReaderInput, UntrustedText
from app.ai.router.router import ModelRouter
from app.ai.schemas.money_at_risk import MoneyAtRiskDraft, MoneyAtRiskRanking
from app.core.copy.money_at_risk_ai import MONEY_AT_RISK_DRAFTS
from app.core.exceptions import AIFeatureDisabledError
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.repositories.money_at_risk_ai import RankedRow

# The open items ranked per snapshot (the first ones in the deterministic order).
AI_RANK_MAX: Final = 30
RANK_TASK: Final = "money_at_risk_rank"
DRAFT_TASK: Final = "money_at_risk_draft"
WORKFLOW: Final = "money_at_risk"
MONEY_AT_RISK_RANKED: Final = "money_at_risk.ranked"
MONEY_AT_RISK_DRAFT_PROPOSED: Final = "money_at_risk.draft_proposed"

# A number as people write it: 50000, 50,000.00, 3,36,400.00 (Indian grouping), 0377.
_NUMBER = re.compile(r"\d+(?:,\d{2,3})*(?:\.\d+)?")
# C0 and C1 control characters (a model sometimes returns "\x83" for a "·" it could not encode).
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_CONTROL_BUT_LINES = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_SPACES = re.compile(r"[ \t]{2,}")


def one_line(text: str) -> str:
    """A sentence to store: control characters (line breaks included) dropped, spaces collapsed."""
    return _SPACES.sub(" ", _CONTROL.sub(" ", text)).strip()


def without_controls(text: str) -> str:
    """A message to send: control characters dropped except line breaks and tabs."""
    return _CONTROL_BUT_LINES.sub("", text).strip()


# Bank details a draft must never carry: an IBAN, or a run of 9+ digits (an account number).
BANK_DETAILS = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b|\d{9,}")


def numbers_in(text: str) -> list[Decimal]:
    out: list[Decimal] = []
    for token in _NUMBER.findall(text):
        try:
            out.append(Decimal(token.replace(",", "")))
        except InvalidOperation:  # pragma: no cover - the pattern only matches digits
            continue
    return out


def allowed_numbers(*sources: str | Decimal | date | int | None) -> frozenset[Decimal]:
    """Every number a text may carry: the numbers in these facts (dates by their parts, references
    by their digit groups, days as given, without sign)."""
    out: set[Decimal] = set()
    for value in sources:
        if value is None:
            continue
        if isinstance(value, Decimal):
            out.add(abs(value))
            continue
        if isinstance(value, int):
            out.add(Decimal(abs(value)))
            continue
        if isinstance(value, date):
            out |= {Decimal(value.year), Decimal(value.month), Decimal(value.day)}
            continue
        out |= set(numbers_in(value))
    return frozenset(out)


def invented(text: str, allowed: frozenset[Decimal]) -> list[Decimal]:
    """The numbers of `text` that are not in `allowed`."""
    return [n for n in numbers_in(text) if n not in allowed]


# ---------------------------------------------------------------- rank


def _log() -> structlog.stdlib.BoundLogger:
    """The logger, looked up per call: a module-level one is cached on first use and
    structlog.testing.capture_logs would miss it when another test logged first."""
    return get_logger("money_at_risk.ai")


@dataclass(frozen=True)
class RankFact:
    """One item as the model sees it."""

    key: str
    kind: str
    amount: Decimal
    currency: str
    base_amount: Decimal | None
    due_on: date | None
    days_left: int | None
    ref: str | None


def _money(value: Decimal | None) -> str | None:
    return None if value is None else f"{value:.2f}"


def rank_payload(base_currency: str, today: date, facts: Sequence[RankFact]) -> str:
    return json.dumps(
        {
            "base_currency": base_currency,
            "today": today.isoformat(),
            "items": [
                {
                    "key": f.key,
                    "kind": f.kind,
                    "amount": _money(f.amount),
                    "currency": f.currency,
                    "base_amount": _money(f.base_amount),
                    "due_on": f.due_on.isoformat() if f.due_on else None,
                    "days_left": f.days_left,
                    "ref": f.ref,
                }
                for f in facts
            ],
        },
        ensure_ascii=False,
    )


def rank_allowed(today: date, facts: Sequence[RankFact]) -> frozenset[Decimal]:
    """The input's amounts, dates, days and references (never its keys: they hold ids)."""
    values: list[str | Decimal | date | int | None] = [today]
    for f in facts:
        values += [f.amount, f.base_amount, f.due_on, f.days_left, f.ref]
        # As the payload writes them (2 decimals), so a rounded base amount is not "invented".
        values += [_money(f.amount), _money(f.base_amount)]
    return allowed_numbers(*values)


type RankRefusal = Literal[
    "unknown_key", "duplicate_key", "ranks_not_1_to_n", "invented_number", "empty_explanation"
]


def check_ranking(
    output: MoneyAtRiskRanking, facts: Sequence[RankFact], allowed: frozenset[Decimal]
) -> tuple[list[RankedRow] | None, RankRefusal | None]:
    """The model's ranking when it only reorders and words the input; else why it is refused."""
    keys = {f.key for f in facts}
    seen: set[str] = set()
    for item in output.items:
        if item.key not in keys:
            return None, "unknown_key"
        if item.key in seen:
            return None, "duplicate_key"
        seen.add(item.key)
    ranks = sorted(i.rank for i in output.items)
    if ranks != list(range(1, len(ranks) + 1)):
        return None, "ranks_not_1_to_n"
    if any(invented(i.explanation, allowed) for i in output.items):
        return None, "invented_number"
    rows = [RankedRow(i.key, i.rank, one_line(i.explanation)) for i in output.items]
    if any(not r.explanation for r in rows):
        return None, "empty_explanation"
    return sorted(rows, key=lambda r: r.rank), None


type RankStatus = Literal["ranked", "skipped", "ai_off", "failed", "refused"]


@dataclass(frozen=True)
class RankOutcome:
    status: RankStatus
    rows: list[RankedRow]
    run_id: uuid.UUID | None = None
    reason: str | None = None


class MoneyAtRiskRankReader(Reader[MoneyAtRiskRanking]):
    task: ClassVar[str] = RANK_TASK
    output_type = MoneyAtRiskRanking
    instruction: ClassVar[str] = "Rank every item in the data block above and return the JSON."


class MoneyAtRiskDraftReader(Reader[MoneyAtRiskDraft]):
    task: ClassVar[str] = DRAFT_TASK
    output_type = MoneyAtRiskDraft
    instruction: ClassVar[str] = "Write the message for the item above and return the JSON."


# ---------------------------------------------------------------- draft


@dataclass(frozen=True)
class DraftFacts:
    key: str
    kind: str
    action: str
    ref: str | None
    amount: Decimal
    currency: str
    due_on: date | None
    days_left: int | None
    party_name: str
    company_name: str
    note: str | None = None

    @property
    def amount_text(self) -> str:
        return f"{self.currency} {self.amount:,.2f}"


def draft_payload(f: DraftFacts) -> str:
    lines = [
        f"kind: {f.kind}",
        f"action: {f.action}",
        f"ref: {f.ref or '-'}",
        f"amount: {f.currency} {f.amount:.2f}",
        f"due_on: {f.due_on.isoformat() if f.due_on else '-'}",
        f"days_left: {f.days_left if f.days_left is not None else '-'}",
        f"recipient: {f.party_name}",
        f"company: {f.company_name}",
    ]
    if f.note:
        lines.append(f"note: {f.note}")
    return "\n".join(lines)


def draft_allowed(f: DraftFacts, today: date) -> frozenset[Decimal]:
    return allowed_numbers(
        today, f.amount, f"{f.amount:.2f}", f.due_on, f.days_left, f.ref, f.party_name,
        f.company_name, f.note,
    )  # fmt: skip


def names_ref(text: str, ref: str | None) -> bool:
    """The text names the record: its reference's longest part with a digit (EXP-0377 of
    "RoDTEP · EXP-0377"), or the whole reference when it has none."""
    if not ref:
        return True
    parts = [p for p in re.split(r"[^\w\-/]+", ref) if any(c.isdigit() for c in p)]
    needle = max(parts, key=len) if parts else ref
    return needle.lower() in text.lower()


type DraftRefusal = Literal["invented_number", "bank_details", "missing_ref_or_amount"]


def check_draft(
    output: MoneyAtRiskDraft, facts: DraftFacts, today: date
) -> tuple[tuple[str, str] | None, DraftRefusal | None]:
    subject, body = one_line(output.subject), without_controls(output.body)
    if not subject or not body:
        return None, "missing_ref_or_amount"
    text = f"{subject}\n{body}"
    if BANK_DETAILS.search(text):
        return None, "bank_details"
    if invented(text, draft_allowed(facts, today)):
        return None, "invented_number"
    if not names_ref(text, facts.ref) or facts.amount not in numbers_in(body):
        return None, "missing_ref_or_amount"
    return (subject, body), None


class _Params(dict[str, str]):
    def __missing__(self, key: str) -> str:
        return "-"


def template_draft(f: DraftFacts, *, no_ref: str, no_date: str) -> tuple[str, str]:
    """The manual twin: the copy template of the item's next step, filled with its facts."""
    template = MONEY_AT_RISK_DRAFTS[f.action]
    params = _Params(
        ref=f.ref or no_ref,
        amount=f.amount_text,
        date=f.due_on.strftime("%d %b %Y") if f.due_on else no_date,
        party=f.party_name,
        company=f.company_name,
    )
    return template["subject"].format_map(params)[:150], template["body"].format_map(params)


@dataclass(frozen=True)
class DraftText:
    subject: str
    body: str
    ai_drafted: bool
    run_id: uuid.UUID | None = None


# ---------------------------------------------------------------- the model calls


def rank_input(base_currency: str, today: date, facts: Sequence[RankFact]) -> ReaderInput:
    """The rank task's input: the facts as one data block (they hold text people typed)."""
    return ReaderInput(
        items=[UntrustedText(rank_payload(base_currency, today, facts), source="our_records")],
        context={"items": str(len(facts))},
    )


def draft_input(facts: DraftFacts) -> ReaderInput:
    return ReaderInput(
        items=[UntrustedText(draft_payload(facts), source="our_records")],
        context={"action": facts.action},
    )


class MoneyAtRiskModelCalls:
    """Both tasks through the model router. Nothing here raises for a model problem: the caller
    keeps the deterministic list or the template."""

    def __init__(self, router: ModelRouter) -> None:
        self._rank = MoneyAtRiskRankReader(router)
        self._draft = MoneyAtRiskDraftReader(router)

    async def rank(
        self, ctx: TenantContext, base_currency: str, today: date, facts: Sequence[RankFact]
    ) -> RankOutcome:
        if len(facts) < 2:
            return RankOutcome("skipped", [])
        try:
            result = await self._rank.read(
                ctx,
                rank_input(base_currency, today, facts),
                workflow=WORKFLOW,
                node="rank",
            )
        except AIFeatureDisabledError:
            return RankOutcome("ai_off", [])
        if not result.ok or result.output is None:
            _log().info(
                "money_at_risk.rank_failed", run_id=str(result.run.id), reason=result.reason
            )
            return RankOutcome("failed", [], result.run.id, result.reason)
        rows, refusal = check_ranking(result.output, facts, rank_allowed(today, facts))
        if rows is None:
            _log().warning("money_at_risk.rank_refused", run_id=str(result.run.id), reason=refusal)
            return RankOutcome("refused", [], result.run.id, refusal)
        return RankOutcome("ranked", rows, result.run.id)

    async def draft(self, ctx: TenantContext, facts: DraftFacts, today: date) -> DraftText | None:
        """The AI's subject and body, or None (AI off, failed or refused: use the template)."""
        try:
            result = await self._draft.read(
                ctx,
                draft_input(facts),
                workflow=WORKFLOW,
                node="draft",
            )
        except AIFeatureDisabledError:
            return None
        if not result.ok or result.output is None:
            _log().info(
                "money_at_risk.draft_failed", run_id=str(result.run.id), reason=result.reason
            )
            return None
        text, refusal = check_draft(result.output, facts, today)
        if text is None:
            _log().warning("money_at_risk.draft_refused", run_id=str(result.run.id), reason=refusal)
            return None
        return DraftText(text[0], text[1], True, result.run.id)
