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

## Amendment 1 (2026-12-02): router extensions for the agentic layer (AG1.5 `router-ext`)

Implements N20 of `docs/plans/AI-agentic.md` and ADR 0210 §12. No migration. Everything below
keeps the rules above: model failures never raise, every provider call writes an `llm_calls` row
under its `ai_runs` row, requests carry no tools, and a task whose AI switch is off raises
`AIFeatureDisabledError` before any row or provider call (ADR 0080).

1. **Model table** (`tasks.yaml`, re-checked 2026-12-02 against
   https://platform.claude.com/docs/en/about-claude/pricing and
   https://developers.openai.com/api/docs/pricing).
   - `claude-fable-5-2`: $8 input, $10 5-minute cache write, $0.20 cache read (0.025x), $40
     output, batch half price. It is on no tier and no task (ADR 0210 §12) and is not available
     under zero data retention (a "Covered Model"), which matters for owner decision 10.
   - Correction: Sonnet 5.5 cache reads are $0.10 (0.05x), not $0.20.
   - New per-model fields: `family` (default: the provider), `allowed_regions` (default
     `[global]`), `batch_price_factor` (set only where our adapter can batch).
2. **Model families.** A judge or second opinion must come from another family than the model
   whose output it checks (ADR 0210 §12; a precaution against self-preference bias).
   - `run(..., exclude_family=...)` (and `submit_batch`) skips candidates of that family
     (`same_family`). A task marked `exclude_family: true` refuses a call that does not name
     the generator's family (`ValueError`, before any row), so a same-family judge cannot be
     configured by omission; such a task must list candidates from at least two families.
   - The built-in second opinion now excludes the family of the model that actually answered.
     Before, a fallback's answer could be "second-opinioned" by the same model.
3. **The caller's feature** (`feature_from_caller: true`). A shared structured or batch task such
   as `shadow_judge` has no switch of its own: every call names the feature it serves
   (`feature=`), the router checks that feature's switch, and refuses a call without one. A task
   with a fixed feature refuses a different one.
4. **Data residency per cell.** `AI_ALLOWED_REGIONS` (JSON list, e.g. `["in"]`) lists where the
   cell lets providers process data; a model is admitted only when one of its `allowed_regions`
   is listed. `global` means "the provider routes it anywhere" and is admitted only when listed.
   Empty = no restriction (local development); the cell Terraform requires the variable.
   - A skipped candidate is recorded as `region_not_allowed` in the result's attempts and in the
     `ai_candidate_skipped` log line. When no candidate is admitted the run ends `needs_review`
     with that reason (never `deferred`: waiting does not change residency) and nothing is sent.
   - Region, family, cost ceiling and missing batch support are *permanent* skips: when every
     candidate is skipped for one of them the run needs review (`no_eligible_model` for a mix).
   - Verified: Anthropic offers `inference_geo` `us`/`global` only (US at 1.1x); OpenAI offers
     US/EU data-residency projects for some models (10% uplift). None is wired, so every shipped
     model is `global`, and an IN or EU cell that does not list `global` has no LLM until an
     in-region entry (its own model id, endpoint and price) is added.
5. **Selectors** (`app/ai/router/selector.py`). `narrow_choices(Schema, {"path.to.id": ids})`
   builds, per call, a subclass of the registered schema whose id field is a `Literal` of exactly
   the offered ids (cached per schema and id set). `run` accepts it for the task (checked with
   `schema_root`). Providers' strict JSON modes receive an `enum`; Pydantic rejects any other
   id, so an invented id ends `needs_review` after the retry and fallbacks, with nothing executed.
6. **Batch mode** (`mode: batch`; `submit_batch` / `collect_batch`; ports
   `LLMProvider.submit_batch` / `collect_batch`).
   - Submission writes one `ai_runs` row per item (`input_refs.mode = "batch"`, `batch_ref`), then
     sends the items to the first admitted candidate with a `batch_price_factor` as one provider
     batch (one tenant, one model). The rate limit counts the submission once; the worst case of
     the whole batch at batch price must fit the tenant's daily budget; each item must fit the
     task ceiling. A failed submission writes a failed `llm_calls` row per item and counts once
     against the provider's circuit; the next candidate is tried.
   - The returned `BatchTicket` is JSON (ids only) for the caller to keep. `collect_batch` polls;
     while the batch runs nothing is written. Once it has ended each run is finished with
     `finish_run_if_running` (an atomic `UPDATE ... WHERE status = 'running'`, new on the
     recorder port) and only the collector that finished it writes the `llm_calls` row and the
     spend, so a redelivered collect never double-counts. Costs are `Σ tokens × price ×
     batch_price_factor`; latency is submission to collection.
   - Item outcomes: valid output → `succeeded`; invalid output or refusal (billed) or a rejected
     request → `needs_review` (no in-batch validation retry); transient errors, expiry
     (`batch_expired`) and cancellation (`batch_canceled`) → `deferred`, not billed; results the
     provider no longer has → `deferred` (`batch_results_unavailable`).
   - Collecting does not check the switch: the models already ran and were paid for; callers
     re-check the switch before acting on outputs. Our own cap is 5,000 items per submission.
   - Verified 2026-12-02: Anthropic Message Batches (anthropic 2.15.0; 100,000 requests / 256 MB,
     24 h, results kept 29 days, not ZDR-eligible; batch discount stacks with cache multipliers)
     and the OpenAI Batch API over `/v1/responses` (openai 3.61.0; 50,000 requests / 200 MB,
     `completion_window="24h"`; our input files expire after 2 days and outputs after 7).
     Because batches are retained by the provider (29 days at Anthropic), batch mode is an
     explicit per-task opt-in in `tasks.yaml`. `TODO(verify)`: `store: false` inside OpenAI batch
     bodies; the error code of requests in a cancelled OpenAI batch (`batch_cancelled` assumed);
     Gemini batch mode (no adapter yet, so Gemini candidates of batch tasks are skipped as
     `no_batch_support`, e.g. `shadow_judge`'s primary until then).
7. **Transcribe mode** (`mode: transcribe`; `ModelRouter.transcribe`; port
   `app/clients/speech/{base,fake,factory}.py`).
   - Speech models live in a separate `speech_models` table priced `per_minute`; transcribe tasks
     name a primary speech model and no tier (`ai_runs.tier = "speech"`). Candidates go through
     the same switch, region, circuit, ceiling and budget checks (ceiling and budget use the
     caller's duration; the provider's billed duration is recorded).
   - The run stores the audio's SHA-256 and `input_refs.mode = "transcribe"`; `ai_runs.output`
     keeps only metadata (language, duration, segment and character counts). The transcript is
     returned as `transcript.v1` to the caller, which stores it (`voice_transcripts`, AG3).
   - No vendor adapter: the provider is owner decision 3 (ADR 0210 §14). `SPEECH_PROVIDER_MODE`
     is `live` (no provider yet, so transcription defers and the person types the note) or
     `fake` (development/test only). The `voice_transcribe` task is added with its feature
     `voice_notes` by AG3's wave base migration.
8. **Reading the mode.** `AIRunRead.mode` derives `sync | batch | transcribe` from
   `input_refs.mode` (no column; a dedicated column can come with a later wave base migration).

Consequences: new batch or judge tasks are `tasks.yaml` changes (`mode: batch`,
`feature_from_caller`, `exclude_family`); a cell's residency is one setting; and any task can be
proven to call nothing with its feature off, for batch and transcribe as for the rest.

## Amendment 2 (2026-12-08): the cheapest model that passes the gate, frontier on escalation (#615)

Owner decision, 2026-12-08: models are getting cheaper, so default to a low-cost model (Gemini
Flash-Lite and its peers) and use a frontier model only when it is needed.

1. **Policy.** Each structured task runs on the cheapest model that passes its eval gate; a
   frontier model is used only on escalation. A new low-cost route lands together with its gate
   evidence: recorded answers graded offline, or a real-model nightly record.
2. **`escalation` block** on a structured task in `tasks.yaml`: `tier` (the tier tried once),
   `cost_ceiling_usd` (that run's own ceiling), `min_confidence`, `max_weak` and `required`.
   Loading refuses it on a non-structured task, an unknown tier, a tier that shares a model with
   the task's own candidates, an `output_schema` outside `form_draft.v1`, `document_reading.v1`
   and `hs_suggestions.v1`, and together with `second_opinion`.
3. **When it escalates.** After the low-cost run ends: `schema_failure` (no valid output after the
   validation retry), `empty_output` (no value answered), `low_confidence` (more than `max_weak`
   keys are weak: required but absent, or answered below `min_confidence`), or `unavailable`
   (every low-cost candidate down or blocked). It does not escalate on `rate_limited`,
   `budget_exhausted` or `budget_store_unavailable`: waiting fixes those, a dearer model does not.
   Low-cost fallbacks are for availability only: once one candidate has answered (valid, invalid or
   refused) the others are not tried. There is at most one escalation per `run` call and the
   escalation run never escalates. The escalation output is returned when it is valid; else the
   low-cost output when it was valid; else the escalation result. `cost_usd`, `usage`,
   `latency_ms` and `attempts` of the returned result cover both runs. The worst case of one
   escalated call is the low-cost ceiling plus the escalation ceiling (`hs_suggest`: 0.05 + 0.30 =
   0.35 USD); each run is separately checked against its own ceiling and the tenant's daily budget.
4. **The floor** is the model's own confidence, a fixed number per task. The router has no tenant
   database, and ADR 0048's per-tenant, per-field-type auto-accept thresholds still decide
   acceptance downstream, unchanged. Callers may pass `required` keys (`Reader.read(...,
   required=)`); nobody does yet, callers adopt it when replay data shows what to require.
5. **Recording.** Two `ai_runs` rows, no migration: the low-cost row (`tier=fast`) ends with
   `reason=escalated:<reason>` only when it succeeded (a valid but weak or empty answer); a
   `deferred` or `needs_review` low-cost row keeps its own reason (`providers_unavailable`,
   `no_valid_output`, ...) and is linked only from the escalation row. The escalation row (`tier=frontier`) carries
   `input_refs.escalated_from` (the low-cost run id) and `input_refs.escalation_reason`. Metric
   `eximflow.ai.escalations` (`{run}`, attributes `task`, `reason`) counts one per escalation run.
6. **Tasks moved** (tier `fast`, `gemini-3.5-flash-lite`, then `gpt-6-luna`, then
   `claude-haiku-5-5`; ceiling old -> new; the escalation keeps the old frontier ceiling):
   `hs_suggest` 0.30 -> 0.05 (escalate below 0.6, any weak, `suggestion` required), and since
   #625 `form_draft_vision` 1.00 -> 0.15 (escalate below 0.7 or more than 2 weak, escalation
   ceiling 1.00). `document_fields_vision` is **not switched yet** (decided: 2.00 -> 0.20, 0.7 /
   2 weak); it waits for its own gate evidence. History: the first live recording of
   `form_draft_vision` (#615) was rejected by Google (HTTP 400, "the specified schema produces a
   constraint that has too many states for serving"): Gemini compiles the response schema into a
   state machine, and array counts (`maxItems` repeats the item schema per position), long enums,
   numeric bounds and `anyOf` branches all add states. #625 fixed it in the Google adapter only:
   it sends a structure-only schema (`decoding_json_schema`: objects, `required`, `items`,
   `$defs`/`$ref`, types, descriptions, enums of at most 16 values plus null; longer ones become a
   description hint) and every dropped bound is still validated client-side by the Pydantic
   model, so an over-long answer fails validation and takes the retry and escalation path.
   Re-recorded on the 60 synthetic scans: 60/60 answered, high-confidence precision 1.0,
   evidence found 1.0, 0 prices or accounts from the source, about USD 0.22 for all 60 scans.
   Left alone: `document_fields_second_opinion` (it must stay cross-vendor, `gpt-6.2-astra`), `purser_planner` and `purser_chat` (tool use, Claude only), and every other
   task.
7. **Gates.** `form_draft_vision`: the recorded gate in `evals/suites/low_cost/` (60 synthetic
   scans, answers recorded from the primary, graded offline against the `form_drafts` bars of
   `evals/gates.yaml`; a model, prompt or sample change fails the replay test until re-recorded).
   `evals/` is outside `testpaths`, so the normal suite runs the replay through
   `tests/evals/test_low_cost_replay.py`: it was skipped while `form_draft_vision` had no
   `escalation` block; since the switch (#625) it fails unless a recording matching today's
   model, prompt and samples meets the bars (a missing recording fails, it is not skipped).
   `hs_suggest`: gated by #97 (`hs_suggestions`, `top3_accuracy >= 0.9`) before its caller ships;
   its switch is inert until then. `document_fields_vision`: the `document_reading` nightly (#63);
   its values are never auto-accepted without calibrated tenant thresholds.
   <!-- --- #683 template sample evals -->
   `template_from_sample` (#683): `template_draft.v1` is an escalation schema (escalate below
   0.6 confidence, when #662's checks would drop more than 20 % of the mapped items, or when no
   block survives); the low-cost route (`gemini-3.5-flash-lite`, ceiling 0.10, frontier escalation
   2.00) is ready but **not switched**: it waits for a recording that passes the
   `template_sample` gate (ADR 0712, "Eval gate and routing").
   <!-- --- end #683 -->
8. **Later.** A self-hosted or fine-tuned model slots in as another `provider` (an adapter plus a
   model-table entry with its price, family and regions) and competes on the same gates.
