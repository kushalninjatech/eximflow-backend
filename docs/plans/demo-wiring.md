# Demo workspaces and the last cross-module wiring

Scope: close the wiring gaps reported by the module engineers, seed the synthetic demo workspaces,
script the prototype walkthrough, add cross-module end-to-end tests and tighten the OpenAPI
contract. ADRs 0063 (wiring), 0064 (demo), 0065 (OpenAPI). No migration was needed.

## Wiring (ADR 0063)

| Gap | Change | Tests |
|---|---|---|
| Intake commitments → follow-ups | `intake.commitment_check` calls `FollowUpService.open_commitment(start_now=True)`; fulfilment resolves the chase | `tests/integration/intake/test_intake_timers.py`, e2e `test_wired_flows.py` |
| Follow-ups read memory | `ConfirmedMemoryFacts` (confirmed, valid, party-scoped) replaces `NoMemoryFacts` | `tests/services/followups/test_memory_adapter.py`, e2e |
| Purser receivables/tracking/freight/incentives | `ModuleSources` behind the toolbox | `tests/integration/purser/test_purser_module_sources.py` |
| Bank advice emails | `POST /inbox/messages/{id}/payment-advice`, `payment_advice_extraction` reader; never auto-applied | `tests/integration/payments/test_payment_advice.py`, `tests/services/payments/test_payment_advice_unit.py` |
| `select_freight_quote` / booking | `POST /freight-quotes/{id}/select` + outbox handler that drafts the booking | `tests/integration/tracking/test_freight_selection.py` |
| Ops receivables | `ReceivablesService.summary` in the Operations summary | `tests/integration/test_operations_receivables.py` |
| Purser citations (intermittent) | redaction protects UUIDs | `tests/ai/test_router_support.py`, `tests/ai/purser/test_planner.py` |

## Demo (ADR 0064)

`uv run python -m app.seed demo`; `uv run python scripts/demo_walkthrough.py`.
Tests: `tests/integration/demo/` (content, idempotency, isolation, walkthrough), `tests/seed/`.

## Acceptance

- `EXIMFLOW_REQUIRE_DOCKER=1 make check` green.
- The five suggested Purser prompts answer on the demo tenant with citations (walkthrough test).
