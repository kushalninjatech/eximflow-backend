"""AI activity: the pure mapping (task to job, approval to outcome, subject, error code, money) and
the page scan over a fake repository (hermetic; the database paths are in the integration tests)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from app.ai.router.config import get_router_config
from app.core import copy
from app.core.approval_constants import ApprovalStatus
from app.core.desk_constants import DeskKey
from app.core.exceptions import BadRequestError
from app.repositories.ai_run import ApprovalLink, DeskTurnLink
from app.schemas.ai_run_views import AIRunOutcome
from app.services.ai_run_query_service import (
    APPROVAL_OUTCOMES,
    GENERIC_ERROR,
    AIRunFilters,
    AIRunQueryService,
    job_label,
    job_of,
    money_str,
    outcome_of,
    short_error,
    subject_ref_of,
    tasks_of_job,
)

CONFIG = get_router_config()
T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def test_every_task_has_a_summary_label_and_feature_job() -> None:
    for name, spec in CONFIG.tasks.items():
        assert name in copy.AI_RUN_TASK_SUMMARIES, name
        assert spec.feature is not None
        assert job_of(name, None, CONFIG) == spec.feature.value
        assert job_label(spec.feature.value)


def test_desk_runs_take_the_desk_job() -> None:
    assert job_of("desk_plan_sales", "sales", CONFIG) == "sales_desk"
    assert job_label("sales_desk") == "Sales desk"
    assert {k.value for k in DeskKey} == set(copy.AI_RUN_DESK_LABELS)


def test_tasks_of_job_lists_the_features_tasks() -> None:
    assert "document_fields" in tasks_of_job("document_reading", CONFIG)
    assert tasks_of_job("no_such_job", CONFIG) == []


@pytest.mark.parametrize(
    ("approval", "expected"),
    [
        ("pending", AIRunOutcome.WAITING),
        ("approved", AIRunOutcome.APPROVED),
        ("edited_and_approved", AIRunOutcome.EDITED),
        ("rejected", AIRunOutcome.REJECTED),
        ("cancelled", AIRunOutcome.UNDONE),
        ("expired", AIRunOutcome.EXPIRED),
    ],
)
def test_an_approval_decides_the_outcome(approval: str, expected: AIRunOutcome) -> None:
    got = outcome_of(approval_status=approval, wrote_data=True, shadow=True, status="succeeded")
    assert got == expected


def test_every_approval_status_has_an_outcome() -> None:
    assert set(APPROVAL_OUTCOMES) == {s.value for s in ApprovalStatus}


@pytest.mark.parametrize(
    ("wrote", "shadow", "status", "expected"),
    [
        (True, True, "succeeded", AIRunOutcome.WROTE_DATA),
        (False, True, "succeeded", AIRunOutcome.SHADOW),
        (False, False, "failed", AIRunOutcome.FAILED),
        (False, False, "needs_review", AIRunOutcome.NEEDS_REVIEW),
        (False, False, "succeeded", AIRunOutcome.NO_ACTION),
        (False, False, "deferred", AIRunOutcome.NO_ACTION),
    ],
)
def test_without_an_approval(
    wrote: bool, shadow: bool, status: str, expected: AIRunOutcome
) -> None:
    got = outcome_of(approval_status=None, wrote_data=wrote, shadow=shadow, status=status)
    assert got == expected


def test_subject_comes_from_references_then_shipment() -> None:
    sid, other = uuid.uuid4(), uuid.uuid4()
    assert subject_ref_of({"subject_type": "document", "subject_id": str(sid)}, other) == (
        "document",
        sid,
    )
    assert subject_ref_of({"sales_order_id": str(sid)}, other) == ("sales_order", sid)
    assert subject_ref_of({"item_0": "sha256:abc"}, other) == ("shipment", other)
    assert subject_ref_of({"subject_id": "not-a-uuid", "subject_type": "x"}, None) is None
    assert subject_ref_of({}, None) is None


def test_errors_are_short_codes_only() -> None:
    assert short_error(None) is None
    assert short_error("") is None
    assert short_error("provider_unavailable") == "provider_unavailable"
    assert short_error('{"error": {"message": "Invalid x-api-key sk-123"}}') == GENERIC_ERROR
    assert short_error("Anthropic returned 500: boom") == GENERIC_ERROR


def test_money_is_a_decimal_string_or_null() -> None:
    assert money_str(Decimal("0.01230000"), visible=True) == "0.0123"
    assert money_str(Decimal("0E-8"), visible=True) == "0"
    assert money_str(Decimal("12.5"), visible=False) is None


# ---------------------------------------------------------------- page scan over a fake repository


def _run(n: int, *, task: str = "document_fields") -> Any:
    return SimpleNamespace(
        id=uuid.UUID(int=n),
        created_at=T0 - timedelta(minutes=n),
        finished_at=None,
        task=task,
        tier="fast",
        status="succeeded",
        reason=None,
        model="m",
        provider="p",
        prompt_id="p",
        prompt_version="v1",
        input_refs={"item_0": "hash", "mode": "sync"},
        shipment_id=None,
        input_tokens=1,
        cached_input_tokens=0,
        output_tokens=1,
        cost_usd=Decimal("0.5"),
        latency_ms=3,
        attempts=1,
        error=None,
    )


class FakeRepo:
    def __init__(
        self, runs: list[Any], approvals: dict[uuid.UUID, ApprovalLink] | None = None
    ) -> None:
        self.runs = runs
        self.approval_rows = approvals or {}
        self.page_calls = 0

    async def page(
        self, *, tasks: Any, status: Any, subject: Any, after: Any, limit: int
    ) -> list[Any]:
        self.page_calls += 1
        rows = [r for r in self.runs if tasks is None or r.task in tasks]
        if after is not None:
            rows = [r for r in rows if (r.created_at, r.id) < after]
        return sorted(rows, key=lambda r: (r.created_at, r.id), reverse=True)[:limit]

    async def approvals(self, ids: Any, since: Any) -> dict[uuid.UUID, ApprovalLink]:
        return {i: self.approval_rows[i] for i in ids if i in self.approval_rows}

    async def desk_turns(self, ids: Any, since: Any) -> dict[uuid.UUID, DeskTurnLink]:
        return {}

    async def audit_counts(self, ids: Any, since: Any) -> dict[uuid.UUID, int]:
        return {}

    async def shadow_linked(self, ids: Any, since: Any) -> set[uuid.UUID]:
        return set()

    async def record_refs(self, record_type: str, ids: Any) -> dict[uuid.UUID, str]:
        return {}


def _service(repo: FakeRepo, *, costs: bool = True) -> AIRunQueryService:
    return AIRunQueryService(repo, costs_visible=costs)  # type: ignore[arg-type]


async def test_pages_walk_newest_first_without_repeats() -> None:
    service = _service(FakeRepo([_run(n) for n in range(1, 8)]))
    seen: list[uuid.UUID] = []
    cursor = None
    while True:
        page = await service.list_runs(AIRunFilters(), cursor=cursor, limit=3)
        seen += [i.id for i in page.items]
        cursor = page.next_cursor
        if cursor is None:
            break
    assert seen == [uuid.UUID(int=n) for n in range(1, 8)]


async def test_an_exact_last_page_has_no_cursor() -> None:
    service = _service(FakeRepo([_run(n) for n in range(1, 4)]))
    page = await service.list_runs(AIRunFilters(), cursor=None, limit=3)
    assert len(page.items) == 3
    assert page.next_cursor is None


async def test_job_filter_uses_the_feature_of_the_task() -> None:
    runs = [
        _run(1, task="document_fields"),
        _run(2, task="intake_classify"),
        _run(3, task="coa_reading"),
    ]
    page = await _service(FakeRepo(runs)).list_runs(
        AIRunFilters(job="document_reading"), cursor=None, limit=10
    )
    assert [i.task for i in page.items] == ["document_fields", "coa_reading"]
    assert {i.job for i in page.items} == {"document_reading"}
    unknown = await _service(FakeRepo(runs)).list_runs(
        AIRunFilters(job="nope"), cursor=None, limit=10
    )
    assert unknown.items == []


async def test_outcome_filter_scans_past_non_matching_runs() -> None:
    runs = [_run(n) for n in range(1, 31)]
    waiting = {runs[i].id: ApprovalLink(uuid.uuid4(), "pending", None) for i in (4, 17, 25)}
    repo = FakeRepo(runs, waiting)
    page = await _service(repo).list_runs(
        AIRunFilters(outcome=AIRunOutcome.WAITING), cursor=None, limit=2
    )
    assert [i.id for i in page.items] == [runs[4].id, runs[17].id]
    assert page.next_cursor is not None
    rest = await _service(repo).list_runs(
        AIRunFilters(outcome=AIRunOutcome.WAITING), cursor=page.next_cursor, limit=2
    )
    assert [i.id for i in rest.items] == [runs[25].id]
    assert rest.next_cursor is None


async def test_a_foreign_cursor_is_a_bad_request() -> None:
    from app.core.pagination import encode_cursor

    with pytest.raises(BadRequestError):
        await _service(FakeRepo([_run(1)])).list_runs(AIRunFilters(), cursor="junk", limit=2)
    with pytest.raises(BadRequestError):
        await _service(FakeRepo([_run(1)])).list_runs(
            AIRunFilters(), cursor=encode_cursor(("a", "b")), limit=2
        )


async def test_costs_are_null_when_hidden_and_views_carry_no_raw_content() -> None:
    run = _run(1)
    run.error = '{"message": "secret provider body"}'
    run.input_refs = {"item_0": "hash"}
    hidden = await _service(FakeRepo([run]), costs=False).list_runs(
        AIRunFilters(), cursor=None, limit=5
    )
    shown = await _service(FakeRepo([run])).list_runs(AIRunFilters(), cursor=None, limit=5)
    assert hidden.items[0].cost_usd is None
    assert shown.items[0].cost_usd == "0.5"
    dumped = shown.items[0].model_dump_json()
    assert "secret provider body" not in dumped
    assert "input_refs" not in dumped
    assert shown.items[0].error == GENERIC_ERROR
