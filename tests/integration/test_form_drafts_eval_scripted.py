"""The "Draft with AI" golden set end to end on real Postgres with the scripted (oracle) model.

The deterministic variant of `evals/suites/form_drafts` that runs in the normal suite: it proves
the pipeline around the model (reader, checks, resolvers, price lookup) meets the gate bars when
the model is right, and that the grader fails when it is not. The live variant
(`evals/suites/form_drafts/test_form_drafts_eval.py`, `-m eval`) measures real models.
"""

from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_ai_router, get_product_index
from app.clients.embeddings.fake import FakeEmbeddings
from app.clients.vectors.fake import FakeVectorStore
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
