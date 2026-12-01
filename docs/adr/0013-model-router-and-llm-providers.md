# 0013 · Model router, LLM providers, budgets

- Status: accepted
- Date: 2026-12-01
- Extends: BUILD_PROMPT §7, ADR 0004

## Context

Every model call needs the same things: a tier and model choice per task, structured output that is
validated, retry and fallback, cost accounting, per-tenant limits, and a record of what ran. Provider
SDKs and model line-ups change often.

## Decision

1. **Port.** `app/clients/llm/base.py` defines `LLMProvider` with `complete_structured(request,
   output_type)` and `stream_text(request)`. There is no tools parameter. Adapters:
   - `anthropic.py`: anthropic 2.15.0, API version 2026-10-21. Uses `output_config.format`
     (json_schema via `anthropic.transform_schema`) and `output_config.effort`, plus an ephemeral
     `cache_control` on the system block.
   - `openai.py`: openai 3.61.0, Responses API, `text.format` json_schema strict. `store=False`, with
     `prompt_cache_key` set to the task.
   - `google.py`: google-genai 3.6.1, `generate_content` with `response_json_schema`.
   - `jev.py`: TypeSafe AI `POST /v1/systemone` over httpx.
   - `fake.py`: scripted per task.

   Validation failures are returned rather than raised, so the router can bill them and retry.
2. **Usage is normalised.** `input_tokens` counts uncached input only. Cache reads and cache writes
   are separate buckets. Cost is `Σ tokens × price / 1e6` in `Decimal`, quantised to 8 places.
3. **Routing config** lives in `app/ai/router/tasks.yaml`. It holds:
   - the model price table, with prices verified on 2026-12-01 against each provider's pricing page
     (unverifiable ones are flagged `price_verified: false`);
   - default candidates per tier;
   - per task: tier, prompt version, output schema, temperature, effort, max tokens, timeout, second
     opinion, cost ceiling, and whether the task may read bank details.

   Defaults use the latest models:

   | Tier | Primary | Fallbacks |
   |---|---|---|
   | decide | `claude-haiku-5-5` | `gemini-3.5-flash-lite`, `gpt-6-luna` |
   | fast | `claude-haiku-5-5` | `gemini-3.8-flash`, `gpt-6.1-terra` |
   | frontier | `claude-opus-5-5` | `gpt-6.2-astra`, `gemini-4-carbon` |
4. **Temperature.** Anthropic API version 2026-10-21 rejects sampling parameters, and OpenAI's
   GPT-6.2 docs say to omit them. Temperature is sent only to models marked
   `supports_temperature: true` (Gemini). Reasoning depth is set with `effort`.
5. **Router algorithm.** The router works in this order:
   1. Check the per-tenant rate limit.
   2. Go through the candidates in order. A candidate is skipped when its provider is not
      configured, its circuit is open, it cannot take images the request needs, or its worst-case
      cost is over the task ceiling.
   3. Before each call, check the tenant's daily budget against the worst-case cost.
   4. Validate the output. If it fails, retry the same model once and pass back the validation
      error. If it fails again, fall back to the next candidate.
   5. Run the optional second opinion, which uses a model from another provider.

   The result is one of three outcomes:
   - `succeeded`;
   - `needs_review`: models answered, but no valid output came back, the second opinion disagreed
     or was missing, the request was refused or rejected, or every candidate was over the ceiling;
   - `deferred`: nothing could be asked because providers were down, the rate limit or budget was
     hit, or the budget store was unreachable. The caller re-queues with `retry_after_s`.

   Model failures never raise to callers. Programming errors do raise: an unknown task, the wrong
   output type, or a recorder failure (the run is marked `failed` first).
6. **Budgets and rate limits.** These use a `BudgetStore` port: Redis in cells, in-memory in tests.
   - Counters are integer units of 1e-8 USD.
   - Spend keys are `ai:spend:<tenant>:<yyyymmdd>`; rate keys are `ai:rate:<tenant>:<minute>`.
   - If the store is unreachable, the guard **fails closed** and the run is deferred. It is never
     sent unmetered.
7. **Circuit breaker.** It is per provider and per process: after 3 consecutive transient failures
   the provider is skipped for 30 s (both values are configurable).
8. **Tracing.** The `LLMTracer` port has a no-op default and a Langfuse adapter (langfuse 5.2.0,
   `start_observation(as_type="generation")`). The trace id is
   `Langfuse.create_trace_id(seed=run_id)` and is stored on `ai_runs` and `llm_calls`. Prompt and
   response bodies reach the tracer only with `LANGFUSE_CAPTURE_CONTENT=true`.
9. **Jev.** Its public API is verified (https://docs.typesafe.ai). Jev answers typed questions
   rather than writing text, so the adapter only accepts output models whose required fields are
   `Literal`/`StrEnum` (mapped to `choice`) or `bool` (mapped to `noul`). Any other model is rejected
   and the router falls back. Jev's `confidence` measures how concentrated its distribution is; we
   still calibrate it ourselves (`app/ai/confidence.py`). Its pricing, error format and request-id
   header are `TODO(verify)`. No shipped task uses Jev yet; the message-intent schema needs evidence
   quotes, which Jev cannot produce.

## Consequences

- Swapping or adding a model is a `tasks.yaml` change.
- Each provider's SDK version is pinned in `uv.lock`, and its adapter documents the API surface it
  was verified against.
- Prices drift. The table records its verification date, and Gemini 3.8 Flash's promotional price
  ends on 2026-12-31.
