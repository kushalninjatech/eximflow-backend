"""Router extensions in `tasks.yaml` and `RouterConfig` (ADR 0013 amendment, AG1.5): the Fable 5.2
price entry, batch prices, families, regions, speech models and the new task modes."""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.ai.router.config import (
    GLOBAL_REGION,
    ModelSpec,
    RouterConfig,
    SpeechModelSpec,
    get_router_config,
)
from app.ai.router.costs import call_cost, estimate_max_cost, speech_cost
from app.clients.llm.base import LLMUsage
from app.core.ai_features import AIFeature
from app.core.config import Settings
from app.core.constants import ModelTier
from tests.ai.conftest import config, spec, task
from tests.ai.router_ext_support import batch_task, ext_config, transcribe_task

# ---------------------------------------------------------------- shipped price table


def test_fable_5_2_price_entry_matches_the_verified_pricing_page() -> None:
    fable = get_router_config().models["claude-fable-5-2"]
    assert fable.provider == "anthropic"
    assert (fable.input, fable.cache_write, fable.cached_input, fable.output) == (
        Decimal("8.00"),
        Decimal("10.00"),
        Decimal("0.20"),
        Decimal("40.00"),
    )
    assert fable.price_verified
    assert fable.batch_price_factor == Decimal("0.5")
    assert not fable.supports_temperature


def test_fable_5_2_is_on_no_default_path() -> None:
    cfg = get_router_config()
    for tier in cfg.tiers.values():
        assert "claude-fable-5-2" not in (tier.primary, *tier.fallbacks)
    for name in cfg.tasks:
        assert "claude-fable-5-2" not in cfg.candidates(name), name


def test_sonnet_5_5_cache_reads_are_the_verified_0_05x_price() -> None:
    sonnet = get_router_config().models["claude-sonnet-5-5"]
    assert sonnet.cached_input == Decimal("0.10")
    assert sonnet.cached_input == sonnet.input * Decimal("0.05")


@pytest.mark.parametrize(
    ("model", "batch_input", "batch_output"),
    [
        # Verified 2026-12-02 against the providers' batch price tables.
        ("claude-opus-5-5", "2.00", "10.00"),
        ("claude-sonnet-5-5", "1.00", "5.00"),
        ("claude-haiku-5-5", "0.05", "0.25"),
        ("claude-fable-5-2", "4.00", "20.00"),
        ("gpt-6.2-astra", "4.00", "20.00"),
        ("gpt-6.1-terra", "0.50", "2.50"),
        ("gpt-6-luna", "0.05", "0.25"),
    ],
)
def test_batch_prices_are_half_the_standard_ones(
    model: str, batch_input: str, batch_output: str
) -> None:
    m = get_router_config().models[model]
    million_in = call_cost(m, LLMUsage(input_tokens=1_000_000), batch=True)
    million_out = call_cost(m, LLMUsage(output_tokens=1_000_000), batch=True)
    assert (million_in, million_out) == (Decimal(batch_input), Decimal(batch_output))


def test_gemini_and_jev_models_cannot_be_batched_until_an_adapter_exists() -> None:
    cfg = get_router_config()
    for model_id, m in cfg.models.items():
        if m.provider in ("google", "jev"):
            assert m.batch_price_factor is None, model_id


def test_every_shipped_model_is_global_until_an_in_region_endpoint_is_wired() -> None:
    cfg = get_router_config()
    assert all(m.allowed_regions == (GLOBAL_REGION,) for m in cfg.models.values())
    assert cfg.speech_models == {}  # owner decision 3: no speech vendor yet


# ---------------------------------------------------------------- costs


def test_batch_cost_halves_every_bucket_including_cache() -> None:
    m = spec("anthropic", batch_price_factor=Decimal("0.5"))
    usage = LLMUsage(
        input_tokens=1000, cached_input_tokens=2000, cache_write_tokens=500, output_tokens=300
    )
    assert call_cost(m, usage, batch=True) == call_cost(m, usage) / 2


def test_batch_cost_of_a_model_without_batch_prices_is_a_programming_error() -> None:
    with pytest.raises(ValueError, match="no batch price"):
        call_cost(spec("google"), LLMUsage(input_tokens=1), batch=True)


def test_batch_worst_case_estimate_uses_the_batch_price() -> None:
    m = spec("anthropic", batch_price_factor=Decimal("0.5"))
    full = estimate_max_cost(m, input_chars=4000, images=0, max_tokens=1000)
    half = estimate_max_cost(m, input_chars=4000, images=0, max_tokens=1000, batch=True)
    assert half == full / 2


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [("60", "0.00600000"), ("30", "0.00300000"), ("0.1", "0.00001000"), ("0", "0E-8")],
)
def test_speech_cost_is_per_minute(seconds: str, expected: str) -> None:
    stt = SpeechModelSpec(provider="x", per_minute=Decimal("0.006"))
    assert speech_cost(stt, Decimal(seconds)) == Decimal(expected)


# ---------------------------------------------------------------- families


def test_family_defaults_to_the_provider_and_can_be_set() -> None:
    assert spec("anthropic").model_family == "anthropic"
    hosted = spec("bedrock", family="anthropic")
    assert hosted.model_family == "anthropic"


def test_family_of_covers_llm_and_speech_models() -> None:
    cfg = ext_config()
    assert cfg.family_of("o-1") == "openai"
    assert cfg.family_of("stt-1") == "speechco"
    with pytest.raises(KeyError):
        cfg.family_of("nope")


def test_second_opinion_comes_from_another_family_than_the_answer() -> None:
    cfg = config(intake_classify=task(second_opinion=True))
    assert cfg.second_opinion_model("intake_classify") == "o-1"
    # The fallback (openai) answered: the second opinion must not be openai again.
    assert cfg.second_opinion_model("intake_classify", after="o-1") == "a-1"


def test_explicit_second_opinion_model_of_the_answers_family_is_not_used() -> None:
    cfg = config(intake_classify=task(second_opinion=True, second_opinion_model="o-1"))
    assert cfg.second_opinion_model("intake_classify") == "o-1"
    assert cfg.second_opinion_model("intake_classify", after="o-1") == "a-1"


def test_exclude_family_task_needs_candidates_from_two_families() -> None:
    with pytest.raises(ValidationError, match="two families"):
        config(
            intake_classify=task(exclude_family=True, primary="a-1", fallbacks=()),
        )


def test_config_rejects_an_unknown_second_opinion_model() -> None:
    with pytest.raises(ValidationError, match="unknown model"):
        config(intake_classify=task(second_opinion=True, second_opinion_model="zz"))


# ---------------------------------------------------------------- features


def test_a_task_names_its_feature_or_takes_the_callers() -> None:
    assert task(feature=None, feature_from_caller=True).feature is None
    with pytest.raises(ValidationError, match="names its feature"):
        task(feature=None)
    with pytest.raises(ValidationError, match="names its feature"):
        task(feature=AIFeature.SMART_INBOX, feature_from_caller=True)


def test_only_structured_and_batch_tasks_take_the_callers_feature() -> None:
    with pytest.raises(ValidationError, match="caller's feature"):
        transcribe_task(feature=None, feature_from_caller=True)


# ---------------------------------------------------------------- modes


def test_batch_task_needs_a_batch_capable_candidate() -> None:
    with pytest.raises(ValidationError, match="supports batch mode"):
        ext_config(intent_batch=batch_task(primary="g-1", fallbacks=()))


def test_batch_and_transcribe_tasks_have_no_second_opinion() -> None:
    with pytest.raises(ValidationError, match="no second opinion"):
        batch_task(second_opinion=True)
    with pytest.raises(ValidationError, match="no second opinion"):
        transcribe_task(second_opinion=True)


def test_transcribe_task_names_speech_models_and_no_tier() -> None:
    assert transcribe_task().primary == "stt-1"
    with pytest.raises(ValidationError, match="primary speech model"):
        transcribe_task(tier=ModelTier.FAST)
    with pytest.raises(ValidationError, match="primary speech model"):
        transcribe_task(primary=None)
    with pytest.raises(ValueError, match="no token limit"):
        _ = transcribe_task().token_limit


def test_model_tasks_need_a_tier_and_max_tokens() -> None:
    with pytest.raises(ValidationError, match="need a tier"):
        task(tier=None)
    with pytest.raises(ValidationError, match="need max_tokens"):
        task(max_tokens=None)


def test_transcribe_candidates_must_be_speech_models_and_others_llm_models() -> None:
    with pytest.raises(ValidationError, match="unknown model 'a-1'"):
        ext_config(note_transcribe=transcribe_task(primary="a-1", fallbacks=()))
    with pytest.raises(ValidationError, match="unknown model 'stt-1'"):
        ext_config(intake_classify=task(primary="stt-1"))


def test_model_ids_are_unique_across_llm_and_speech_tables() -> None:
    base = ext_config()
    with pytest.raises(ValidationError, match="used twice"):
        RouterConfig(
            models=dict(base.models),
            speech_models={"a-1": SpeechModelSpec(provider="x", per_minute=Decimal(0))},
            tiers=dict(base.tiers),
            tasks={"intake_classify": task()},
        )


def test_transcribe_candidates_are_primary_then_fallbacks() -> None:
    assert ext_config().candidates("note_transcribe") == ["stt-1", "stt-2"]


# ---------------------------------------------------------------- regions


@pytest.mark.parametrize("bad", ["EU", "e", "eu_1", "-eu", ""])
def test_model_regions_are_validated(bad: str) -> None:
    with pytest.raises(ValidationError):
        ModelSpec(
            provider="x",
            input=Decimal(0),
            cached_input=Decimal(0),
            cache_write=Decimal(0),
            output=Decimal(0),
            allowed_regions=(bad,),
        )


def test_cell_regions_setting_parses_json_and_dedupes() -> None:
    s = Settings(ai_allowed_regions=["eu", "global", "eu"])
    assert s.ai_allowed_regions == ["eu", "global"]
    assert Settings().ai_allowed_regions == []


def test_cell_regions_setting_reads_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_ALLOWED_REGIONS", '["in"]')
    assert Settings().ai_allowed_regions == ["in"]


def test_cell_regions_setting_rejects_a_malformed_region() -> None:
    with pytest.raises(ValidationError, match="AI_ALLOWED_REGIONS"):
        Settings(ai_allowed_regions=["Europe"])
