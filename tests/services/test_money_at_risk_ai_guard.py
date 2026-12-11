"""Money at risk, AI layer (#671): the model may only reorder and word. Hermetic: the real
`tasks.yaml` and prompts, a fake provider, an in-memory run recorder.

AC2: an unknown key, a repeated key, ranks that are not 1..n, or a sentence with a number that is
not in the input refuse the whole ranking (nothing to store, the refusal logged with its run).
AC3 (unit part): with the `collections` feature off no model is called. The draft guard, the
template drafts (the manual twin) and the always-ask routing of a draft are covered here too."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from structlog.testing import capture_logs

from app.ai.prompts.registry import get_prompt_registry
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import get_router_config
from app.ai.router.recording import InMemoryRecorder
from app.ai.router.router import ModelRouter
from app.ai.schemas.money_at_risk import MoneyAtRiskDraft, MoneyAtRiskRanking
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.fake import FakeLLMProvider
from app.core.ai_features import AIFeature
from app.core.approval_constants import (
    ActionType,
    ApprovalRoute,
    AutomationKey,
    AutonomyLevel,
    RecipientClass,
    RiskFlag,
    RouteReason,
    may_propose,
)
from app.core.autonomy import ActionView, PolicyView, RecipientView, decide_route
from app.core.constants import ActorType
from app.core.copy.money_at_risk_ai import MONEY_AT_RISK_DRAFTS
from app.core.money_at_risk_constants import SuggestedActionCode
from app.core.provenance import ContentProvenance, Provenance
from app.core.tenancy import TenantContext
from app.services.money_at_risk.ai import (
    AI_RANK_MAX,
    DraftFacts,
    MoneyAtRiskModelCalls,
    RankFact,
    check_draft,
    check_ranking,
    numbers_in,
    rank_allowed,
    template_draft,
)
from tests.ai_switches import StubFeatures

TODAY = date(2026, 12, 9)
CTX = TenantContext(tenant_id=uuid.UUID(int=671), actor_type=ActorType.SYSTEM)
CLAIM = "incentive_not_credited:incentive_claim:01890000-0000-7000-8000-000000000671"
INVOICE = "proceeds_deadline:invoice:01890000-0000-7000-8000-000000000672"
FACTS = [
    RankFact(
        key=CLAIM,
        kind="incentive_not_credited",
        amount=Decimal("50000"),
        currency="INR",
        base_amount=Decimal("50000"),
        due_on=None,
        days_left=None,
        ref="RoDTEP · EXP-0377",
    ),
    RankFact(
        key=INVOICE,
        kind="proceeds_deadline",
        amount=Decimal("40000"),
        currency="USD",
        base_amount=Decimal("3364000"),
        due_on=date(2026, 11, 30),
        days_left=-9,
        ref="INV-26-0141",
    ),
]
GOOD = {
    "items": [
        {
            "key": INVOICE,
            "rank": 1,
            "explanation": "INV-26-0141 is 9 days past its 30 Nov 2026 deadline; ask your bank "
            "for an extension now.",
        },
        {
            "key": CLAIM,
            "rank": 2,
            "explanation": "RoDTEP for EXP-0377 is claimed but INR 50,000.00 is not credited yet.",
        },
    ]
}


def router(fake: FakeLLMProvider, off: Iterable[AIFeature] = ()) -> ModelRouter:
    return ModelRouter(
        get_router_config(),
        {"google": fake},
        prompts=get_prompt_registry(),
        recorder=InMemoryRecorder(),
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal(10), requests_per_minute=1000
        ),
        features=StubFeatures(off=off),
    )


def with_items(*items: dict[str, Any]) -> dict[str, Any]:
    return {"items": list(items)}


def item(key: str, rank: int, explanation: str = "Act on it now.") -> dict[str, Any]:
    return {"key": key, "rank": rank, "explanation": explanation}


async def test_a_valid_ranking_is_kept_in_rank_order() -> None:
    fake = FakeLLMProvider(provider_name="google").push("money_at_risk_rank", GOOD)
    outcome = await MoneyAtRiskModelCalls(router(fake)).rank(CTX, "INR", TODAY, FACTS)
    assert outcome.status == "ranked"
    assert outcome.run_id is not None
    assert [(r.key, r.rank) for r in outcome.rows] == [(INVOICE, 1), (CLAIM, 2)]
    # The model saw facts only: our records in a data block, with no keys left out.
    [call] = fake.calls
    assert call.request.task == "money_at_risk_rank"
    assert call.request.model == "gemini-3.5-flash-lite"
    text = str(call.request.messages)
    assert CLAIM in text
    assert "3364000.00" in text
    assert "RoDTEP · EXP-0377" in text


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (with_items(item(INVOICE, 1), item("scrip_expiring:scrip:x", 2)), "unknown_key"),
        (with_items(item(INVOICE, 1), item(INVOICE, 2)), "duplicate_key"),
        (with_items(item(INVOICE, 1), item(CLAIM, 1)), "ranks_not_1_to_n"),
        (with_items(item(INVOICE, 1), item(CLAIM, 3)), "ranks_not_1_to_n"),
        (
            with_items(
                item(INVOICE, 1, "INV-26-0141 risks USD 41,000.00 if not extended."),
                item(CLAIM, 2),
            ),
            "invented_number",
        ),
        (
            with_items(item(INVOICE, 1), item(CLAIM, 2, "Expect it within 14 days.")),
            "invented_number",
        ),
    ],
)
async def test_ac2_unknown_keys_duplicates_and_invented_numbers_are_refused(
    answer: dict[str, Any], reason: str
) -> None:
    fake = FakeLLMProvider(provider_name="google").push("money_at_risk_rank", answer)
    with capture_logs() as logs:
        outcome = await MoneyAtRiskModelCalls(router(fake)).rank(CTX, "INR", TODAY, FACTS)
    assert outcome.status == "refused"
    assert outcome.reason == reason
    assert outcome.rows == []  # nothing is stored: the deterministic order stays
    [refusal] = [e for e in logs if e["event"] == "money_at_risk.rank_refused"]
    assert refusal["reason"] == reason
    assert refusal["run_id"] == str(outcome.run_id)


async def test_a_failed_model_call_ranks_nothing() -> None:
    fake = FakeLLMProvider(provider_name="google").push("money_at_risk_rank", "not json")
    outcome = await MoneyAtRiskModelCalls(router(fake)).rank(CTX, "INR", TODAY, FACTS)
    assert (outcome.status, outcome.rows) == ("failed", [])


async def test_ac3_collections_off_makes_no_model_call() -> None:
    fake = FakeLLMProvider(provider_name="google").push("money_at_risk_rank", GOOD)
    calls = MoneyAtRiskModelCalls(router(fake, off={AIFeature.COLLECTIONS}))
    outcome = await calls.rank(CTX, "INR", TODAY, FACTS)
    assert (outcome.status, outcome.rows, outcome.run_id) == ("ai_off", [], None)
    assert await calls.draft(CTX, draft_facts(), TODAY) is None
    assert fake.calls == []


async def test_fewer_than_two_items_make_no_call() -> None:
    fake = FakeLLMProvider(provider_name="google")
    outcome = await MoneyAtRiskModelCalls(router(fake)).rank(CTX, "INR", TODAY, FACTS[:1])
    assert outcome.status == "skipped"
    assert fake.calls == []
    assert AI_RANK_MAX == 30


def test_numbers_are_read_as_people_write_them() -> None:
    assert numbers_in("INR 3,36,400.00 and USD 40,000 on 2026-11-30, EXP-0377.") == [
        Decimal("336400.00"),
        Decimal("40000"),
        Decimal("2026"),
        Decimal("11"),
        Decimal("30"),
        Decimal("0377"),
    ]


# ---------------------------------------------------------------- drafts


def draft_facts(**kw: Any) -> DraftFacts:
    base: dict[str, Any] = {
        "key": CLAIM,
        "kind": "incentive_not_credited",
        "action": "follow_up_claim",
        "ref": "RoDTEP · EXP-0377",
        "amount": Decimal("50000"),
        "currency": "INR",
        "due_on": date(2027, 3, 31),
        "days_left": 112,
        "party_name": "Shah Customs Brokers",
        "company_name": "Synthetic Exports Pvt Ltd",
    }
    base.update(kw)
    return DraftFacts(**base)


GOOD_DRAFT = MoneyAtRiskDraft(
    subject="RoDTEP credit for EXP-0377",
    body="Dear Shah Customs Brokers,\n\nOur RoDTEP claim for EXP-0377 is filed but INR 50,000.00 "
    "is not credited yet. Could you let us know its status?\n\nKind regards,\n"
    "Synthetic Exports Pvt Ltd",
)


def test_a_draft_naming_the_record_and_amount_is_kept() -> None:
    text, refusal = check_draft(GOOD_DRAFT, draft_facts(), TODAY)
    assert refusal is None
    assert text == (GOOD_DRAFT.subject, GOOD_DRAFT.body)


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ("Claim EXP-0377: INR 50,000.00 will be credited by 15 January.", "invented_number"),
        ("Claim EXP-0377: INR 50,000.00. Pay to IBAN DE89370400440532013000.", "bank_details"),
        ("Claim EXP-0377: INR 50,000.00. Account 123456789012.", "bank_details"),
        ("Our claim of INR 50,000.00 is not credited yet.", "missing_ref_or_amount"),
        ("Our claim EXP-0377 is not credited yet.", "missing_ref_or_amount"),
    ],
)
def test_a_draft_with_invented_numbers_bank_details_or_no_record_is_refused(
    body: str, reason: str
) -> None:
    draft = MoneyAtRiskDraft(subject="RoDTEP claim", body=body)
    assert check_draft(draft, draft_facts(), TODAY) == (None, reason)


async def test_a_refused_ai_draft_falls_back_to_the_template() -> None:
    bad = {"subject": "Claim", "body": "INR 50,000.00 for EXP-0377 arrives in 5 days."}
    fake = FakeLLMProvider(provider_name="google").push("money_at_risk_draft", bad)
    assert await MoneyAtRiskModelCalls(router(fake)).draft(CTX, draft_facts(), TODAY) is None
    ok = FakeLLMProvider(provider_name="google").push(
        "money_at_risk_draft", GOOD_DRAFT.model_dump()
    )
    drafted = await MoneyAtRiskModelCalls(router(ok)).draft(CTX, draft_facts(), TODAY)
    assert drafted is not None
    assert (drafted.subject, drafted.ai_drafted) == (GOOD_DRAFT.subject, True)
    assert drafted.run_id is not None


@pytest.mark.parametrize("code", list(SuggestedActionCode))
def test_every_next_step_has_a_template_naming_the_record_and_amount(
    code: SuggestedActionCode,
) -> None:
    assert set(MONEY_AT_RISK_DRAFTS[code.value]) == {"subject", "body"}
    facts = draft_facts(action=code.value)
    subject, body = template_draft(facts, no_ref="this record", no_date="no date set")
    assert "EXP-0377" in body
    assert "INR 50,000.00" in body
    assert "Synthetic Exports Pvt Ltd" in body
    assert len(subject) <= 150
    assert "agent" not in (subject + body).lower()
    # The template passes the same checks as an AI draft.
    assert check_draft(MoneyAtRiskDraft(subject=subject, body=body), facts, TODAY)[1] is None


# ---------------------------------------------------------------- routing of a draft


def test_collections_may_propose_a_message() -> None:
    assert may_propose(AutomationKey.COLLECTIONS, ActionType.SEND_MESSAGE)


@pytest.mark.parametrize("level", [AutonomyLevel.ACT_THEN_TELL, AutonomyLevel.ASK_IF_UNSURE])
@pytest.mark.parametrize("cls", [RecipientClass.CUSTOMER, RecipientClass.OTHER])
def test_a_drafted_follow_up_always_asks_a_person_even_with_a_policy(
    level: AutonomyLevel, cls: RecipientClass
) -> None:
    action = ActionView(
        AutomationKey.COLLECTIONS,
        ActionType.SEND_MESSAGE,
        "email",
        uuid.uuid4(),
        trigger_provenance=Provenance.DETERMINISTIC,
        content_provenance=ContentProvenance.TEMPLATE,
    )
    policy = PolicyView(AutomationKey.COLLECTIONS, ActionType.SEND_MESSAGE, cls, level)
    decision = decide_route(
        action, policy, Decimal(1), [RiskFlag.CHAT_DRAFT.value], RecipientView(cls)
    )
    assert decision.route is ApprovalRoute.REQUIRE_APPROVAL
    assert decision.reason is RouteReason.RISK_FLAGS


# ---------------------------------------------------------------- control characters (review)


def test_control_characters_are_dropped_from_stored_sentences() -> None:
    """A model returned "\\x83" for a "·" it could not encode, and "\\x02" elsewhere: neither
    reaches a stored sentence or a message; a sentence that is nothing else is refused."""
    answer = MoneyAtRiskRanking.model_validate(
        with_items(
            item(INVOICE, 1, "INV-26-0141\x02 is 9 days late;\nask the bank\x9f now."),
            item(CLAIM, 2, "RoDTEP \x83 EXP-0377 is not credited yet."),
        )
    )
    rows, refusal = check_ranking(answer, FACTS, rank_allowed(TODAY, FACTS))
    assert refusal is None
    assert rows is not None
    assert [r.explanation for r in rows] == [
        "INV-26-0141 is 9 days late; ask the bank now.",
        "RoDTEP EXP-0377 is not credited yet.",
    ]
    only_controls = MoneyAtRiskRanking.model_validate(
        with_items(item(INVOICE, 1, "\x83\x02"), item(CLAIM, 2))
    )
    assert check_ranking(only_controls, FACTS, rank_allowed(TODAY, FACTS)) == (
        None,
        "empty_explanation",
    )


def test_control_characters_are_dropped_from_a_draft_but_lines_stay() -> None:
    draft = MoneyAtRiskDraft(
        subject="RoDTEP\x83 credit for EXP-0377\n",
        body="Dear Shah Customs Brokers,\n\nOur claim EXP-0377\x02 for INR 50,000.00 is not "
        "credited yet.\x00\n\nKind regards,\nSynthetic Exports Pvt Ltd",
    )
    text, refusal = check_draft(draft, draft_facts(), TODAY)
    assert refusal is None
    assert text == (
        "RoDTEP credit for EXP-0377",
        "Dear Shah Customs Brokers,\n\nOur claim EXP-0377 for INR 50,000.00 is not credited "
        "yet.\n\nKind regards,\nSynthetic Exports Pvt Ltd",
    )
