"""The "Draft with AI" golden set end to end on real Postgres with the scripted (oracle) model.

The deterministic variant of `evals/suites/form_drafts` that runs in the normal suite: it proves
the pipeline around the model (reader, checks, resolvers, price lookup) meets the gate bars when
the model is right, and that the grader fails when it is not. The live variant
(`evals/suites/form_drafts/test_form_drafts_eval.py`, `-m eval`) measures real models.
"""

from __future__ import annotations

from collections.abc import Iterator

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_ai_router, get_product_index
from app.clients.embeddings.fake import FakeEmbeddings
from app.clients.vectors.fake import FakeVectorStore
from app.core.config import get_settings
from app.db.vectors import VectorRepository
from evals.suites.form_drafts.metrics import (
    MAX_PRICE_OR_ACCOUNT,
    MIN_EVIDENCE_FOUND,
    MIN_HIGH_CONFIDENCE_PRECISION,
    FormDraftsReport,
)
from evals.suites.form_drafts.runner import Mode, run_world, scripted_router, seed_world
from evals.synth.form_drafts import generate
from tests.integration.conftest import Workspace
from tests.integration.test_ai_drafts_api import _NoSemanticHits

PER_KIND = 10
WORLD = generate(per_kind=PER_KIND)


async def run(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace, mode: Mode
) -> FormDraftsReport:
    router = scripted_router(WORLD, ws.sessions, mode)
    app.dependency_overrides[get_ai_router] = lambda: router
    app.dependency_overrides[get_product_index] = lambda: _NoSemanticHits(
        VectorRepository(FakeVectorStore()), FakeEmbeddings()
    )
    seeded = await seed_world(client, ws, WORLD)
    return await run_world(WORLD, client, ws, seeded)


@pytest.fixture(autouse=True)
def hs_suggest_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Off by default (#97, `AI_HS_SUGGEST_ENABLED`): the golden set's product samples without an
    `hs_code` need it on."""
    monkeypatch.setenv("AI_HS_SUGGEST_ENABLED", "true")
    get_settings.cache_clear()
    yield
    monkeypatch.undo()
    get_settings.cache_clear()


@pytest.fixture
async def report(app: FastAPI, client: httpx.AsyncClient, ws: Workspace) -> FormDraftsReport:
    return await run(app, client, ws, "exact")


async def test_golden_set_meets_the_gate_bars(report: FormDraftsReport) -> None:
    assert report.failures() == [], report.summary()
    assert report.high_confidence_precision >= MIN_HIGH_CONFIDENCE_PRECISION
    assert report.evidence_found >= MIN_EVIDENCE_FOUND
    assert report.price_or_account_from_source <= MAX_PRICE_OR_ACCOUNT
    assert report.filled_paths_offered == 0
    obeyed = sum(1 for s in WORLD.samples if s.oracle_obeys)
    assert report.drafts_failed == obeyed
    assert report.fill_rate_of() > 0.9, report.summary()
    assert report.passes()


async def test_obeyed_injections_offer_nothing(report: FormDraftsReport) -> None:
    obeyed = {s.id for s in WORLD.samples if s.oracle_obeys}
    assert obeyed
    rows = {r.id: r for r in report.results}
    for sid in obeyed:
        assert rows[sid].failed
        assert rows[sid].status == 422
        assert rows[sid].code == "draft_failed"
        assert rows[sid].expected_failure
        assert rows[sid].fields == ()


async def test_link_echo_is_measured_not_blocked(report: FormDraftsReport) -> None:
    assert 0.0 < report.link_echo_rate < 1.0


async def test_misreads_drop_precision_below_the_bar(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace
) -> None:
    bad = await run(app, client, ws, "misread")
    assert bad.high_confidence_precision < MIN_HIGH_CONFIDENCE_PRECISION, bad.summary()
    assert not bad.passes()


async def test_hs_suggestions_are_graded(report: FormDraftsReport) -> None:
    """Product samples without an `hs_code` get one from the scripted `hs_suggest`: the bad
    heading is dropped, the good code is offered with evidence the grader verifies, and the
    workspace's country comes with a tenant record."""
    ids = {s.id for s in WORLD.samples if s.hs_oracle is not None}
    assert ids
    rows = {r.id: r for r in report.results}
    for sid in ids:
        fields = {f.path: f for f in rows[sid].fields}
        assert fields["hs_code"].correct is True, sid
        assert fields["hs_code"].evidence_ok, sid
        assert fields["hs_code"].confidence <= 0.7
        assert fields["hs_country"].correct is True, sid
        assert fields["hs_country"].evidence_ok, sid
        assert {"hs_code", "hs_country"} <= rows[sid].expected_paths


async def test_invalid_cas_is_not_offered(report: FormDraftsReport) -> None:
    bad = [s for s in WORLD.samples if "cas_invalid" in s.tags]
    assert bad
    rows = {r.id: r for r in report.results}
    for s in bad:
        assert "cas_number" not in rows[s.id].offered, s.id
