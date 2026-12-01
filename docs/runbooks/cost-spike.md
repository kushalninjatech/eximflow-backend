# AI cost spike

Every model call is costed (`llm_calls.cost_usd`, prices in `app/ai/router/tasks.yaml`) and counted
in `eximflow.ai.cost{tenant_id, task}`. Each tenant has a daily budget (`AI_DAILY_BUDGET_USD`,
Redis counter, ADR 0013) and Purser a per-answer cap (`PURSER_MAX_TURN_COST_USD`). Over budget,
the router refuses non-essential calls and work lands in review instead.

## Signals

- `increase(eximflow.ai.cost[1d])` for one `tenant_id` > 2x its 7-day average.
- A tenant reaching its daily budget: AI runs end `deferred` with the skip reason `budget_exhausted` (`ai_runs` / `llm_calls`).

## Diagnose

Which tasks and models for that tenant today:
```sql
BEGIN; SET LOCAL app.tenant_id = '<tenant>';
SELECT task, model, purpose, count(*) AS calls, sum(cost_usd) AS usd,
       sum(input_tokens) AS input_tokens, sum(output_tokens) AS output_tokens
FROM llm_calls WHERE created_at >= date_trunc('day', now())
GROUP BY 1, 2, 3 ORDER BY usd DESC LIMIT 20;
COMMIT;
```
Typical causes: a mailbox import (thousands of old emails through intake), large scanned PDFs going
to vision reading, a retry loop (same `ai_run_id` many attempts), Purser used heavily, or a price
change in `tasks.yaml`.

## Fix

- Legitimate one-off (import): leave it; the daily budget caps it.
- Retry loop or bug: find the task, fix forward; meanwhile lower the tenant's budget for the day.
- Abuse: suspend the integration connection (Integrations screen) and talk to the customer.
- Never raise the budget silently; record the decision.
