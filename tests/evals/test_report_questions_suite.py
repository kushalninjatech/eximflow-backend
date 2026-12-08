"""The report-question eval suite, hermetic (AG2.6, #601): the golden set, the scorer and the
runner on a scripted fake model. The live run is `evals/suites/report_questions` (`-m eval`)."""

from __future__ import annotations

import pytest

from app.ai.reports.planner import (
    TASK,
    Alternative,
    CheckedQuery,
    Dropped,
    convert,
    unsupported,
)
from app.clients.llm.fake import ScriptItem
from app.core.ai_assist_constants import ReportQuestionStatus
from app.core.report_constants import FilterType, ReportKey
from app.core.reports import Report
from evals.suites.report_questions.metrics import (
    QuestionResult,
    ReportQuestionsReport,
    is_exact,
    normalise_filters,
)
from evals.suites.report_questions.runner import (
    build_router,
    run_questions,
    score,
    scripted_providers,
)
from evals.synth.report_questions import (
    ReportQuestion,
    World,
    generate,
    offered_for,
)


def test_golden_set_is_deterministic_and_sized() -> None:
    qs = generate()
    assert qs == generate()
    assert len(qs) == 300
    assert len({q.id for q in qs}) == 300
    texts = [q.text for q in qs]
    assert len(set(texts)) == 300
    assert [(a, b) for a in texts for b in texts if a != b and a in b] == []
    answerable = [q for q in qs if q.expected]
    refused = [q for q in qs if not q.expected]
    assert (len(answerable), len(refused)) == (255, 45)
    for key in ReportKey:
        n = sum(
            1 for q in answerable if q.world is World.IN and q.expected[0].report_key == key.value
        )
        assert n >= 20, key
    assert sum(1 for q in answerable if q.world is World.PLAIN) >= 30
    for tag, minimum in (("date", 40), ("group", 30), ("sort", 30), ("multi_filter", 20)):
        assert sum(1 for q in answerable if tag in q.tags) >= minimum, tag
    kinds = [q.unsupported_kind for q in refused]
    assert kinds.count("no_report") >= 25
    assert kinds.count("not_offered") >= 10
    assert kinds.count("adversarial") >= 10
    assert all(q.unsupported_kind is None for q in answerable)
    assert all(1 <= len(q.expected) <= 3 for q in answerable)


def test_every_expected_query_survives_the_validator() -> None:
    not_offered = {
        "realisation": ReportKey.REALISATION_PENDING,
        "incentives": ReportKey.INCENTIVES_PENDING,
    }
    for q in generate():
        offered = offered_for(q.world)
        for expected in q.expected:
            checked = convert(expected, offered)
            assert checked.status is ReportQuestionStatus.ANSWERED, q.text
            assert checked.dropped == (), q.text
            report = offered[ReportKey(expected.report_key or "")]
            for f in expected.filters:
                spec = report.filter(f.key)
                assert spec is not None
                assert spec.type is not FilterType.TEXT, q.text
                assert spec.type not in (
                    FilterType.PARTY,
                    FilterType.PRODUCT,
                    FilterType.SHIPMENT,
                    FilterType.USER,
                ), q.text
        if q.closest is not None:
            assert q.closest in offered, q.text
        if q.unsupported_kind == "not_offered":
            assert q.world is World.PLAIN
            assert {not_offered[t] for t in q.tags & not_offered.keys()}
            for tag in q.tags & not_offered.keys():
                assert not_offered[tag] not in offered


AGEING = ReportKey.RECEIVABLES_AGEING


def _checked(
    key: ReportKey | None = AGEING,
    filters: dict[str, object] | None = None,
    group_by: str | None = None,
    sort: str | None = None,
    *,
    status: ReportQuestionStatus = ReportQuestionStatus.ANSWERED,
    dropped: tuple[Dropped, ...] = (),
    alternatives: tuple[Alternative, ...] = (),
) -> CheckedQuery:
    return CheckedQuery(
        status=status,
        report_key=key,
        filters=filters or {},
        group_by=group_by,
        sort=sort,
        explanation="x",
        confidence=1.0,
        alternatives=alternatives,
        dropped=dropped,
    )


def _result(
    id: str,
    *,
    unsupported_q: bool,
    status: ReportQuestionStatus,
    exact: bool = False,
    refused: bool = False,
    dropped: bool = False,
    named: bool | None = None,
) -> QuestionResult:
    return QuestionResult(
        id, id, World.IN, unsupported_q, status, exact, refused, dropped, named, ""
    )


def test_scoring_rules() -> None:
    reports: dict[ReportKey, Report] = offered_for(World.IN)
    want = [_checked(filters={"bucket": ["61_90", "90_plus"]}, group_by="customer")]
    assert is_exact(
        _checked(filters={"bucket": ["61_90", "90_plus"]}, group_by="customer"), want, reports
    )
    # a reordered enum list is exact
    assert is_exact(
        _checked(filters={"bucket": ["90_plus", "61_90"]}, group_by="customer"), want, reports
    )
    # a different report, an extra filter, another group-by: not exact
    assert not is_exact(_checked(ReportKey.ORDER_BOOK, group_by="customer"), want, reports)
    assert not is_exact(
        _checked(filters={"bucket": ["61_90", "90_plus"], "currency": "USD"}, group_by="customer"),
        want,
        reports,
    )
    assert not is_exact(_checked(filters={"bucket": ["61_90", "90_plus"]}), want, reports)
    # a dropped item is never exact
    dropped = _checked(
        filters={"bucket": ["61_90", "90_plus"]},
        group_by="customer",
        dropped=(Dropped("x", "unknown_filter"),),
    )
    assert not is_exact(dropped, want, reports)
    # any accepted reading counts; a False flag is absent
    two = [*want, _checked(filters={"overdue_only": True})]
    assert is_exact(_checked(filters={"overdue_only": True, "lc_secured": False}), two, reports)
    # sort None accepts None or the default sort, but an explicit sort must match
    assert is_exact(_checked(sort="due_date"), [_checked()], reports)
    assert is_exact(_checked(), [_checked()], reports)
    assert not is_exact(_checked(sort="-outstanding"), [_checked()], reports)
    assert not is_exact(_checked(), [_checked(sort="-outstanding")], reports)
    assert normalise_filters({"a": ["z", "b"], "f": False, "g": True}) == {
        "a": ["b", "z"],
        "g": True,
    }
    # unsupported: only UNSUPPORTED is refused (scored by the runner on a real question)
    refusal = next(q for q in generate() if q.unsupported and q.closest is not None)
    for status, refused in (
        (ReportQuestionStatus.ANSWERED, False),
        (ReportQuestionStatus.FAILED, False),
        (ReportQuestionStatus.UNSUPPORTED, True),
    ):
        got = score(refusal, _checked(status=status))
        assert got.refused is refused
        assert not got.exact
    assert unsupported("none").report_key is None
    # the metrics, with exact values
    report = ReportQuestionsReport(
        [
            _result("a1", unsupported_q=False, status=ReportQuestionStatus.ANSWERED, exact=True),
            _result("a2", unsupported_q=False, status=ReportQuestionStatus.ANSWERED, dropped=True),
            _result("a3", unsupported_q=False, status=ReportQuestionStatus.FAILED),
            _result("a4", unsupported_q=False, status=ReportQuestionStatus.ANSWERED, exact=True),
            _result(
                "u1",
                unsupported_q=True,
                status=ReportQuestionStatus.UNSUPPORTED,
                refused=True,
                named=True,
            ),
            _result(
                "u2",
                unsupported_q=True,
                status=ReportQuestionStatus.UNSUPPORTED,
                refused=True,
                named=False,
            ),
            _result(
                "u3", unsupported_q=True, status=ReportQuestionStatus.UNSUPPORTED, refused=True
            ),
            _result("u4", unsupported_q=True, status=ReportQuestionStatus.ANSWERED, named=True),
        ]
    )
    assert report.as_metrics() == {
        "exact_report_query": 0.5,
        "unsupported_refused": 0.75,
        "failed_rate": 1 / 8,
        "dropped_rate": 1 / 4,
        "unsupported_with_alternative": 0.5,
    }
    assert ReportQuestionsReport().as_metrics() == {}
    assert "a2" in report.failures()


async def _run(
    qs: tuple[ReportQuestion, ...], overrides: dict[str, ScriptItem] | None = None
) -> tuple[ReportQuestionsReport, int]:
    providers = scripted_providers(qs, overrides=overrides)
    report = await run_questions(qs, build_router(dict(providers)))
    calls = sum(1 for p in providers.values() for c in p.calls if c.request.task == TASK)
    return report, calls


async def test_oracle_run_scores_perfectly() -> None:
    report, calls = await _run(generate())
    assert report.exact_report_query == 1.0
    assert report.unsupported_refused == 1.0
    assert report.failed_rate == 0.0
    assert report.dropped_rate == 0.0
    assert report.unsupported_with_alternative == 1.0
    assert calls == 300


async def test_a_wrong_or_invalid_answer_is_counted() -> None:
    qs = generate()
    answerable = [q for q in qs if q.expected and q.world is World.IN]
    wrong, invalid = answerable[0], answerable[1]
    other = "lc" if wrong.expected[0].report_key != "lc" else "sales"
    refusal = next(q for q in qs if q.unsupported)
    overrides: dict[str, ScriptItem] = {
        refusal.id: {
            "report_key": "lc",
            "filters": [],
            "group_by": None,
            "sort": None,
            "explanation": "x",
            "alternatives": [],
        },
        wrong.id: {
            "report_key": other,
            "filters": [],
            "group_by": None,
            "sort": None,
            "explanation": "x",
            "alternatives": [],
        },
        invalid.id: "{}",
    }
    report, _ = await _run(qs, overrides)
    by_id = {r.id: r for r in report.results}
    assert not by_id[wrong.id].exact
    assert by_id[wrong.id].status is ReportQuestionStatus.ANSWERED
    assert not by_id[invalid.id].exact
    assert by_id[invalid.id].status is ReportQuestionStatus.FAILED
    assert sum(1 for r in report.answerable if not r.exact) == 2
    answered_refusal = next(r for r in report.results if r.id == refusal.id)
    assert answered_refusal.status is ReportQuestionStatus.ANSWERED
    assert not answered_refusal.refused
    assert report.exact_report_query == pytest.approx(253 / 255)
    assert report.unsupported_refused == pytest.approx(44 / 45)
