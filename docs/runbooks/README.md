# Runbooks

Operational procedures for an EximFlow cell (ADR 0003, 0066-0070). Every alert below links to the
runbook that handles it. Metrics are OpenTelemetry (`app/core/metrics.py`); the same values are in
the `ops_metrics` log line every 30 s, so each alert also works as a log query.

| Alert | Condition | Runbook |
|---|---|---|
| Outbox stuck | `eximflow.outbox.items{status="pending"}` not falling for 10 min, or `{status="failed"}` > 0 | [outbox-stuck-items.md](outbox-stuck-items.md) |
| Timer lag | `eximflow.timers.lag` > 120 s for 2 min (`timer_lag_alert=true` in `ops_metrics`) | [timer-lag.md](timer-lag.md) |
| Provider outage | `llm_calls` errors / `circuit_open` skips, outbox retries for one channel, `/readyz` degraded | [provider-outage.md](provider-outage.md) |
| Cost spike | `increase(eximflow.ai.cost[1d])` per `tenant_id` > 2x its 7-day average, or a tenant at its daily budget | [cost-spike.md](cost-spike.md) |
| Queue backlog | `eximflow.celery.queue_depth{queue}` > 500 for 10 min | [timer-lag.md](timer-lag.md#queue-backlog) |

Procedures without an alert:

- [qdrant-rebuild.md](qdrant-rebuild.md): rebuild vectors from Postgres
- [backup-restore-drill.md](backup-restore-drill.md): backups, PITR restore, quarterly drill
- [tenant-export-delete.md](tenant-export-delete.md): workspace export and deletion requests
- [rotating-secrets.md](rotating-secrets.md): database roles, provider keys, webhook secrets, field encryption keys
- [adding-a-cell.md](adding-a-cell.md): a new regional cell
- [langfuse-self-host.md](langfuse-self-host.md): LLM tracing (proposal, ADR 0070)

Conventions: commands are for the local compose stack (`docker compose -p <project> ...`, Postgres
superuser `postgres`). In a cell, run the same SQL through a bastion/ECS exec with the **owner**
role; the owner is subject to RLS (`FORCE ROW LEVEL SECURITY`), so tenant rows need
`SET app.tenant_id = '<tenant>'` inside a transaction, and cell-wide numbers come from the
`ops_*` and `due_*` functions, never from cross-tenant SELECTs.
