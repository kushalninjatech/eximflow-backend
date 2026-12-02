"""Choosing among candidates (ADR 0211): deterministic first, and a selector may only choose ids
it was offered (the action-selector pattern)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.ai.desks.base import CaseRef
from app.ai.desks.candidates import CandidateType, OpenItem, submit_command, wait
from app.ai.desks.selection import (
    ModelDeskSelector,
    SelectionError,
    SelectionRequest,
    check_selection,
    default_selection,
    needs_model,
    ordered_items,
    selector_input,
)
from app.ai.desks.snapshot import RecordVersion, Snapshot, fact
from app.ai.router.recording import InMemoryRecorder
from app.ai.schemas.desk_selection import DeskSelection, SelectedCandidate
from app.clients.llm.base import ProviderUnavailableError
from app.clients.llm.fake import FakeLLMProvider
from app.core.ai_features import AIFeature
from app.core.desk_constants import DeskKey, Provenance, SelectionReason
from app.core.tenancy import TenantContext
from tests.ai_switches import StubFeatures
from tests.desk_support import PROBE_TASK, ProbeDesk, choose, choose_ids, probe_router

NOW = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
SHIPMENT = uuid.UUID("01890000-0000-7000-8000-000000000001")


def item(key: str, *, priority: int = 100, deadline: datetime | None = None) -> OpenItem:
    return OpenItem(key=key, title=key.title(), priority=priority, deadline=deadline)


def cmd(i: OpenItem, n: int, *, priority: int = 100) -> CandidateType:
    return submit_command(
        i,
        command="shipment.task_add",
        args={"shipment_id": str(SHIPMENT), "task": {"title": f"{i.key} {n}"}},
        label=f"Option {n} for {i.key}",
        priority=priority,
    )


def picked(selection: DeskSelection) -> list[str]:
    return [s.candidate_id for s in selection.selected]


# ---------------------------------------------------------------- deterministic first


def test_no_model_when_no_item_has_a_choice() -> None:
    a, b = item("a"), item("b")
    assert not needs_model([cmd(a, 1), cmd(b, 1)])
    assert not needs_model([])
    assert needs_model([cmd(a, 1), cmd(a, 2)])


def test_default_order_takes_each_items_first_candidate() -> None:
    late = item("late", priority=50)
    soon = item("soon", priority=50, deadline=NOW + timedelta(hours=2))
    urgent = item("urgent", priority=10)
    empty = item("empty")
    c_late = cmd(late, 1)
    c_soon_b, c_soon_a = cmd(soon, 2, priority=20), cmd(soon, 1, priority=5)
    c_urgent = cmd(urgent, 1)
    selection = default_selection(
        [late, soon, urgent, empty], [c_late, c_soon_b, c_soon_a, c_urgent]
    )
    assert picked(selection) == [c_urgent.id, c_soon_a.id, c_late.id]
    assert {s.reason_code for s in selection.selected} == {SelectionReason.DEFAULT_ORDER}
    assert [i.key for i in ordered_items([late, soon, urgent])] == ["urgent", "soon", "late"]


# ---------------------------------------------------------------- checking a selection


def choice(cid: str, defer: datetime | None = None) -> SelectedCandidate:
    return SelectedCandidate(candidate_id=cid, defer_until=defer, reason_code=SelectionReason.OTHER)


def test_a_valid_selection_runs_in_item_order() -> None:
    a, b = item("a", priority=20), item("b", priority=10)
    ca, cb = cmd(a, 1), cmd(b, 1)
    chosen = check_selection(
        DeskSelection(selected=[choice(ca.id), choice(cb.id)]), [a, b], [ca, cb], now=NOW
    )
    assert [c.candidate.id for c in chosen] == [cb.id, ca.id]


@pytest.mark.parametrize(
    ("ids", "code"),
    [
        (["invented:submit_command:000000000000"], "unknown_candidate"),
        (["A1", "A1"], "duplicate_choice"),
        (["A1", "A2"], "two_for_one_item"),
    ],
)
def test_unusable_selections_are_refused(ids: list[str], code: str) -> None:
    a = item("a")
    c1, c2 = cmd(a, 1), cmd(a, 2)
    names = {"A1": c1.id, "A2": c2.id}
    selection = DeskSelection(selected=[choice(names.get(i, i)) for i in ids])
    with pytest.raises(SelectionError) as caught:
        check_selection(selection, [a], [c1, c2], now=NOW)
    assert caught.value.code == code


def test_deferral_past_the_deadline_is_refused_and_a_past_one_means_now() -> None:
    a = item("a", deadline=NOW + timedelta(hours=4))
    c = cmd(a, 1)
    with pytest.raises(SelectionError) as caught:
        check_selection(
            DeskSelection(selected=[choice(c.id, NOW + timedelta(hours=5))]), [a], [c], now=NOW
        )
    assert caught.value.code == "deferred_past_deadline"
    ok = check_selection(
        DeskSelection(selected=[choice(c.id, NOW + timedelta(hours=3))]), [a], [c], now=NOW
    )
    assert ok[0].defer_until == NOW + timedelta(hours=3)
    past = check_selection(
        DeskSelection(selected=[choice(c.id, NOW - timedelta(hours=1))]), [a], [c], now=NOW
    )
    assert past[0].defer_until is None
    free = item("free")
    cf = cmd(free, 1)
    later = check_selection(
        DeskSelection(selected=[choice(cf.id, NOW + timedelta(days=30))]), [free], [cf], now=NOW
    )
    assert later[0].defer_until == NOW + timedelta(days=30)


@st.composite
def plans(draw: st.DrawFn) -> tuple[list[OpenItem], list[CandidateType]]:
    n_items = draw(st.integers(min_value=0, max_value=6))
    items = [item(f"i{n}", priority=draw(st.integers(0, 3))) for n in range(n_items)]
    candidates: list[CandidateType] = []
    for i in items:
        for n in range(draw(st.integers(min_value=0, max_value=3))):
            candidates.append(cmd(i, n, priority=draw(st.integers(0, 3))))
    return items, candidates


@given(plans())
def test_property_default_selection_is_always_valid_and_one_per_item(
    plan: tuple[list[OpenItem], list[CandidateType]],
) -> None:
    items, candidates = plan
    chosen = check_selection(default_selection(items, candidates), items, candidates, now=NOW)
    with_candidates = {c.item_key for c in candidates}
    assert {c.candidate.item_key for c in chosen} == with_candidates
    assert len(chosen) == len(with_candidates)


@given(plans(), st.text(min_size=1, max_size=40))
def test_property_an_id_not_offered_is_never_executed(
    plan: tuple[list[OpenItem], list[CandidateType]], invented: str
) -> None:
    items, candidates = plan
    if invented in {c.id for c in candidates}:
        return
    with pytest.raises(SelectionError):
        check_selection(DeskSelection(selected=[choice(invented)]), items, candidates, now=NOW)


# ---------------------------------------------------------------- the model selector


def request(desk: ProbeDesk) -> SelectionRequest:
    a = item("a")
    snapshot = Snapshot(
        desk=DeskKey.LOGISTICS,
        subject_type="shipment",
        subject_id=SHIPMENT,
        taken_at=NOW,
        facts={"desk.tasks_added": fact(0, Provenance.DETERMINISTIC)},
        versions=(RecordVersion(subject_type="shipment", subject_id=SHIPMENT, version=2),),
    )
    return SelectionRequest(
        desk=desk,
        case=CaseRef(uuid.uuid4(), uuid.uuid4(), DeskKey.LOGISTICS, "shipment", SHIPMENT),
        turn_id=uuid.uuid4(),
        snapshot=snapshot,
        items=[a],
        candidates=[cmd(a, 1), cmd(a, 2), wait(a, reason="later", label="Wait for it")],
        now=NOW,
    )


def test_selector_input_has_our_data_only() -> None:
    text = selector_input(request(ProbeDesk()))
    assert '"candidates"' in text
    assert '"open_items"' in text
    assert "Option 1 for a" in text
    assert "shipment.task_add" not in text  # commands and arguments stay with the runtime


async def test_model_selector_returns_the_choice(tenant_a: TenantContext) -> None:
    fake = FakeLLMProvider(provider_name="anthropic").push(PROBE_TASK, choose("Option 2"))
    recorder = InMemoryRecorder()
    selector = ModelDeskSelector(probe_router(fake, recorder))
    req = request(ProbeDesk())
    result = await selector.select(tenant_a, req)
    assert result.status == "ok"
    assert result.selection is not None
    assert picked(result.selection) == [req.candidates[1].id]
    assert result.ai_run_id is not None
    assert result.cost_usd > 0
    assert len(fake.calls) == 1
    call = fake.calls[0].request
    assert "Logistics desk" in call.system  # trusted prompt variables only
    assert call.messages[-1].text == selector_input(req)
    assert selector.ceiling_usd(ProbeDesk()) == Decimal("0.05")


async def test_model_selector_needs_review_when_the_output_is_unusable(
    tenant_a: TenantContext,
) -> None:
    fake = FakeLLMProvider(provider_name="anthropic").push(PROBE_TASK, "not json", "still not json")
    result = await ModelDeskSelector(probe_router(fake, InMemoryRecorder())).select(
        tenant_a, request(ProbeDesk())
    )
    assert result.status == "needs_review"
    assert result.selection is None
    assert result.reason == "no_valid_output"


async def test_model_selector_defers_when_providers_are_down(tenant_a: TenantContext) -> None:
    fake = FakeLLMProvider(provider_name="anthropic").push(
        PROBE_TASK, ProviderUnavailableError("anthropic", "a-1", "down")
    )
    result = await ModelDeskSelector(probe_router(fake, InMemoryRecorder())).select(
        tenant_a, request(ProbeDesk())
    )
    assert result.status == "deferred"
    assert result.retry_after_s is not None


async def test_model_selector_is_refused_when_the_desk_is_switched_off(
    tenant_a: TenantContext,
) -> None:
    fake = FakeLLMProvider(provider_name="anthropic").push(PROBE_TASK, choose_ids([]))
    router = probe_router(
        fake, InMemoryRecorder(), features=StubFeatures(off={AIFeature.LIVE_TRACKING})
    )
    result = await ModelDeskSelector(router).select(tenant_a, request(ProbeDesk()))
    assert result.status == "disabled"
    assert fake.calls == []


def test_no_ceiling_without_a_selector_task() -> None:
    fake = FakeLLMProvider(provider_name="anthropic")
    desk = ProbeDesk()
    desk.selector_task = "desk_plan_missing"
    assert ModelDeskSelector(probe_router(fake, InMemoryRecorder())).ceiling_usd(desk) is None
