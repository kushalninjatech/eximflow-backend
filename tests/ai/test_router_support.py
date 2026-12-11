"""tasks.yaml, prompt registry, costs, redaction, budget guard and provider health."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.ai.prompts.registry import PromptError, PromptRegistry, get_prompt_registry, parse_prompt
from app.ai.router.budget import BudgetGuard, from_units, to_units
from app.ai.router.config import RouterConfig, TaskSpec, get_router_config, load_router_config
from app.ai.router.costs import call_cost, estimate_max_cost, quantize_cost
from app.ai.router.health import ProviderHealth
from app.ai.router.redaction import redact_text
from app.ai.schemas import (
    OUTPUT_SCHEMAS,
    UnknownOutputSchemaError,
    resolve_output_schema,
    schema_name_of,
)
from app.ai.schemas.intake import IntakeClassification
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.base import LLMUsage
from app.core import clock
from app.core.ai_features import AIFeature
from app.core.constants import ModelTier
from tests.ai.conftest import config, spec, task

T0 = datetime(2026, 12, 1, 23, 59, tzinfo=UTC)

# ---------------------------------------------------------------- tasks.yaml


def test_shipped_tasks_yaml_is_valid() -> None:
    cfg = load_router_config()
    assert {"intake_classify", "purser_chat"} <= set(cfg.tasks)
    assert cfg.candidates("intake_classify")[0] == "claude-haiku-5-5"
    assert cfg.candidates("purser_chat")[0] == "claude-opus-5-5"


def test_every_task_prompt_exists_and_its_schema_resolves() -> None:
    cfg = get_router_config()
    prompts = get_prompt_registry()
    for name, spec_ in cfg.tasks.items():
        prompt = prompts.get(name, spec_.prompt_version)
        assert prompt.output_schema == spec_.output_schema, name
        if spec_.output_schema is not None:
            assert resolve_output_schema(spec_.output_schema) is not None


def test_every_model_price_is_decimal_and_providers_are_known() -> None:
    cfg = get_router_config()
    for model_id, m in cfg.models.items():
        assert m.provider in {"anthropic", "openai", "google", "jev"}, model_id
        for price in (m.input, m.cached_input, m.cache_write, m.output):
            assert isinstance(price, Decimal)
        if m.price_verified:
            assert m.input > 0, model_id
            assert m.output > 0, model_id


def test_anthropic_models_never_take_temperature() -> None:
    cfg = get_router_config()
    assert all(not m.supports_temperature for m in cfg.models.values() if m.provider == "anthropic")


def test_candidates_deduplicate_and_respect_task_overrides() -> None:
    cfg = config(intake_classify=task(primary="o-1", fallbacks=("o-1", "a-1")))
    assert cfg.candidates("intake_classify") == ["o-1", "a-1"]


def test_second_opinion_defaults_to_another_provider() -> None:
    cfg = config(intake_classify=task(second_opinion=True))
    assert cfg.second_opinion_model("intake_classify") == "o-1"
    explicit = config(intake_classify=task(second_opinion=True, second_opinion_model="g-1"))
    assert explicit.second_opinion_model("intake_classify") == "g-1"


def test_config_rejects_unknown_models() -> None:
    with pytest.raises(ValidationError, match="unknown model"):
        config(intake_classify=task(primary="nope"))


def test_config_rejects_second_opinion_without_other_provider() -> None:
    base = config()
    with pytest.raises(ValidationError, match="second-opinion"):
        RouterConfig(
            models={"a-1": spec("anthropic")},
            tiers={
                t: base.tiers[t].model_copy(update={"primary": "a-1", "fallbacks": ()})
                for t in base.tiers
            },
            tasks={"intake_classify": task(second_opinion=True)},
        )


def test_structured_task_needs_schema_and_chat_task_cannot_have_one() -> None:
    with pytest.raises(ValidationError, match="output_schema"):
        task(output_schema=None)
    with pytest.raises(ValidationError, match="chat tasks"):
        TaskSpec(
            tier=ModelTier.FRONTIER,
            feature=AIFeature.PURSER,
            mode="chat",
            prompt_version="v1",
            output_schema="x",
            max_tokens=10,
            timeout_s=1,
            cost_ceiling_usd=Decimal(1),
        )


def test_unknown_task_lookup_raises_key_error() -> None:
    with pytest.raises(KeyError, match="unknown AI task"):
        config().task("missing")


# ---------------------------------------------------------------- prompts and schemas


def test_prompt_registry_loads_versions_and_hashes() -> None:
    reg = get_prompt_registry()
    prompt = reg.get("intake_classify", "v1")
    assert prompt.output_schema == "intake_classification.v1"
    assert len(prompt.content_hash) == 64
    assert reg.versions("intake_classify") == ["v1"]
    assert {p.task for p in reg.all()} >= {"intake_classify", "purser_chat"}
    assert "---" not in prompt.body.splitlines()[0]


def test_prompt_render_fills_trusted_placeholders_and_requires_all() -> None:
    prompt = get_prompt_registry().get("purser_chat", "v1")
    assert prompt.placeholders == {"company_name"}
    assert "Meridian Exports" in prompt.render({"company_name": "Meridian Exports"})
    with pytest.raises(PromptError, match="missing variables"):
        prompt.render()


def test_prompt_hash_changes_with_content() -> None:
    text = "---\ntask: t\nversion: v1\noutput_schema: null\ndescription: d\n---\nHello\n"
    a = parse_prompt(text, task="t", version="v1")
    b = parse_prompt(text.replace("Hello", "Hello!"), task="t", version="v1")
    assert a.content_hash != b.content_hash


@pytest.mark.parametrize(
    ("text", "match"),
    [
        ("no front matter", "missing YAML front matter"),
        ("---\ntask: t\nversion: v1\n---\nbody", "front matter needs"),
        (
            "---\ntask: other\nversion: v1\noutput_schema: null\ndescription: d\n---\nb",
            "names other",
        ),
    ],
)
def test_bad_prompt_files_are_rejected(text: str, match: str) -> None:
    with pytest.raises(PromptError, match=match):
        parse_prompt(text, task="t", version="v1")


def test_registry_from_custom_directory(tmp_path: Path) -> None:
    (tmp_path / "t").mkdir()
    (tmp_path / "t" / "v2.md").write_text(
        "---\ntask: t\nversion: v2\noutput_schema: intake_classification.v1\ndescription: d\n---\nX\n"
    )
    reg = PromptRegistry(tmp_path)
    assert reg.get("t", "v2").body == "X\n"
    with pytest.raises(PromptError, match="no prompt"):
        reg.get("t", "v1")


def test_output_schema_registry() -> None:
    assert resolve_output_schema("intake_classification.v1") is IntakeClassification
    assert schema_name_of(IntakeClassification) == "intake_classification.v1"
    assert schema_name_of(LLMUsage) is None
    with pytest.raises(UnknownOutputSchemaError):
        resolve_output_schema("nope")
    for model in OUTPUT_SCHEMAS.values():
        assert model.model_config.get("extra") == "forbid"


# ---------------------------------------------------------------- costs


@pytest.mark.parametrize(
    ("usage", "expected"),
    [
        (LLMUsage(), Decimal("0")),
        (LLMUsage(input_tokens=1), Decimal("0.00000100")),
        (LLMUsage(output_tokens=1_000_000), Decimal("5.00000000")),
        (
            LLMUsage(cached_input_tokens=1_000_000, cache_write_tokens=1_000_000),
            Decimal("1.35000000"),
        ),
        (LLMUsage(input_tokens=3, output_tokens=7), Decimal("0.00003800")),
    ],
)
def test_call_cost_is_exact_decimal(usage: LLMUsage, expected: Decimal) -> None:
    assert call_cost(spec("x"), usage) == expected


def test_cost_is_rounded_half_even_to_eight_places() -> None:
    assert quantize_cost(Decimal("0.000000005")) == Decimal("0E-8")
    assert quantize_cost(Decimal("0.000000015")) == Decimal("0.00000002")


def test_estimate_is_worst_case() -> None:
    est = estimate_max_cost(spec("x"), input_chars=2000, images=1, max_tokens=100)
    # (1000 + 1600) input tokens at 1.00, 100 output at 5.00
    assert est == Decimal("0.00310000")


def test_usage_adds() -> None:
    total = LLMUsage(input_tokens=1, output_tokens=2) + LLMUsage(
        cached_input_tokens=3, cache_write_tokens=4
    )
    assert total == LLMUsage(
        input_tokens=1, cached_input_tokens=3, cache_write_tokens=4, output_tokens=2
    )


# ---------------------------------------------------------------- redaction


@pytest.mark.parametrize(
    "text",
    [
        "IBAN: DE89 3704 0044 0532 0130 00",
        "iban GB82WEST12345698765432 please",
        "Pay to A/C No. 004512345678 at our bank",
        "Account number: 1234-5678-9012",
        "Beneficiary account 9988776655443322",
        "Kontonummer 0532013000",
        "número de cuenta 0049 1500 0512 3456 7892",
        "Card 4111 1111 1111 1111 exp 12/29",
    ],
)
def test_bank_and_card_numbers_are_redacted(text: str) -> None:
    result = redact_text(text)
    assert result.redacted
    assert "REDACTED" in result.text


@pytest.mark.parametrize(
    "text",
    [
        "Invoice INV-2026-00123 for 500 kg",
        "HS code 0909.31, container MSCU1234565",
        "SWIFT DEUTDEFF, call +91 22 1234 5678",
        "Order quantity 1200000 units",  # a number with no account word
        "Ref DE00 1234 5678 9012 3456 78",  # IBAN-shaped but bad checksum
    ],
)
def test_ordinary_trade_numbers_are_kept(text: str) -> None:
    result = redact_text(text)
    assert not result.redacted
    assert result.text == text


def test_ibans_with_valid_checksum_still_redacted_and_bad_ones_not() -> None:
    for good in ("GB82 WEST 1234 5698 7654 32", "DE89 3704 0044 0532 0130 00"):
        assert redact_text(f"pay {good} now").redacted
    assert not redact_text("pay GB82 WEST 1234 5698 7654 33 now").redacted


def test_untrusted_data_delimiter_lines_are_never_redacted() -> None:
    import secrets

    from app.ai.readers.base import CLOSE_TAG, OPEN_TAG

    # IBAN-valid-looking ids are rare, so force the worst case too: an id that IS a valid IBAN.
    ids = [secrets.token_hex(8) for _ in range(1000)] + ["GB82WEST12345698765432"]
    for nonce in ids:
        start = f'{OPEN_TAG} id={nonce} source="doc:x" kind="image">>>'
        end = f"{CLOSE_TAG} id={nonce}>>>"
        text = f"{start}\nbody DE89 3704 0044 0532 0130 00\n{end}"
        out = redact_text(text).text
        lines = out.split("\n")
        assert lines[0] == start
        assert lines[2] == end
        assert "[IBAN REDACTED]" in lines[1]


def test_redaction_counts_each_kind() -> None:
    result = redact_text("IBAN DE89370400440532013000; acct 12345678; card 4111111111111111")
    assert result.counts == {"iban": 1, "account_number": 1, "card_number": 1}


# ---------------------------------------------------------------- budget guard


def test_money_units_round_trip_exactly() -> None:
    for amount in (Decimal("0"), Decimal("0.00000001"), Decimal("12.34567891"), Decimal("25")):
        assert from_units(to_units(amount)) == amount


async def test_budget_accumulates_per_tenant_and_day() -> None:
    store = MemoryBudgetStore()
    guard = BudgetGuard(store, daily_budget_usd=Decimal("1"), requests_per_minute=10)
    t1, t2 = uuid.uuid4(), uuid.uuid4()
    with clock.frozen_at(T0):
        await guard.record_spend(t1, Decimal("0.4"))
        await guard.record_spend(t1, Decimal("0.35"))
        assert await guard.spent_today(t1) == Decimal("0.75")
        assert await guard.spent_today(t2) == Decimal("0")
        assert await guard.can_spend(t1, Decimal("0.25"))
        assert not await guard.can_spend(t1, Decimal("0.25000001"))
        assert await guard.record_spend(t1, Decimal("0")) == Decimal("0.75")
        clock.advance(timedelta(minutes=2))  # next UTC day
        assert await guard.spent_today(t1) == Decimal("0")


async def test_budget_policy_can_vary_by_tenant() -> None:
    rich, poor = uuid.uuid4(), uuid.uuid4()
    guard = BudgetGuard(
        MemoryBudgetStore(),
        daily_budget_usd=lambda t: Decimal("100") if t == rich else Decimal("0.01"),
        requests_per_minute=10,
    )
    assert await guard.can_spend(rich, Decimal("50"))
    assert not await guard.can_spend(poor, Decimal("50"))


async def test_rate_limit_counts_per_minute() -> None:
    guard = BudgetGuard(MemoryBudgetStore(), daily_budget_usd=Decimal(1), requests_per_minute=2)
    t = uuid.uuid4()
    with clock.frozen_at(T0):
        assert [await guard.acquire_rate(t) for _ in range(3)] == [True, True, False]
        clock.advance(timedelta(seconds=60))
        assert await guard.acquire_rate(t)


# ---------------------------------------------------------------- provider health


def test_circuit_breaker_opens_and_half_opens() -> None:
    health = ProviderHealth(failure_threshold=2, open_s=10)
    with clock.frozen_at(T0):
        health.record_failure("p")
        assert health.available("p")
        assert health.retry_after_s("p") is None
        health.record_failure("p")
        assert not health.available("p")
        assert health.retry_after_s("p") == pytest.approx(10)
        clock.advance(timedelta(seconds=10))
        assert health.available("p")
        health.record_success("p")
        assert health.retry_after_s("p") is None


# A UUIDv7 whose last two groups form a Luhn-valid 16-digit run ("8060-123456789015"): before the
# fix, the card pattern redacted part of it and Purser could not cite the record (intermittent,
# about one id in ten).
CARD_LIKE_ID = "01a23059-5b1c-75f3-8060-123456789015"


@pytest.mark.parametrize(
    "text",
    [
        CARD_LIKE_ID,
        f'{{"records":[{{"type":"approval","id":"{CARD_LIKE_ID}"}}]}}',
        f"see [[approval:{CARD_LIKE_ID}]].",
        "01937000-0000-7000-8000-000000000377",
        "de89a000-1234-4567-8901-234567890123",
    ],
)
def test_record_ids_are_never_redacted(text: str) -> None:
    result = redact_text(text)
    assert result.text == text
    assert not result.redacted


def test_a_card_next_to_a_record_id_is_still_redacted() -> None:
    result = redact_text(f"{CARD_LIKE_ID} paid with 4111 1111 1111 1111")
    assert result.text == f"{CARD_LIKE_ID} paid with [CARD NUMBER REDACTED]"
    assert result.counts == {"card_number": 1}
