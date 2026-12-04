"""Batch mode (ADR 0013 amendment, AG1.5): `submit_batch` / `collect_batch` on fake providers.

AI on: one `ai_runs` row per item with `input_refs.mode = "batch"`, finished once with the batch
price. AI off: `AIFeatureDisabledError` before any row or provider call.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.ai.router.batch import MAX_BATCH_ITEMS, BatchInput, BatchTicket
from app.ai.router.router import Reason, RunContext
from app.ai.schemas.intake import IntakeClassification
from app.clients.llm.base import (
    LLMMessage,
    LLMUsage,
    ProviderRefusalError,
    ProviderRejectedError,
    ProviderUnavailableError,
)
from app.clients.llm.fake import FakeReply
from app.core import clock
from app.core.ai_features import AIFeature
from app.core.constants import AIRunStatus, LLMCallPurpose, LLMCallStatus, ModelTier, RunMode
from app.core.exceptions import AIFeatureDisabledError
from app.core.tenancy import TenantContext
from app.schemas.ai_run import AIRunRead
from tests.ai.conftest import VALID_INTENT
from tests.ai.router_ext_support import ExtHarness, batch_task, ext_config, make_ext
from tests.ai_switches import StubFeatures

META = RunContext(workflow="shadow", node="judge", input_refs={"job": "nightly-1"})
USAGE = LLMUsage(input_tokens=1000, cached_input_tokens=400, output_tokens=200)
# a-1: input 1.00, cached 0.10, output 5.00 per 1M -> 0.001 + 0.00004 + 0.001 = 0.00204; half:
BATCH_COST = Decimal("0.00102000")


def items(n: int = 3) -> list[BatchInput]:
    return [
        BatchInput(
            key=f"item-{i}",
            messages=[
                LLMMessage.user(f"Message {i}: please quote cumin, IBAN DE89370400440532013000")
            ],
            input_refs={"message": f"m-{i}"},
        )
        for i in range(n)
    ]


def reply(**kw: Any) -> FakeReply:
    return FakeReply(output=VALID_INTENT, usage=USAGE, **kw)


async def submit(h: ExtHarness, ctx: TenantContext, n: int = 3, **kw: Any) -> BatchTicket:
    return await h.router.submit_batch(
        ctx, "intent_batch", items=items(n), output_type=IntakeClassification, meta=META, **kw
    )


async def collect(h: ExtHarness, ctx: TenantContext, ticket: BatchTicket) -> Any:
    return await h.router.collect_batch(ctx, ticket, output_type=IntakeClassification)


# ================================================================ AI on


async def test_batch_results_become_ai_runs_rows_with_mode_batch_and_batch_costs(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path)
    h.a.push("intent_batch", reply(), reply(), reply())
    ticket = await submit(h, tenant_a)

    assert ticket.status == "submitted"
    assert (ticket.provider, ticket.model, ticket.purpose) == ("anthropic", "a-1", "primary")
    assert ticket.batch_id == "fakebatch_1"
    # One running row per item, marked batch, before anything is collected.
    assert len(h.recorder.runs) == 3
    assert h.recorder.finished == {}
    for _, create in h.recorder.runs.values():
        assert create.input_refs["mode"] == "batch"
        assert create.input_refs["batch_ref"] == str(ticket.batch_ref)
        assert create.input_refs["job"] == "nightly-1"
        assert create.tier is ModelTier.DECIDE
    assert {c.input_refs["message"] for _, c in h.recorder.runs.values()} == {"m-0", "m-1", "m-2"}
    assert h.calls() == []  # llm_calls rows come with the results

    collection = await collect(h, tenant_a, ticket)

    assert collection.done
    assert set(collection.results) == {"item-0", "item-1", "item-2"}
    for result in collection.results.values():
        assert result.ok
        assert result.output == IntakeClassification.model_validate(VALID_INTENT)
        assert result.cost_usd == BATCH_COST
        assert result.usage == USAGE
    for finish in h.recorder.finished.values():
        assert finish.status is AIRunStatus.SUCCEEDED
        assert finish.cost_usd == BATCH_COST
        assert (finish.model, finish.provider, finish.attempts) == ("a-1", "anthropic", 1)
        assert finish.output is not None
        assert finish.output["intent"] == "rfq"
    calls = h.calls()
    assert len(calls) == 3
    for call in calls:
        assert call.status is LLMCallStatus.OK
        assert call.purpose is LLMCallPurpose.PRIMARY
        assert call.cost_usd == BATCH_COST
        assert call.attempt == 1
        assert call.provider_request_id is not None
        assert call.provider_request_id.startswith("fakebatch_1/msg_")
    assert {c.ai_run_id for c in calls} == {ref.id for ref in h.recorder.runs}
    # The tenant's daily spend counts the batch price.
    assert await h.budget.spent_today(tenant_a.tenant_id) == BATCH_COST * 3


async def test_read_model_reports_the_batch_mode(tmp_path: Path, tenant_a: TenantContext) -> None:
    h = make_ext(tmp_path)
    h.a.push("intent_batch", reply())
    ticket = await submit(h, tenant_a, 1)
    _, create = next(iter(h.recorder.runs.values()))
    read = AIRunRead.model_validate(
        {
            **create.model_dump(),
            "tier": str(create.tier),
            "finished_at": None,
            "status": "running",
            "reason": None,
            "model": None,
            "provider": None,
            "output": None,
            "attempts": 0,
            "error": None,
        }
    )
    assert read.mode is RunMode.BATCH
    assert ticket.items[0].custom_id == ticket.items[0].run_id.hex


async def test_items_reach_the_provider_redacted_with_the_tasks_prompt(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path)
    h.a.push("intent_batch", reply(), reply())
    ticket = await submit(h, tenant_a, 2)
    requests = [c.request for c in h.a.calls]
    assert all(c.batch_id == ticket.batch_id for c in h.a.calls)
    assert all("DE89370400440532013000" not in r.messages[0].text for r in requests)
    assert all(r.system.startswith("Classify inbound messages in bulk.") for r in requests)
    assert ticket.items[0].redactions == {"iban": 1}


async def test_collect_before_the_batch_ends_writes_nothing(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path)
    h.a.batch_polls_before_end = 2
    h.a.push("intent_batch", reply())
    ticket = await submit(h, tenant_a, 1)
    for _ in range(2):
        pending = await collect(h, tenant_a, ticket)
        assert not pending.done
        assert pending.reason == Reason.BATCH_IN_PROGRESS
        assert pending.retry_after_s
        assert h.recorder.finished == {}
        assert h.calls() == []
    assert (await collect(h, tenant_a, ticket)).done


async def test_collecting_twice_records_each_result_once(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path)
    h.a.push("intent_batch", reply(), reply())
    ticket = await submit(h, tenant_a, 2)
    first = await collect(h, tenant_a, ticket)
    second = await collect(h, tenant_a, ticket)  # e.g. a redelivered task
    assert len(h.calls()) == 2
    assert await h.budget.spent_today(tenant_a.tenant_id) == BATCH_COST * 2
    assert {k: r.output for k, r in second.results.items()} == {
        k: r.output for k, r in first.results.items()
    }


async def test_ticket_round_trips_through_json(tmp_path: Path, tenant_a: TenantContext) -> None:
    h = make_ext(tmp_path)
    h.a.push("intent_batch", reply())
    ticket = await submit(h, tenant_a, 1)
    stored = BatchTicket.model_validate_json(ticket.model_dump_json())
    assert stored == ticket
    assert (await collect(h, tenant_a, stored)).results["item-0"].ok


async def test_item_outcomes_map_to_run_statuses(tmp_path: Path, tenant_a: TenantContext) -> None:
    h = make_ext(tmp_path)
    refusal = ProviderRefusalError("anthropic", "a-1", "refusal", USAGE)
    h.a.push(
        "intent_batch",
        reply(),
        FakeReply(output='{"intent": "launch"}', usage=USAGE),
        FakeReply(error=refusal),
        FakeReply(error=ProviderRejectedError("anthropic", "a-1", "invalid_request_error")),
        FakeReply(error=ProviderUnavailableError("anthropic", "a-1", "overloaded_error")),
        FakeReply(batch_outcome="expired"),
        FakeReply(batch_outcome="canceled"),
    )
    ticket = await submit(h, tenant_a, 7)
    results = (await collect(h, tenant_a, ticket)).results
    got = {k: (r.status, r.reason) for k, r in results.items()}
    assert got == {
        "item-0": (AIRunStatus.SUCCEEDED, None),
        "item-1": (AIRunStatus.NEEDS_REVIEW, Reason.NO_VALID_OUTPUT),
        "item-2": (AIRunStatus.NEEDS_REVIEW, Reason.NO_VALID_OUTPUT),
        "item-3": (AIRunStatus.NEEDS_REVIEW, Reason.NO_VALID_OUTPUT),
        "item-4": (AIRunStatus.DEFERRED, Reason.PROVIDERS_UNAVAILABLE),
        "item-5": (AIRunStatus.DEFERRED, Reason.BATCH_EXPIRED),
        "item-6": (AIRunStatus.DEFERRED, Reason.BATCH_CANCELED),
    }
    statuses = {c.ai_run_id: c.status for c in h.calls()}
    by_key = {k: statuses[r.run.id] for k, r in results.items()}
    assert by_key == {
        "item-0": LLMCallStatus.OK,
        "item-1": LLMCallStatus.INVALID_OUTPUT,
        "item-2": LLMCallStatus.REFUSED,
        "item-3": LLMCallStatus.REJECTED,
        "item-4": LLMCallStatus.UNAVAILABLE,
        "item-5": LLMCallStatus.UNAVAILABLE,
        "item-6": LLMCallStatus.UNAVAILABLE,
    }
    # Billed: the answered items (valid, invalid, refused); never-run items cost nothing.
    costs = {k: r.cost_usd for k, r in results.items()}
    assert costs["item-0"] == costs["item-1"] == costs["item-2"] == BATCH_COST
    assert costs["item-5"] == costs["item-6"] == Decimal(0)
    assert results["item-5"].retry_after_s


async def test_unreported_items_take_the_batchs_missing_outcome(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path)
    h.a.push("intent_batch", reply(), reply())
    ticket = await submit(h, tenant_a, 2)
    assert ticket.batch_id is not None
    h.a.batches[ticket.batch_id] = h.a.batches[ticket.batch_id][:1]  # provider reports one
    results = (await collect(h, tenant_a, ticket)).results
    assert results["item-0"].ok
    assert (results["item-1"].status, results["item-1"].reason) == (
        AIRunStatus.DEFERRED,
        Reason.BATCH_EXPIRED,
    )


async def test_results_the_provider_lost_defer_every_item(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path)
    h.a.push("intent_batch", reply(), reply())
    ticket = await submit(h, tenant_a, 2)
    assert ticket.batch_id is not None
    del h.a.batches[ticket.batch_id]  # e.g. collected after the 29-day retention
    collection = await collect(h, tenant_a, ticket)
    assert collection.done
    assert {r.reason for r in collection.results.values()} == {Reason.BATCH_RESULTS_UNAVAILABLE}
    assert {r.status for r in collection.results.values()} == {AIRunStatus.DEFERRED}
    assert {c.status for c in h.calls()} == {LLMCallStatus.REJECTED}


async def test_a_failing_poll_is_retried_later_and_writes_nothing(
    tmp_path: Path, tenant_a: TenantContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = make_ext(tmp_path)
    h.a.push("intent_batch", reply())
    ticket = await submit(h, tenant_a, 1)

    async def down(*args: Any, **kwargs: Any) -> Any:
        raise ProviderUnavailableError("anthropic", "a-1", "503")

    monkeypatch.setattr(h.a, "collect_batch", down)
    pending = await collect(h, tenant_a, ticket)
    assert not pending.done
    assert pending.reason == Reason.PROVIDERS_UNAVAILABLE
    assert h.recorder.finished == {}


async def test_collect_with_the_provider_unconfigured_waits(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path)
    h.a.push("intent_batch", reply())
    ticket = await submit(h, tenant_a, 1)
    h.router._providers = {}  # the key was removed from this process
    pending = await collect(h, tenant_a, ticket)
    assert (pending.done, pending.reason) == (False, "not_configured")


async def test_a_failed_submission_falls_back_to_the_next_batch_capable_model(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path)
    h.a.fail_next_batch(ProviderUnavailableError("anthropic", "a-1", "529 overloaded"))
    h.o.push("intent_batch", reply(), reply())
    ticket = await submit(h, tenant_a, 2)
    assert (ticket.status, ticket.model, ticket.purpose) == ("submitted", "o-1", "fallback")
    assert [(a.model, a.status) for a in ticket.attempts] == [("a-1", LLMCallStatus.UNAVAILABLE)]
    # One failed llm_calls row per item for the failed submission, counted once for health.
    failed = h.calls()
    assert [c.status for c in failed] == [LLMCallStatus.UNAVAILABLE] * 2
    assert h.health.available("anthropic")
    results = (await collect(h, tenant_a, ticket)).results
    assert all(r.ok for r in results.values())
    second = [c for c in h.calls() if c.status is LLMCallStatus.OK]
    assert {c.attempt for c in second} == {2}
    assert {c.purpose for c in second} == {LLMCallPurpose.FALLBACK}
    assert {f.attempts for f in h.recorder.finished.values()} == {2}


async def test_models_without_batch_support_are_skipped(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    cfg = ext_config(intent_batch=batch_task(primary="g-1", fallbacks=("o-1",)))
    h = make_ext(tmp_path, cfg)
    h.o.push("intent_batch", reply())
    ticket = await submit(h, tenant_a, 1)
    assert ticket.model == "o-1"
    assert (ticket.attempts[0].model, ticket.attempts[0].detail) == (
        "g-1",
        Reason.NO_BATCH_SUPPORT,
    )
    assert h.g.calls == []


async def test_batch_respects_the_cells_regions(tmp_path: Path, tenant_a: TenantContext) -> None:
    h = make_ext(tmp_path, regions=("eu",))
    h.o.push("intent_batch", reply())
    ticket = await submit(h, tenant_a, 1)
    assert ticket.model == "o-1"
    assert ticket.attempts[0].detail == Reason.REGION_NOT_ALLOWED


async def test_batch_with_no_admitted_model_needs_review_and_sends_nothing(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path, regions=("jp",))
    ticket = await submit(h, tenant_a, 2)
    assert ticket.status == "needs_review"
    assert ticket.reason == Reason.REGION_NOT_ALLOWED
    assert h.provider_calls() == 0
    assert {f.status for f in h.recorder.finished.values()} == {AIRunStatus.NEEDS_REVIEW}
    with pytest.raises(ValueError, match="nothing to collect"):
        await collect(h, tenant_a, ticket)


async def test_batch_judge_excludes_the_generators_family(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path)
    h.o.push("judge_batch", reply())
    with pytest.raises(ValueError, match="same-family judge is refused"):
        await h.router.submit_batch(
            tenant_a,
            "judge_batch",
            items=items(1),
            output_type=IntakeClassification,
            meta=META,
            feature=AIFeature.SMART_INBOX,
        )
    ticket = await h.router.submit_batch(
        tenant_a,
        "judge_batch",
        items=items(1),
        output_type=IntakeClassification,
        meta=META,
        feature=AIFeature.SMART_INBOX,
        exclude_family="anthropic",
    )
    assert ticket.model == "o-1"
    assert ticket.attempts[0].detail == Reason.SAME_FAMILY
    assert ticket.feature is AIFeature.SMART_INBOX


async def test_unavailable_providers_defer_the_whole_batch(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path, providers=("anthropic",))
    h.a.fail_next_batch(ProviderUnavailableError("anthropic", "a-1", "503"))
    ticket = await submit(h, tenant_a, 2)
    assert ticket.status == "deferred"
    assert ticket.reason == Reason.PROVIDERS_UNAVAILABLE
    assert ticket.retry_after_s
    assert {f.status for f in h.recorder.finished.values()} == {AIRunStatus.DEFERRED}


async def test_rejected_submissions_need_review(tmp_path: Path, tenant_a: TenantContext) -> None:
    h = make_ext(tmp_path, providers=("anthropic",))
    h.a.fail_next_batch(ProviderRejectedError("anthropic", "a-1", "400 too large"))
    ticket = await submit(h, tenant_a, 1)
    assert (ticket.status, ticket.reason) == ("needs_review", Reason.NO_VALID_OUTPUT)


async def test_the_whole_batch_must_fit_the_daily_budget(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path, daily_budget=Decimal("0.004"))
    ticket = await submit(h, tenant_a, 3)
    assert (ticket.status, ticket.reason) == ("deferred", Reason.BUDGET_EXHAUSTED)
    assert h.provider_calls() == 0


async def test_one_submission_counts_once_against_the_rate_limit(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path, rpm=1)
    h.a.push("intent_batch", *(reply() for _ in range(5)))
    assert (await submit(h, tenant_a, 5)).status == "submitted"
    limited = await submit(h, tenant_a, 1)
    assert (limited.status, limited.reason) == ("deferred", Reason.RATE_LIMITED)


async def test_per_item_cost_ceiling_uses_the_batch_price(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    # max_tokens 1000 at $5/M output is $0.005 at full price, $0.0025 in batch.
    cfg = ext_config(intent_batch=batch_task(cost_ceiling_usd=Decimal("0.004")))
    h = make_ext(tmp_path, cfg)
    h.a.push("intent_batch", reply())
    assert (await submit(h, tenant_a, 1)).status == "submitted"


async def test_latency_is_the_time_from_submission_to_collection(
    tmp_path: Path, tenant_a: TenantContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = make_ext(tmp_path)
    h.a.push("intent_batch", reply())
    ticket = await submit(h, tenant_a, 1)
    later = ticket.submitted_at + timedelta(hours=3)
    monkeypatch.setattr(clock, "now", lambda: later)
    result = (await collect(h, tenant_a, ticket)).results["item-0"]
    assert result.latency_ms == 3 * 3600 * 1000
    weeks = ticket.submitted_at + timedelta(days=28)
    monkeypatch.setattr(clock, "now", lambda: weeks)
    h2 = make_ext(tmp_path)
    h2.a.push("intent_batch", reply())
    ticket2 = await submit(h2, tenant_a, 1)
    monkeypatch.setattr(clock, "now", lambda: ticket2.submitted_at + timedelta(days=30))
    assert (await collect(h2, tenant_a, ticket2)).results["item-0"].latency_ms == 2_000_000_000


# ================================================================ refusals of bad calls


async def test_batch_calls_are_checked(tmp_path: Path, tenant_a: TenantContext) -> None:
    h = make_ext(tmp_path)
    with pytest.raises(ValueError, match="not a batch task"):
        await h.router.submit_batch(
            tenant_a, "intake_classify", items=items(1), output_type=IntakeClassification, meta=META
        )
    with pytest.raises(ValueError, match="at least one item"):
        await submit(h, tenant_a, 0)
    with pytest.raises(ValueError, match="unique"):
        await h.router.submit_batch(
            tenant_a,
            "intent_batch",
            items=[*items(1), *items(1)],
            output_type=IntakeClassification,
            meta=META,
        )
    with pytest.raises(ValueError, match="at most"):
        await submit(h, tenant_a, MAX_BATCH_ITEMS + 1)
    from app.ai.schemas.intake import ReplyDraft

    with pytest.raises(TypeError, match=r"produces intake_classification\.v1"):
        await h.router.submit_batch(
            tenant_a, "intent_batch", items=items(1), output_type=ReplyDraft, meta=META
        )
    assert h.recorder.runs == {}


# ================================================================ AI off


async def test_ai_off_batch_raises_before_any_provider_call_or_row(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path, features=StubFeatures(off={AIFeature.SMART_INBOX}))
    h.a.push("intent_batch", reply())
    with pytest.raises(AIFeatureDisabledError) as caught:
        await submit(h, tenant_a, 2)
    assert caught.value.details is not None
    assert caught.value.details["code"] == "ai_feature_disabled"
    assert h.provider_calls() == 0
    assert h.a.batches == {}
    assert h.recorder.runs == {}
    assert h.calls() == []


async def test_ai_off_shared_batch_task_raises_for_the_callers_feature(
    tmp_path: Path, tenant_a: TenantContext
) -> None:
    h = make_ext(tmp_path, features=StubFeatures(off={AIFeature.DOCUMENT_READING}))
    with pytest.raises(AIFeatureDisabledError):
        await h.router.submit_batch(
            tenant_a,
            "judge_batch",
            items=items(1),
            output_type=IntakeClassification,
            meta=META,
            feature=AIFeature.DOCUMENT_READING,
            exclude_family="anthropic",
        )
    assert h.provider_calls() == 0
    assert h.recorder.runs == {}


async def test_a_router_error_after_the_rows_marks_them_failed(
    tmp_path: Path, tenant_a: TenantContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = make_ext(tmp_path)

    async def boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("bug")

    monkeypatch.setattr(h.router, "_submit", boom)
    with pytest.raises(RuntimeError):
        await submit(h, tenant_a, 2)
    assert {f.status for f in h.recorder.finished.values()} == {AIRunStatus.FAILED}
