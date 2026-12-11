"""Hermetic tests of the HS suggestion eval (#696): golden-set shape, grader maths, scripted runs
through the real `HsSuggestReader` and router with fake providers, nightly entry, results shape.
No network, no database."""

from __future__ import annotations

import re
from collections import Counter
from datetime import date
from pathlib import Path
from typing import NoReturn

import pytest
from pydantic import SecretStr

from app.ai.evals.evaluate import evaluate_job
from app.ai.evals.gates import EvalLevel, GateStatus, load_gates
from app.ai.evals.results import (
    EvalResults,
    FamiliesInfo,
    SuiteRecord,
    SuiteStatus,
    Tally,
    dump_results,
    parse_results,
)
from app.clients.llm import factory as llm_factory
from app.core import clock
from app.core.config import Settings, get_settings
from evals import nightly
from evals.reporting import METRICS_ENV, ROOT, read_metrics, record_metrics
from evals.suites.classification import metrics as m
from evals.suites.classification import record, runner
from evals.suites.classification.runner import run_items, scripted_router

GATES = load_gates(ROOT / "evals" / "gates.yaml")
JOB = "hs_suggestions"
ITEMS = m.load_golden()
_URL = {
    "cbp_cross": re.compile(r"^https://rulings\.cbp\.gov/ruling/([A-Z]{1,2}\d{6})$"),
    "eu_ebti": re.compile(r"^https://ec\.europa\.eu/taxation_customs/dds2/ebti/\S+$"),
}


def _record(metrics: dict[str, float], status: SuiteStatus = SuiteStatus.PASSED) -> EvalResults:
    """A nightly results file holding one `classification` record (as `nightly.py` writes it)."""
    tests = Tally(passed=1) if status is SuiteStatus.PASSED else Tally(failed=1)
    record = SuiteRecord(
        suite=m.SUITE,
        level=EvalLevel.L1,
        jobs=GATES.jobs_for(m.SUITE),
        real_models=True,
        status=status,
        tests=tests,
        metrics=metrics,
        families=("anthropic", "google"),
    )
    return EvalResults(
        generated_at=clock.now(),
        families=FamiliesInfo(available=("anthropic", "google"), real_models=True),
        suites=(record,),
    )


def _gate(metrics: dict[str, float], status: SuiteStatus = SuiteStatus.PASSED) -> GateStatus:
    return evaluate_job(GATES, _record(metrics, status), JOB).status


# ---------------------------------------------------------------- AC1 golden set


def test_ac1_golden_set_shape() -> None:
    assert len(ITEMS) == 500
    assert [i.id for i in ITEMS] == [f"HS-{n:04d}" for n in range(1, 501)]  # fixed order
    assert len({i.ruling_ref for i in ITEMS}) == 500
    assert len({i.product_text for i in ITEMS}) == 500  # the scripted oracle finds items by text
    for i in ITEMS:
        assert i.source in m.COUNTRY, i.id
        found = _URL[i.source].match(i.url)
        assert found is not None, (i.id, i.url)
        if i.source == "cbp_cross":
            assert found.group(1) == i.ruling_ref, i.id
        assert date.fromisoformat(i.accessed) <= clock.now().date(), i.id
        assert re.fullmatch(r"\d{6}", i.expected_hs6), i.id
        assert i.chapter == int(i.expected_hs6[:2]), i.id
        assert i.expected_hs6[:4] in m.known_headings(), i.id
        assert 0 < len(i.product_text) <= 600, i.id
        assert i.product_text == i.product_text.strip(), i.id
        assert not m.leaks(i.product_text), (i.id, m.leaks(i.product_text))
        assert not re.search(r"\d{4,}", i.product_text), i.id
        assert not re.search(r"heading|subheading|classified", i.product_text, re.I), i.id
    chapters = Counter(i.chapter for i in ITEMS)
    assert len(chapters) >= 60
    assert max(chapters.values()) <= 30  # 6 % of 500


def test_sources_document_every_source_and_access_date() -> None:
    sources = (ROOT / "evals" / "data" / "classification" / "SOURCES.md").read_text("utf-8")
    assert "rulings.cbp.gov" in sources
    for accessed in {i.accessed for i in ITEMS}:
        assert accessed in sources


def test_leak_finder_catches_codes_and_answer_words() -> None:
    assert m.leaks("Steel bolts, 8 mm.") == []
    assert m.leaks("Provided for in 7318.15")
    assert m.leaks("Provided for in 73.18.15")
    assert m.leaks("see 73181500") == ["73181500"]
    assert m.leaks("falls in heading x") == ["heading"]
    assert m.leaks("is Classified elsewhere") == ["Classified"]


# ---------------------------------------------------------------- AC2 scripted runs


async def test_ac2_scripted_and_misread() -> None:
    exact, records = await run_items(ITEMS, scripted_router(ITEMS, "exact"))
    assert exact.top3_accuracy == 1.0, exact.misses()[:5]
    assert exact.top1_accuracy == 1.0
    assert exact.empty_rate == 0.0
    assert exact.escalation_rate == 0.0
    assert all(r["status"] == "succeeded" for r in records)
    assert exact.passes()
    assert _gate(exact.as_metrics()) is GateStatus.MET

    misread, _ = await run_items(ITEMS, scripted_router(ITEMS, "misread"))
    print(misread.summary().splitlines()[0])  # noqa: T201 - the scripted run's metrics line
    assert misread.top3_accuracy <= 0.95
    # The first item and every tenth one are wrong: 449 of 500, just under the 0.9 bar.
    assert misread.top3_accuracy == pytest.approx(449 / 500)
    assert not misread.passes()
    assert _gate(misread.as_metrics()) is GateStatus.NOT_MET
    # The wrong answers are low-confidence: the router escalated them to the frontier tier.
    assert misread.escalation_rate == pytest.approx(51 / 500)
    # A failing eval run is not met whatever it measured.
    assert _gate(misread.as_metrics(), SuiteStatus.FAILED) is GateStatus.NOT_MET


# ---------------------------------------------------------------- AC3 metric maths

_ITEM = m.GoldenItem(
    id="T-1",
    source="cbp_cross",
    ruling_ref="N000001",
    url="https://rulings.cbp.gov/ruling/N000001",
    accessed="2026-12-12",
    product_text="A 70% aqueous solution of sorbitol, food grade, in drums.",
    expected_hs6="290544",
    chapter=29,
)


def S(code: str, quote: str | None = None) -> m.Suggested:  # noqa: N802 - short test helper
    return m.Suggested(code, 0.8, quote)


def test_ac3_metric_maths() -> None:
    # The ticket's example: a 10-digit national code still hits at HS-6.
    hit = m.grade_item(_ITEM, [S("2905.44.0000"), S("3824.60.0000"), S("1702.30.0000")])
    assert hit.kept == ("2905440000", "3824600000", "1702300000")
    assert hit.top3_hit
    assert hit.top1_hit
    assert hit.heading_top3_hit

    # Second place still counts for top-3, not for top-1.
    second = m.grade_item(_ITEM, [S("3824600000"), S("2905440000")])
    assert second.top3_hit
    assert not second.top1_hit

    # Same heading, other subheading: a heading hit, not an HS-6 hit.
    heading = m.grade_item(_ITEM, [S("2905490000")])
    assert heading.heading_top3_hit
    assert not heading.top3_hit

    # Dropped by #97's checks, never counted:
    dropped = [
        S("29054400"),  # 8 digits: the US pack wants 10 for export
        S("2905440000", quote="not in the product text"),  # quote not in the source
        S("7700000000"),  # chapter 77 is reserved
    ]
    gone = m.grade_item(_ITEM, dropped)
    assert gone.kept == ()
    assert not gone.top3_hit
    assert not gone.heading_top3_hit
    no_heading = m.grade_item(_ITEM, [S("2905440000")], headings=frozenset({"3824"}))
    assert no_heading.kept == ()
    assert not no_heading.top3_hit
    # A verbatim quote (case and spaces aside) keeps it.
    quoted = m.grade_item(_ITEM, [S("2905440000", quote="AQUEOUS  solution of sorbitol")])
    assert quoted.top1_hit

    # A repeated code is kept once, so a fourth code can reach the top three.
    repeated = m.grade_item(
        _ITEM, [S("1702300000"), S("1702.30.0000"), S("3824600000"), S("2905440000")]
    )
    assert repeated.kept == ("1702300000", "3824600000", "2905440000")
    assert repeated.top3_hit
    # Only the first three kept codes count.
    fourth = m.grade_item(
        _ITEM, [S("1702300000"), S("3824600000"), S("2106900000"), S("2905440000")]
    )
    assert not fourth.top3_hit

    failed = m.grade_item(_ITEM, None, escalated=True, reason="ProviderUnavailableError")
    assert failed.failed
    assert not failed.top3_hit

    report = m.ClassificationReport([hit, second, heading, gone, failed])
    assert report.top3_accuracy == pytest.approx(2 / 5)
    assert report.top1_accuracy == pytest.approx(1 / 5)
    assert report.heading_top3_accuracy == pytest.approx(3 / 5)
    assert report.empty_rate == pytest.approx(2 / 5)
    assert report.escalation_rate == pytest.approx(1 / 5)
    assert report.as_metrics()["failed"] == 1.0
    assert not report.passes()
    assert m.ClassificationReport().top3_accuracy == 0.0


def test_bar_matches_the_gate() -> None:
    (suite,) = GATES.jobs[JOB].suites
    assert suite.suite == m.SUITE
    assert suite.level is EvalLevel.L1
    assert suite.size == len(ITEMS)
    (bar,) = suite.thresholds
    assert bar.metric == "top3_accuracy"
    assert float(bar.value) == m.MIN_TOP3_ACCURACY


# ---------------------------------------------------------------- AC4 nightly


def test_ac4_nightly_lists_classification() -> None:
    spec = next(s for s in nightly.SUITES if s.name == m.SUITE)
    assert spec.targets == ("evals/suites/classification",)
    assert spec.planned is None
    assert spec.marker == "eval"
    assert spec.level is EvalLevel.L1
    assert spec.real_models
    for target in spec.targets:
        assert (ROOT / target).is_dir()


# ---------------------------------------------------------------- AC5 results shape


async def test_ac5_results_shape(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(METRICS_ENV, str(tmp_path))
    items = ITEMS[:50]
    report, _ = await run_items(items, scripted_router(items, "exact"))
    record_metrics(m.SUITE, report.as_metrics())
    measured, _ = read_metrics(tmp_path, m.SUITE)
    for name in (
        "top3_accuracy",
        "top1_accuracy",
        "heading_top3_accuracy",
        "empty_rate",
        "escalation_rate",
    ):
        assert 0.0 <= measured[name] <= 1.0, name
    # Through the results file and back, as the gate loader reads it.
    results = parse_results(dump_results(_record(measured)))
    status = evaluate_job(GATES, results, JOB)
    assert status.status is GateStatus.MET
    (check,) = status.suites[0].checks
    assert check.metric == "top3_accuracy"
    assert check.measured == 1.0
    assert check.holds


# ---------------------------------------------------------------- the owner-run recorder


def _never(*_: object, **__: object) -> NoReturn:
    raise AssertionError("the recorder built a provider")


@pytest.fixture
def no_providers(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Any provider, router or run the recorder would start fails the test; returns an out path."""
    monkeypatch.setattr(record, "live_router", _never)
    monkeypatch.setattr(record, "run_items", _never)
    monkeypatch.setattr(runner, "get_llm_providers", _never)
    monkeypatch.setattr(llm_factory, "build_llm_providers", _never)
    return tmp_path / "hs_suggest.json"


def _settings(**keys: str | None) -> Settings:
    base = get_settings()
    update: dict[str, object] = dict.fromkeys(record.KEY_FIELDS)
    update.update({k: SecretStr(v) if v else None for k, v in keys.items()})
    return base.model_copy(update=update)


def test_recorder_refuses_without_live_flag(
    monkeypatch: pytest.MonkeyPatch, no_providers: Path
) -> None:
    monkeypatch.setattr(record, "get_settings", lambda: _settings(google_api_key="fake-key"))
    assert record.main([]) == 2
    assert record.main(["--out", str(no_providers), "--limit", "1"]) == 2
    assert not no_providers.exists()


def test_recorder_refuses_without_a_provider_key(
    monkeypatch: pytest.MonkeyPatch, no_providers: Path
) -> None:
    monkeypatch.setattr(record, "get_settings", _settings)
    assert record.main(["--live", "--out", str(no_providers)]) == 2
    assert not no_providers.exists()


def test_provider_key_check_reads_settings_only() -> None:
    assert not record.has_provider_key(_settings())
    for name in record.KEY_FIELDS:
        assert record.has_provider_key(_settings(**{name: "fake-key"}))
