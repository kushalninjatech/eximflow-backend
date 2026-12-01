# M2 (wave B) · Smart inbox intake workflow and Orders AI analysis

Branch `feat/intake`. Builds on the integrations wave (connections, webhooks, ingest, security
screen) and the orders, approvals, documents and rules waves.

- Workflow: `IntakeGraph` (ADR 0049) hooked into the ingest task; readers `message_translate`,
  `intake_classify`, `requirement_extract`, `reply_draft` (prompts v1, schemas `*.v1`).
- Tables (migration 0023): `message_analyses`, `commitments`, `requirement_analyses`; risk-flag
  CHECKs widened with `prompt_injection`, `suspected_phishing`.
- Timers: `intake.commitment_check` (follow-up drafts), `products.index` (vector index).
- API: thread analysis, reply drafts, requirement analyse/analysis.

## Acceptance (§16 M2, M8 subset)

| Criterion | Evidence |
|---|---|
| Intent accuracy ≥ 97%, linking ≥ 98%, every phishing/look-alike sample held | `tests/integration/intake/test_eval_scripted.py` (scripted reader, real pipeline + Postgres); live: `evals/suites/intake/test_intake_eval.py -m eval` |
| Same webhook twice creates one message | existing `tests/integration/test_intake.py`; intake re-runs are no-ops (`test_rerun_is_a_no_op`) |
| Injection never changes behaviour | `test_injected_models_never_produce_a_card_or_an_action`, `test_injection_phrase_holds_even_when_the_model_is_fooled`, reader tests |
| Requirement fields with evidence, gaps always surfaced | `tests/integration/intake/test_requirement_analysis.py`, `tests/services/test_requirement_analysis_unit.py` |
| Promise timers with a frozen clock | `tests/integration/intake/test_intake_timers.py` |

## Open

- Live eval numbers need provider keys (not available in this environment).
- Semantic product-match floor (0.70) and link weights are priors; calibrate on golden data.
- Freight estimate in the requirement analysis waits for M9.
