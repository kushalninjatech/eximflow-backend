"""Daily metrics from runs and matches (ADR 0212): counts, rates with successes and n."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.core.shadow import MetricKey, Verdict
from app.repositories.shadow import MatchTotals
from app.services.shadow.compare import metric_rows

DAY = date(2026, 12, 1)


def rows_by_metric(rows: list) -> dict[str, tuple[Decimal, int, int]]:  # type: ignore[type-arg]
    return {r.metric: (r.value, r.n, r.successes) for r in rows}


def test_runs_without_matches_give_zero_rates_and_counts() -> None:
    rows = metric_rows([(DAY, "follow_ups", "send_reminder", "regular_forwarder", 4)], [])
    m = rows_by_metric(rows)
    assert m[MetricKey.RUNS.value] == (Decimal(4), 4, 4)
    assert m[MetricKey.COMPARED.value] == (Decimal(0), 0, 0)
    assert m[MetricKey.MATCH_RATE.value] == (Decimal(0), 0, 0)
    assert MetricKey.FIELD_ACCURACY.value not in m
    assert {r.action_type for r in rows} == {"send_reminder"}


def test_rates_exclude_no_human_action_and_keep_exact_counts() -> None:
    totals = MatchTotals(
        day=DAY,
        job="document_reading",
        action_type="",
        recipient_class="",
        verdicts={"match": 2, "partial": 1, "no_human_action": 5},
        critical_errors=1,
        fields_scored=9,
        fields_matched=7,
    )
    m = rows_by_metric(metric_rows([(DAY, "document_reading", "", "", 8)], [totals]))
    assert m[MetricKey.COMPARED.value][1] == 8
    assert m[MetricKey.MATCH_RATE.value] == (Decimal("0.666667"), 3, 2)
    assert m[MetricKey.CRITICAL_ERROR_RATE.value] == (Decimal("0.333333"), 3, 1)
    assert m[MetricKey.FIELD_ACCURACY.value] == (Decimal("0.777778"), 9, 7)
    assert m[Verdict.NO_HUMAN_ACTION.value][1] == 5
    assert m[MetricKey.CRITICAL_ERRORS.value][1] == 1


def test_a_day_with_matches_but_no_new_runs_still_reports_them() -> None:
    totals = MatchTotals(DAY, "intake_linking", "", "", {"miss": 1}, 1, 0, 0)
    m = rows_by_metric(metric_rows([], [totals]))
    assert m[MetricKey.RUNS.value][1] == 0
    assert m[MetricKey.MATCH_RATE.value] == (Decimal(0), 1, 0)


def test_every_row_satisfies_the_table_check() -> None:
    totals = MatchTotals(DAY, "payment_matching", "", "", {"match": 3, "miss": 2}, 0, 10, 8)
    for row in metric_rows([(DAY, "payment_matching", "", "", 5)], [totals]):
        assert 0 <= row.successes <= row.n
        assert Decimal(0) <= row.value
