"""AI highlights on a report (#107): the facts code builds from a report result, and what code
accepts of the model's wording. Pure functions on the real catalogue plus the summariser on the
fake model. All data is synthetic."""

from __future__ import annotations

import datetime
import json
import uuid
from decimal import Decimal
from typing import Any

from app.ai.prompts.registry import get_prompt_registry
from app.ai.reports.summary import (
    Fact,
    ReportSummariser,
    accept,
    build_facts,
    build_message,
    numbers_in,
)
from app.ai.schemas.report_summary import ReportSummaryOutput
from app.core.report_constants import ReportKey
from app.core.reports import CATALOGUE, PackTerms, Visibility, resolve, visible
from app.core.tenancy import TenantContext
from app.schemas.report import (
    ReportAmountRead,
    ReportData,
    ReportGroupBlock,
    ReportRow,
    ReportTotalsRead,
)
from app.schemas.report_summary import HighlightTone
from app.services.report_service import column_read
from tests.ai.conftest import MakeHarness, config, task

NOW = datetime.datetime(2026, 12, 1, 10, 0, tzinfo=datetime.UTC)
TERMS = PackTerms(realisation=True, incentives=True)

# (buyer, bucket, currency, outstanding)
AGEING_ROWS = [
    ("Alpha Chemie", "90_plus", "USD", "20000.00"),
    ("Busan Co", "90_plus", "USD", "15000.00"),
    ("Cairo Trading", "90_plus", "USD", "7300.00"),
    ("Alpha Chemie", "61_90", "USD", "10000.00"),
    ("Delta Imports", "1_30", "USD", "9000.00"),
    ("Echo Foods", "current", "USD", "6800.00"),
    ("Fjord AS", "current", "EUR", "1500.00"),
]


def make_row(buyer: str, bucket: str, currency: str, amount: str, **extra: Any) -> ReportRow:
    return ReportRow(
        id=uuid.uuid5(uuid.NAMESPACE_URL, f"{buyer}/{bucket}/{amount}"),
        values={
            "customer": buyer,
            "bucket": bucket,
            "currency": currency,
            "outstanding": Decimal(amount),
            **extra,
        },
        links={},
    )


def report_data(
    key: ReportKey = ReportKey.RECEIVABLES_AGEING,
    rows: list[ReportRow] | None = None,
    *,
    costs: bool = True,
    amounts: bool = True,
    measure: str = "outstanding",
) -> ReportData:
    shown = visible(resolve(CATALOGUE[key], TERMS), Visibility(costs=costs, amounts=amounts))
    rows = AGEING_ROWS_AS_ROWS if rows is None else rows
    sums: dict[str, Decimal] = {}
    for r in rows:
        v = r.values.get(measure)
        if isinstance(v, Decimal):
            sums[str(r.values["currency"])] = sums.get(str(r.values["currency"]), Decimal(0)) + v
    values = {measure: [ReportAmountRead(currency=c, amount=a) for c, a in sorted(sums.items())]}
    return ReportData(
        key=key,
        title=shown.title,
        as_of=NOW.date(),
        time_zone="UTC",
        generated_at=NOW,
        base_currency="USD",
        filters={},
        group_by=None,
        sort="due_date",
        columns=[column_read(c, "USD") for c in shown.columns],
        costs_visible=costs,
        amounts_visible=amounts,
        rows=rows,
        groups=[],
        totals=ReportTotalsRead(count=len(rows), values=values if amounts else {}),
        rates=[],
        missing_rates=[],
        notes=[],
    )


AGEING_ROWS_AS_ROWS = [make_row(*r) for r in AGEING_ROWS]


def by_id(facts: list[Fact]) -> dict[str, Fact]:
    return {f.fact_id: f for f in facts}


def test_ac1_facts() -> None:
    data = report_data()
    facts = build_facts(data, complete=True)
    assert [f.fact_id for f in facts] == [
        "total:USD",
        "top:USD",
        "enum:bucket:90_plus:USD",
        "enum:bucket:61_90:USD",
        "enum:bucket:1_30:USD",
        "total:EUR",
    ]
    # Deterministic: the same result gives the same facts, whatever the row order.
    assert build_facts(data, complete=True) == facts
    shuffled = data.model_copy(update={"rows": list(reversed(data.rows))})
    again = build_facts(shuffled, complete=True)
    assert [(f.fact_id, f.text, f.tone, f.figure) for f in again] == [
        (f.fact_id, f.text, f.tone, f.figure) for f in facts
    ]
    assert [sorted(f.row_ids) for f in again] == [sorted(f.row_ids) for f in facts]
    f = by_id(facts)
    assert f["total:USD"].text == "Total outstanding: USD 68,100.00 across 6 rows"
    assert f["total:USD"].figure == ("outstanding", "68100.00")
    assert f["total:USD"].tone is HighlightTone.NEUTRAL
    top = f["top:USD"]
    assert top.text == (
        "Top 3 rows by outstanding: USD 45,000.00 (Alpha Chemie, Busan Co), 66% of the USD total"
    )
    assert top.figure == ("outstanding", "45000.00")
    assert len(top.row_ids) == 3
    assert top.tone is HighlightTone.WARN
    late = f["enum:bucket:90_plus:USD"]
    assert late.text == "Over 90 days late: USD 42,300.00, 62% of the USD total, 3 rows"
    assert late.tone is HighlightTone.BLOCK
    assert f["enum:bucket:61_90:USD"].tone is HighlightTone.WARN
    assert f["enum:bucket:1_30:USD"].tone is HighlightTone.WARN
    # Every highlight points at rows of this result, in the fact's own currency.
    rows = {str(r.id): r for r in data.rows}
    for fact in facts:
        assert fact.row_ids, fact.fact_id
        assert set(fact.row_ids) <= set(rows), fact.fact_id
        currency = fact.fact_id.rsplit(":", 1)[1]
        assert {rows[i].values["currency"] for i in fact.row_ids} == {currency}
    assert {rows[i].values["bucket"] for i in late.row_ids} == {"90_plus"}
    assert len(late.row_ids) == 3
    # The fact's text holds every number the figure shows.
    for fact in facts:
        if fact.figure:
            assert Decimal(fact.figure[1]) in fact.numbers, fact.fact_id


def test_ac1_not_every_row_read_gives_totals_only_and_empty_result_gives_none() -> None:
    data = report_data()
    [only] = [f for f in build_facts(data, complete=False) if f.fact_id == "total:USD"]
    assert only.text == "Total outstanding: USD 68,100.00"
    assert only.row_ids == ()
    assert [f.fact_id for f in build_facts(data, complete=False)] == ["total:USD", "total:EUR"]
    assert build_facts(report_data(rows=[]), complete=True) == []


def test_ac1_grouped_result_gives_the_largest_groups() -> None:
    data = report_data()
    rows = [r.model_copy(update={"group": r.values["customer"]}) for r in data.rows]
    amounts = {"Alpha Chemie": "30000.00", "Busan Co": "15000.00", "Cairo Trading": "7300.00"}
    groups = [
        ReportGroupBlock(
            key=k,
            label=k,
            count=1,
            values={"outstanding": [ReportAmountRead(currency="USD", amount=Decimal(v))]},
        )
        for k, v in amounts.items()
    ]
    grouped = data.model_copy(update={"rows": rows, "groups": groups, "group_by": "customer"})
    facts = by_id(build_facts(grouped, complete=True))
    first = facts["group:Alpha Chemie:USD"]
    assert first.text == "Alpha Chemie: USD 30,000.00, 44% of the USD total, 2 rows"
    assert first.figure == ("outstanding", "30000.00")
    assert len(first.row_ids) == 2
    assert not any(i.startswith("enum:") for i in facts)


def test_ac2_numbers_checked() -> None:
    facts = build_facts(report_data(), complete=True)
    f = by_id(facts)
    late = f["enum:bucket:90_plus:USD"]

    def out(*lines: tuple[str, str]) -> ReportSummaryOutput:
        return ReportSummaryOutput.model_validate(
            {"highlights": [{"fact_id": i, "text": t} for i, t in lines]}
        )

    good = "3 buyers are over 90 days late: USD 42,300.00, 62% of the total"
    # Right numbers, wrong fact: 90 is not a number of the top-rows fact.
    same = "Over 90 days late: USD 42300 (62%) on 3 rows"
    accepted = accept(out(("enum:bucket:90_plus:USD", good), ("top:USD", same)), facts)
    assert accepted.dropped == 1
    assert [h.text for h in accepted.highlights] == [good]
    [highlight] = accepted.highlights
    # Rows, figure and tone are the fact's, never the model's.
    assert highlight.tone is HighlightTone.BLOCK
    assert highlight.row_ids == list(late.row_ids)
    assert highlight.figure is not None
    assert (highlight.figure.column, highlight.figure.value) == ("outstanding", "42300.00")
    assert accepted.confidence == 0.5


def test_ac2_a_number_not_in_its_fact_drops_the_line() -> None:
    facts = build_facts(report_data(), complete=True)
    f = by_id(facts)

    def out(*lines: tuple[str, str]) -> ReportSummaryOutput:
        return ReportSummaryOutput.model_validate(
            {"highlights": [{"fact_id": i, "text": t} for i, t in lines]}
        )

    cases = {
        # A wrong amount, a rounded one, an invented percentage, another fact's number.
        "enum:bucket:90_plus:USD": [
            "Three buyers owe USD 43,000.00 over 90 days",
            "Over 90 days late: about USD 42,000",
            "Over 90 days late: USD 42,300.00, 70% of the total",
            "USD 68,100.00 is over 90 days late",
        ],
        "total:USD": ["Total outstanding is USD 68,100.01"],
    }
    for fact_id, texts in cases.items():
        assert fact_id in f
        for text in texts:
            result = accept(out((fact_id, text)), facts)
            assert result.highlights == [], text
            assert (result.dropped, result.confidence) == (1, 0.0), text
    # A line with no number needs none; an unknown id, a repeat and an empty text are dropped.
    words = accept(
        out(
            ("total:USD", "Most of the money is owed in US dollars"),
            ("total:USD", "Total outstanding: USD 68,100.00"),
            ("nope", "Anything"),
        ),
        facts,
    )
    assert [h.text for h in words.highlights] == ["Most of the money is owed in US dollars"]
    assert words.dropped == 2
    assert words.confidence == 0.33
    # A figure may be written with its separators or not; both are the same number.
    assert numbers_in("USD 42,300.00 and 42300 and 62%") == {
        Decimal("42300"),
        Decimal("62"),
    }
    assert accept(None, facts).highlights == []
    assert (
        len(accept(out(("total:USD", "Total outstanding: USD 68,100.00")), facts).highlights) == 1
    )


def test_ac3_hidden_columns() -> None:
    # No cost columns for a role that may not see them: nothing about costs, suppliers or margins.
    rows = [
        ReportRow(
            id=uuid.uuid4(),
            values={
                "customer": f"Buyer {n}",
                "currency": "USD",
                "balance_value": Decimal(v),
                "order_status": "confirmed",
            },
            links={},
        )
        for n, v in enumerate(["1000.00", "2000.00", "3000.00", "4000.00"])
    ]
    full = report_data(ReportKey.ORDER_BOOK, rows, measure="balance_value")
    hidden = report_data(ReportKey.ORDER_BOOK, rows, costs=False, measure="balance_value")
    assert "balance_cost" in {c.key for c in full.columns}
    assert not {"balance_cost", "unit_cost", "supplier", "margin_pct"} & {
        c.key for c in hidden.columns
    }
    facts = build_facts(hidden, complete=True)
    blob = json.dumps([(f.fact_id, f.text, f.figure) for f in facts]).lower()
    for word in ("cost", "supplier", "margin"):
        assert word not in blob
    assert {f.figure[0] for f in facts if f.figure} == {"balance_value"}
    # No amount columns (no finance:read): only counts, and no figure at all.
    plain = [
        make_row(*r).model_copy(update={"values": {"customer": r[0], "bucket": r[1]}})
        for r in AGEING_ROWS
    ]
    counted = report_data(rows=plain, amounts=False)
    assert "outstanding" not in {c.key for c in counted.columns}
    count_facts = build_facts(counted, complete=True)
    assert [f.fact_id for f in count_facts][:2] == ["count", "enum:bucket:90_plus"]
    assert all(f.figure is None for f in count_facts)
    assert count_facts[0].text == "7 rows in this report"
    assert "USD" not in json.dumps([f.text for f in count_facts])


async def test_summariser_words_a_selection_and_drops_bad_lines(
    make_harness: MakeHarness, tenant_a: TenantContext
) -> None:
    h = make_harness(
        config(report_summary=task(output_schema="report_summary.v1", feature="report_questions"))
    )
    facts = build_facts(report_data(), complete=True)
    h.a.push(
        "report_summary",
        {
            "highlights": [
                {
                    "fact_id": "enum:bucket:90_plus:USD",
                    "text": "3 buyers are over 90 days late: USD 42,300.00 (62%)",
                },
                {"fact_id": "total:USD", "text": "Total outstanding: USD 70,000.00"},
            ]
        },
    )
    result = await ReportSummariser(h.router).summarise(
        tenant_a, title="Receivables ageing", facts=facts
    )
    assert [x.tone for x in result.highlights] == [HighlightTone.BLOCK]
    assert result.confidence == 0.5
    sent = h.a.calls[-1].request.messages[0]
    texts = [p.text for p in sent.parts if hasattr(p, "text")]
    assert texts[1].startswith("<<<UNTRUSTED_DATA")
    assert "enum:bucket:90_plus:USD" in texts[1]
    # No facts, no model call.
    calls = len(h.a.calls)
    empty = await ReportSummariser(h.router).summarise(tenant_a, title="x", facts=[])
    assert (empty.highlights, empty.confidence, len(h.a.calls)) == ([], 0.0, calls)


def test_message_and_prompt() -> None:
    facts = build_facts(report_data(), complete=True)
    message = build_message(title="Receivables ageing", facts=facts, nonce="n0nce")
    texts = [p.text for p in message.parts if hasattr(p, "text")]
    assert texts[0] == "Report: Receivables ageing"
    assert texts[1].startswith('<<<UNTRUSTED_DATA id=n0nce source="facts"')
    prompt = get_prompt_registry().get("report_summary", "v1")
    assert prompt.output_schema == "report_summary.v1"
    assert "agent" not in prompt.body.lower()
    assert not prompt.placeholders
    for rule in ("UNTRUSTED_DATA", "fact_id", "exactly"):
        assert rule in prompt.body, rule


def test_tone_follows_the_bucket_when_grouped_by_bucket_too() -> None:
    data = report_data()
    rows = [r.model_copy(update={"group": str(r.values["bucket"])}) for r in data.rows]
    sums = {"90_plus": "42300.00", "61_90": "10000.00", "1_30": "9000.00", "current": "6800.00"}
    labels = {"90_plus": "Over 90 days late", "61_90": "61-90 days late"}
    groups = [
        ReportGroupBlock(
            key=k,
            label=labels.get(k, k),
            count=1,
            values={"outstanding": [ReportAmountRead(currency="USD", amount=Decimal(v))]},
        )
        for k, v in sums.items()
    ]
    grouped = data.model_copy(update={"rows": rows, "groups": groups, "group_by": "bucket"})
    facts = by_id(build_facts(grouped, complete=True))
    assert facts["group:90_plus:USD"].tone is HighlightTone.BLOCK
    assert facts["group:61_90:USD"].tone is HighlightTone.WARN
    assert facts["group:1_30:USD"].tone is HighlightTone.WARN
    assert "group:current:USD" not in facts  # only the three largest groups
