"""AI highlights on a report (#107): code finds the facts, the model only words a selection.

`build_facts` reads a `ReportData` as the caller sees it (hidden columns are already gone from its
columns and rows) and computes candidate facts in code: the totals, the top rows by the first
visible money column, the largest groups or the shares of the first enum column. Each fact carries
its row ids, the figure it stands for and a tone, all set by code. The model gets the facts and
returns `[{fact_id, text}]`; `accept` keeps a line only when its fact id was offered, is not repeated
and every number in its text is a number of that fact (compared as decimals). The confidence is
set here from what was kept. Nothing is stored except the `ai_runs` row.
"""

from __future__ import annotations

import json
import re
import secrets
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from app.ai.readers.base import UntrustedText, content_ref, wrap_untrusted
from app.ai.router.router import ModelRouter, RunContext
from app.ai.router.selector import narrow_choices
from app.ai.schemas.report_summary import ReportSummaryOutput
from app.clients.llm.base import LLMMessage, TextPart
from app.core.report_constants import ColumnType
from app.core.tenancy import TenantContext
from app.schemas.report import ReportColumnRead, ReportData, ReportRow
from app.schemas.report_summary import (
    HighlightTone,
    ReportHighlight,
    ReportHighlightFigure,
)
from app.validators.iso import minor_units

TASK = "report_summary"
MAX_HIGHLIGHTS = 5
TOP_N = 3
MAX_GROUPS = 3
MAX_CURRENCIES = 2
MAX_ROW_IDS = 50
# Rows read for the facts; a report with more rows gets the totals facts only.
MAX_ROWS = 1000
# The top rows holding at least this share of a total are worth a warning.
CONCENTRATION_PERCENT = 50

# Tone of an enum code: how late an invoice is, how far a deadline has gone.
TONE_BY_CODE = {
    "current": HighlightTone.OK,
    "1_30": HighlightTone.WARN,
    "31_60": HighlightTone.WARN,
    "61_90": HighlightTone.WARN,
    "90_plus": HighlightTone.BLOCK,
}

_NUMBER = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")


@dataclass(frozen=True, slots=True)
class Fact:
    fact_id: str
    text: str
    tone: HighlightTone
    row_ids: tuple[str, ...]
    # (column, exact decimal as a string); None for a count.
    figure: tuple[str, str] | None

    @property
    def numbers(self) -> frozenset[Decimal]:
        return numbers_in(self.text)


def numbers_in(text: str) -> frozenset[Decimal]:
    """Every number in a text as a decimal ("42,300.00" and "42300" are the same number)."""
    found: set[Decimal] = set()
    for token in _NUMBER.findall(text):
        try:
            found.add(Decimal(token.replace(",", "")))
        except InvalidOperation:  # pragma: no cover - the pattern only matches decimals
            continue
    return frozenset(found)


def _quantum(currency: str) -> Decimal:
    found = minor_units(currency)
    return Decimal(1).scaleb(-(2 if found is None else found))


def _round(amount: Decimal, currency: str) -> Decimal:
    return amount.quantize(_quantum(currency), rounding=ROUND_HALF_UP)


def money(amount: Decimal, currency: str) -> str:
    return f"{currency} {_round(amount, currency):,f}"


def percent(part: Decimal, whole: Decimal) -> int:
    if whole <= 0:
        return 0
    return int((part * 100 / whole).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _ids(rows: Sequence[ReportRow]) -> tuple[str, ...]:
    return tuple(str(r.id) for r in rows) if len(rows) <= MAX_ROW_IDS else ()


def _amount(row: ReportRow, column: ReportColumnRead) -> Decimal | None:
    value = row.values.get(column.key)
    return value if isinstance(value, Decimal) else None


def _plural(n: int) -> str:
    return f"{n} row" if n == 1 else f"{n} rows"


def _measure(data: ReportData) -> ReportColumnRead | None:
    """The first visible money column that totals in each row's own currency."""
    for c in data.columns:
        if c.type is ColumnType.MONEY and c.summable and c.currency_column and not c.currency:
            return c
    return None


def _label_column(data: ReportData, measure: ReportColumnRead | None) -> ReportColumnRead | None:
    skip = {measure.currency_column} if measure is not None else set()
    for c in data.columns:
        if c.type is ColumnType.TEXT and c.key not in skip and c.key != "currency":
            return c
    return None


def _enum_column(data: ReportData) -> ReportColumnRead | None:
    return next((c for c in data.columns if c.type is ColumnType.ENUM and c.options), None)


def _names(rows: Sequence[ReportRow], column: ReportColumnRead | None) -> list[str]:
    if column is None:
        return []
    names = [str(r.values[column.key]) for r in rows if r.values.get(column.key)]
    return list(dict.fromkeys(names))


def build_facts(data: ReportData, *, complete: bool) -> list[Fact]:
    """The candidate facts of a report result, in a fixed order. `complete` says `data.rows` is
    every row of the result; otherwise only the totals (exact either way) are used."""
    measure = _measure(data)
    if measure is None:
        return _count_facts(data, complete=complete)
    label = measure.label.lower()
    label_column = _label_column(data, measure)
    totals = {
        a.currency: a.amount
        for a in data.totals.values.get(measure.key, [])
        if a.currency and a.amount is not None and a.amount > 0
    }
    facts: list[Fact] = []
    for currency in sorted(totals, key=lambda c: (-totals[c], c))[:MAX_CURRENCIES]:
        total = totals[currency]
        rows = [
            r
            for r in data.rows
            if r.values.get(measure.currency_column or "") == currency
            and _amount(r, measure) is not None
        ]
        text = f"Total {label}: {money(total, currency)}"
        if complete:
            text += f" across {_plural(len(rows))}"
        facts.append(
            Fact(
                f"total:{currency}",
                text,
                HighlightTone.NEUTRAL,
                _ids(rows) if complete else (),
                (measure.key, format(_round(total, currency), "f")),
            )
        )
        if not complete:
            continue
        facts += _top_fact(measure, label_column, rows, currency, total)
        facts += _group_facts(data, measure, rows, currency, total)
    return facts


def _top_fact(
    measure: ReportColumnRead,
    label_column: ReportColumnRead | None,
    rows: Sequence[ReportRow],
    currency: str,
    total: Decimal,
) -> list[Fact]:
    ranked = sorted(
        (r for r in rows if (_amount(r, measure) or Decimal(0)) > 0),
        key=lambda r: (-(_amount(r, measure) or Decimal(0)), str(r.id)),
    )
    top = ranked[:TOP_N]
    if len(top) < 2 or len(ranked) <= len(top):
        return []
    held = sum((_amount(r, measure) or Decimal(0) for r in top), Decimal(0))
    share = percent(held, total)
    names = _names(top, label_column)
    text = f"Top {len(top)} rows by {measure.label.lower()}: {money(held, currency)}"
    if names:
        text += f" ({', '.join(names)})"
    text += f", {share}% of the {currency} total"
    tone = HighlightTone.WARN if share >= CONCENTRATION_PERCENT else HighlightTone.NEUTRAL
    return [
        Fact(
            f"top:{currency}",
            text,
            tone,
            _ids(top),
            (measure.key, format(_round(held, currency), "f")),
        )
    ]


def _group_facts(
    data: ReportData,
    measure: ReportColumnRead,
    rows: Sequence[ReportRow],
    currency: str,
    total: Decimal,
) -> list[Fact]:
    """The largest groups when the report is grouped, else the largest codes of its first enum."""
    sums: dict[str, Decimal] = defaultdict(Decimal)
    members: dict[str, list[ReportRow]] = defaultdict(list)
    names: dict[str, str] = {}
    tones: dict[str, HighlightTone] = {}
    prefix = "group"
    if data.group_by and data.groups:
        for g in data.groups:
            key = g.key or ""
            names[key] = g.label or g.key or "(none)"
            for a in g.values.get(measure.key, []):
                if a.currency == currency and a.amount is not None:
                    sums[key] = a.amount
            members[key] = [r for r in rows if (r.group or "") == key]
            tones[key] = TONE_BY_CODE.get(key, HighlightTone.NEUTRAL)
    else:
        column = _enum_column(data)
        if column is None or column.options is None:
            return []
        prefix = f"enum:{column.key}"
        labels = {o.code: o.label for o in column.options}
        for r in rows:
            code = r.values.get(column.key)
            amount = _amount(r, measure)
            if code is None or amount is None:
                continue
            key = str(code)
            sums[key] += amount
            members[key].append(r)
            names[key] = labels.get(key, key)
            tones[key] = TONE_BY_CODE.get(key, HighlightTone.NEUTRAL)
        if len(sums) < 2:
            return []
    facts: list[Fact] = []
    for key in sorted(sums, key=lambda k: (-sums[k], k)):
        if len(facts) == MAX_GROUPS:
            break
        if sums[key] <= 0 or not members[key]:
            continue
        text = (
            f"{names[key]}: {money(sums[key], currency)}, "
            f"{percent(sums[key], total)}% of the {currency} total, {_plural(len(members[key]))}"
        )
        facts.append(
            Fact(
                f"{prefix}:{key}:{currency}",
                text,
                tones.get(key, HighlightTone.NEUTRAL),
                _ids(members[key]),
                (measure.key, format(_round(sums[key], currency), "f")),
            )
        )
    return facts


def _count_facts(data: ReportData, *, complete: bool) -> list[Fact]:
    """A report with no money column the caller sees: counts only, no figure."""
    count = data.totals.count
    if count == 0:
        return []
    facts = [
        Fact(
            "count",
            f"{_plural(count)} in this report",
            HighlightTone.NEUTRAL,
            _ids(data.rows) if complete else (),
            None,
        )
    ]
    column = _enum_column(data)
    if not complete or column is None or column.options is None:
        return facts
    members: dict[str, list[ReportRow]] = defaultdict(list)
    for r in data.rows:
        code = r.values.get(column.key)
        if code is not None:
            members[str(code)].append(r)
    if len(members) < 2:
        return facts
    labels = {o.code: o.label for o in column.options}
    for key in sorted(members, key=lambda k: (-len(members[k]), k))[:MAX_GROUPS]:
        rows = members[key]
        name = labels.get(key, key)
        facts.append(
            Fact(
                f"enum:{column.key}:{key}",
                f"{name}: {_plural(len(rows))}, {percent(Decimal(len(rows)), Decimal(count))}% "
                "of the rows",
                TONE_BY_CODE.get(key, HighlightTone.NEUTRAL),
                _ids(rows),
                None,
            )
        )
    return facts


# ---------------------------------------------------------------- accepting the model's lines


@dataclass(frozen=True, slots=True)
class Accepted:
    highlights: list[ReportHighlight]
    dropped: int
    confidence: float


def accept(output: ReportSummaryOutput | None, facts: Sequence[Fact]) -> Accepted:
    """Lines the model returned, as highlights: an unknown or repeated fact id, or a number that
    is not in the line's own fact, drops the line. Rows, figure and tone are the fact's."""
    if output is None:
        return Accepted([], 0, 0.0)
    by_id = {f.fact_id: f for f in facts}
    seen: set[str] = set()
    kept: list[ReportHighlight] = []
    lines = output.highlights[:MAX_HIGHLIGHTS]
    for line in lines:
        fact = by_id.get(line.fact_id)
        if fact is None or fact.fact_id in seen:
            continue
        text = line.text.strip()
        if not text or not numbers_in(text) <= fact.numbers:
            continue
        seen.add(fact.fact_id)
        kept.append(
            ReportHighlight(
                text=text,
                tone=fact.tone,
                row_ids=list(fact.row_ids),
                figure=(
                    ReportHighlightFigure(column=fact.figure[0], value=fact.figure[1])
                    if fact.figure
                    else None
                ),
            )
        )
    dropped = len(lines) - len(kept)
    confidence = round(len(kept) / len(lines), 2) if lines else 0.0
    return Accepted(kept, dropped, confidence)


# ---------------------------------------------------------------- the model call

INSTRUCTION = (
    "Choose the most useful facts above and answer with the JSON object: for each, its fact_id and "
    "one short line. Copy every number exactly from that fact."
)


def facts_json(facts: Sequence[Fact]) -> str:
    return json.dumps(
        [{"fact_id": f.fact_id, "text": f.text} for f in facts],
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )


def build_message(*, title: str, facts: Sequence[Fact], nonce: str) -> LLMMessage:
    """One user message: the report's title, then the facts (they hold names from the person's
    records) as an untrusted data block."""
    block = wrap_untrusted(UntrustedText(text=facts_json(facts), source="facts"), nonce)
    return LLMMessage(
        "user", (TextPart(f"Report: {title}"), TextPart(block), TextPart(INSTRUCTION))
    )


class ReportSummariser:
    """Holds the router; one `summarise` call per report result."""

    def __init__(self, router: ModelRouter) -> None:
        self._router = router

    async def summarise(self, ctx: TenantContext, *, title: str, facts: Sequence[Fact]) -> Accepted:
        if not facts:
            return Accepted([], 0, 0.0)
        item = UntrustedText(text=facts_json(facts), source="facts")
        result = await self._router.run(
            ctx,
            TASK,
            messages=[build_message(title=title, facts=facts, nonce=secrets.token_hex(8))],
            output_type=narrow_choices(
                ReportSummaryOutput, {"highlights.fact_id": [f.fact_id for f in facts]}
            ),
            meta=RunContext(
                workflow="report_questions",
                node="summary",
                input_refs={"facts": content_ref(item)},
            ),
        )
        if not result.ok or result.output is None:
            return Accepted([], 0, 0.0)
        return accept(result.output, facts)
