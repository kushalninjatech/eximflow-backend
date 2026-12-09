# First real-model eval run (issue #63, part 1)

Run on 2026-12-09/10 from branch `t/63-real-evals` (dev at 90b89535), per the s15c amendment (only the built suites that need no Docker). Keys for Anthropic, OpenAI and Google were present, so `real_models` was true (3 families).

## What ran

Each suite separately, `LLM_PROVIDER_MODE=live`:

```
make evals-nightly ARGS="--suite report_questions"      # run 1 (cost not captured), run 2 repeated with a cost shim
uv run python -m evals.nightly --suite extraction
uv run python -m evals.nightly --suite check
```

`evals/results/latest.json` holds the last run of each (report_questions run 2). Suites run alone keep the previous record of the others, so everything else is unchanged `not_run`.

Cost measurement: the suites use an `InMemoryRecorder` and do not write cost into latest.json. Costs below come from a throwaway `sitecustomize.py` outside the repo (scratchpad, not committed) that logged every `LLMCallCreate.cost_usd` through `InMemoryRecorder.record_call`. Report-question run 1 ran before the shim existed; its cost is assumed equal to run 2.

Docker check: report_questions, extraction and check import no testcontainers or database code (report_questions docstring: "No database"). All three ran.

## Results against gates.yaml

| Suite | Metric | Threshold | Result | Gate |
|---|---|---|---|---|
| extraction | auto_accept_precision.min_field_type | >= 0.995 | 1.0 | met |
| extraction | coverage_drop_points | <= 2 | 0 (first run, nothing to compare) | met |
| check | blocking_recall | >= 1 | 1.0 | met |
| check | false_positive_rate | <= 0.05 | 0.571 (4 of 7) | not met, suite failed |
| report_questions | exact_report_query | >= 0.95 | 0.722 run 2 (0.710 run 1) | not met, suite failed |
| report_questions | unsupported_refused | >= 1 | 0.844 run 2 (0.911 run 1) | not met |

Other metrics: extraction overall coverage 0.137 (43 of 314 truths auto-accepted), precision 0.945, recall 0.978, ECE 0.037, 16 calibration and 18 holdout documents. report_questions: failed_rate 0, dropped_rate 0, unsupported_with_alternative 1.0.

## Cost

| Suite | Total | Anthropic (claude-haiku-5-5) | OpenAI (gpt-6.2-astra) | Google |
|---|---|---|---|---|
| report_questions (run 2, 300 calls) | $0.19 | $0.19 | 0 | 0 |
| report_questions (run 1, assumed) | ~$0.19 | ~$0.19 | 0 | 0 |
| extraction (62 calls) | $0.90 | $0.026 | $0.874 | 0 |
| check (62 calls) | $0.90 | $0.024 | $0.877 | 0 |
| Total | ~$2.2 | ~$0.44 | ~$1.75 | 0 |

Well under the $6 cap. The astra second opinion is about 97% of extraction and check spend. No call failed (all 'ok'; no auth or model-name errors).

## Failures

**report_questions** (haiku-5-5 plans every question). Run 2: 184 exact, 70 answered-but-not-exact, 38 correct refusals, 7 unsupported questions answered anyway, 1 supported question wrongly refused. Typical misses: the model answers, with a plausible report and filters, where the golden answer differs (for example "open orders" mapped to `order_status: [confirmed, partially_shipped]`, "late orders" using `late_only`/`sort` variants); and for unsupported topics (e-BRC / export realisation) it picks a nearby report (`pending-documents`, `shipment-register`) instead of refusing. Suspected cause: the planner prompt does not constrain filter vocabulary and sort sign convention tightly enough, and the cheap model over-answers; the golden set may also be stricter than any single valid reading. Run to run variance is large (0.710 vs 0.722, 0.911 vs 0.844 refusal), so a 300-question set at one trial is noisy.

**check**: blocking_recall 1.0, but false_positive_rate 0.571. The 4 false positives are all on BL_DRAFT: containers.consistent, containers.count_vs_booking, equipment.vs_booking, seals.consistent (BL draft lists 2 containers, booking has 3; missing container SYNU9034463 and seal SL7016056). Suspected cause: the extraction reader drops one container (and its seal) from the BL draft, so the deterministic check flags a real mismatch that the synthetic data does not contain. This is an extraction miss on multi-container BLs, not a check-engine bug. Also `ai_analysis` was empty, so the real `name_equivalence` reader was not exercised or its calls were not seen. Only 4 shipments were checked; 7 negatives make the rate coarse.

## Not run

- intake, injection, form_drafts: need Docker (testcontainers); Docker never runs on this Mac. This is part 2, which waits on the owner (run injection with `AI_DAILY_BUDGET_USD=10`).
- 13 unbuilt suites (requirements, desks/documentation, desks/logistics, desks/collections, desks/sales, translation, voice, lc_clauses, classification, screening, bank_matching, regwatch, skills): recorded `not_run` with their planned wave.

## Proposed follow-up issues

1. **Eval runs write cost per suite and provider into latest.json**
   Suites use `InMemoryRecorder` and discard cost; this run needed an out-of-repo shim. Record `cost_usd` by provider/model in the metrics and the results file.
2. **Extraction eval: grow the calibration set and warn on missing thresholds**
   Calibration uses 2 shipments (16 documents, `min_support=10`), so only 4 field keys got a threshold, giving coverage 0.137 and a precision gate that is met trivially. Raise the default size (`EXIMFLOW_EVAL_SHIPMENTS`) and fail loudly when fields have no threshold.
3. **Add size knobs to intake, injection and report_questions**
   Only extraction/check honour `EXIMFLOW_EVAL_SHIPMENTS`; report_questions always runs the 300-question set, so cheap smoke runs and repeat trials are not possible. Add an env knob and a trials option to measure variance.
4. **Use AI_DAILY_BUDGET_USD instead of the hardcoded $1000 guard**
   extraction, check and report_questions runners build `BudgetGuard` with `Decimal("1000")`, so the budget backstop in the amendment does not apply to them. Read the setting.
5. **Reach document_fields_vision from a nightly suite**
   No suite calls `document_fields_vision` (the 62 calls per suite were `document_fields`, `_second_opinion`, `_payment`), though #615 wants it covered on the cheap primary plus escalation. Add vision documents to the extraction golden set.
6. **Fix BL draft multi-container extraction (check false positives 57%)**
   The BL draft read loses a container and seal, producing 4 false positives on one shipment. Investigate the extraction prompt and add a golden case.
7. **Improve report_query_plan accuracy (exact 72%, refusal 84-91%)**
   Tighten the prompt on filter vocabulary and sort sign, add refusal examples for realisation/e-BRC topics, and evaluate a stronger model on escalation. Consider re-checking the golden set for ambiguous questions.
8. **Check eval does not exercise name_equivalence**
   `ai_analysis` was empty and no name_equivalence calls were recorded; confirm the synthetic data produces name/address findings.
9. **Reduce astra second-opinion cost**
   Second opinions are about 97% of extraction/check spend ($0.87 of $0.90). Consider sampling or only low-confidence fields.
