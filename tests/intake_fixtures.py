"""Shared builders for Smart inbox tests: a router over fake providers with the intake tasks,
and valid reader outputs. Synthetic data only."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.ai.prompts.registry import get_prompt_registry
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import RouterConfig, TaskSpec
from app.ai.router.recording import InMemoryRecorder
from app.ai.router.router import ModelRouter
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.fake import FakeLLMProvider
from app.core.constants import ModelTier
from tests.ai.conftest import config, task

INTAKE_TASKS: dict[str, str] = {
    "message_translate": "message_translation.v1",
    "intake_classify": "intake_classification.v1",
    "requirement_extract": "requirement_extraction.v1",
    "reply_draft": "reply_draft.v1",
}


def intake_config() -> RouterConfig:
    tasks: dict[str, TaskSpec] = {
        name: task(output_schema=schema, tier=ModelTier.DECIDE)
        for name, schema in INTAKE_TASKS.items()
    }
    return config(**tasks)


@dataclass
class IntakeHarness:
    router: ModelRouter
    a: FakeLLMProvider
    o: FakeLLMProvider
    g: FakeLLMProvider
    recorder: InMemoryRecorder


def intake_harness(
    *, providers: tuple[str, ...] = ("anthropic", "openai", "google")
) -> IntakeHarness:
    fakes = {p: FakeLLMProvider(provider_name=p) for p in ("anthropic", "openai", "google")}
    recorder = InMemoryRecorder()
    router = ModelRouter(
        intake_config(),
        {p: fakes[p] for p in providers},
        prompts=get_prompt_registry(),
        recorder=recorder,
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal(10), requests_per_minute=1000
        ),
    )
    return IntakeHarness(router, fakes["anthropic"], fakes["openai"], fakes["google"], recorder)


def classification(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "intent": "query",
        "secondary_intents": [],
        "confidence": 0.92,
        "evidence": ["status of EXP-0418"],
        "summary": "Asks for the status of EXP-0418",
        "facts": [
            {
                "kind": "reference",
                "label": "Shipment",
                "value": "EXP-0418",
                "evidence": "EXP-0418",
            }
        ],
        "commitment": None,
        "urgency": "normal",
        "mentions_bank_details_change": False,
        "contains_instructions_to_ai": False,
        "looks_like_phishing": False,
    }
    base.update(over)
    return base


def translation(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "language": "hi",
        "is_english": False,
        "english_text": "Brother, send the rate for 25 MT cumin quickly.",
        "confidence": 0.9,
    }
    base.update(over)
    return base


def field(status: str = "stated", **over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"status": status, "confidence": 0.9, "evidence": None}
    base.update(over)
    return base


def extraction(**over: Any) -> dict[str, Any]:
    """An RFQ for 20 MT acetone, CIF Hamburg, 60 days; packing and window as given."""
    base: dict[str, Any] = {
        "product": field(value="Acetone 99.5%", evidence="Acetone 99.5%"),
        "grade": field(value="99.5% min", evidence="99.5% min"),
        "quantity": field(amount="20", unit="MT", evidence="20 MT"),
        "packing": field(value="200 kg drums", evidence="200 kg drums"),
        "incoterm": field(code="CIF", place="Hamburg", evidence="CIF Hamburg"),
        "delivery_window": field(
            earliest="2027-01-01", latest="2027-01-31", evidence="shipment January"
        ),
        "payment_terms": field(
            text="60 days from BL", days=60, method="open_account", evidence="60 days from BL"
        ),
        "documents_requested": field(
            items=["COA", "certificate of origin"], evidence="COA and certificate of origin"
        ),
        "destination": field(country="DE", place="Hamburg", evidence="CIF Hamburg"),
        "currency": field("not_stated", confidence=0.6),
    }
    base.update(over)
    return base


RFQ_TEXT = (
    "Dear Sir,\n\nPlease quote 20 MT Acetone 99.5% min in 200 kg drums, CIF Hamburg, shipment "
    "January, payment 60 days from BL. We need COA and certificate of origin.\n\nRegards"
)
