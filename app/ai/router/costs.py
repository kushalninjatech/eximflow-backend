"""LLM cost arithmetic in Decimal (never floats). Prices are USD per 1M tokens (`tasks.yaml`).

Costs are kept to 8 decimal places (`NUMERIC(18,8)` in `ai_runs`/`llm_calls`, ADR 0015): a
classification call costs fractions of a cent, which NUMERIC(18,4) would round to zero.
"""

from __future__ import annotations

import math
from decimal import ROUND_HALF_EVEN, Decimal

from app.ai.router.config import MILLION, ModelSpec, SpeechModelSpec
from app.clients.llm.base import LLMUsage

COST_QUANTUM = Decimal("0.00000001")
# Conservative characters-per-token for the pre-call estimate (real ratios are ~3-4 for Latin
# scripts, lower for CJK, so the estimate errs high).
CHARS_PER_TOKEN = 2
IMAGE_TOKENS_ESTIMATE = 1600


def quantize_cost(amount: Decimal) -> Decimal:
    return amount.quantize(COST_QUANTUM, rounding=ROUND_HALF_EVEN)


def call_cost(spec: ModelSpec, usage: LLMUsage, *, batch: bool = False) -> Decimal:
    """Cost of one call. A batch call is billed at `batch_price_factor` of every bucket (the
    providers' batch discount stacks with the cache multipliers)."""
    total = (
        spec.input * usage.input_tokens
        + spec.cached_input * usage.cached_input_tokens
        + spec.cache_write * usage.cache_write_tokens
        + spec.output * usage.output_tokens
    ) / MILLION
    if batch:
        if spec.batch_price_factor is None:
            raise ValueError(f"{spec.provider} model has no batch price")
        total *= spec.batch_price_factor
    return quantize_cost(total)


def estimate_max_cost(
    spec: ModelSpec, *, input_chars: int, images: int, max_tokens: int, batch: bool = False
) -> Decimal:
    """Worst case before the call: all input uncached, output at `max_tokens`."""
    input_tokens = math.ceil(input_chars / CHARS_PER_TOKEN) + images * IMAGE_TOKENS_ESTIMATE
    usage = LLMUsage(input_tokens=input_tokens, output_tokens=max_tokens)
    return call_cost(spec, usage, batch=batch)


def speech_cost(spec: SpeechModelSpec, duration_s: Decimal) -> Decimal:
    """Cost of transcribing `duration_s` seconds of audio at the per-minute price."""
    return quantize_cost(spec.per_minute * duration_s / 60)
