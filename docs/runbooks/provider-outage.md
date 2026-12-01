# Provider outage

External services sit behind ports (ADR 0004); each has its own failure behaviour.

| Provider | What users see | Built-in behaviour | Action |
|---|---|---|---|
| LLM providers (Anthropic, OpenAI, Google, Jev) | AI analysis slower, more fields "To review" | Per-model circuit breaker (`AI_CIRCUIT_FAILURE_THRESHOLD`, `AI_CIRCUIT_OPEN_S`), fallback to the next model of the task (`app/ai/router/tasks.yaml`); when nothing works the run ends `needs_review`/`deferred`, never invents data | Confirm on the provider's status page; if one family is down for long, the router already routes around it. Deferred intake retries itself (`MAX_DEFERRALS`). |
| Composio (Gmail, Outlook, WhatsApp) | New mail arrives late; sends wait | Webhooks are idempotent by provider message id; outbox retries with backoff | Nothing to replay by hand: when Composio returns, its webhooks/polling resume and the outbox drains. Check `ops_outbox_status_counts()`. |
| Tracking (Terminal49 / DCSA) | Container events late | Webhooks + polling fallback (`TRACKING_POLL_*`) | Polling catches up after recovery. |
| Clerk (auth) | Sign-in fails | JWKS cached by the OIDC adapter | Nothing we can do beyond status; API keeps serving valid tokens until JWKS refresh fails. |
| S3 / Qdrant / Redis / Postgres | `/readyz` = degraded (503) | The load balancer stops routing to unready tasks | Follow the AWS Health dashboard; Qdrant can be rebuilt ([qdrant-rebuild.md](qdrant-rebuild.md)); Postgres: [backup-restore-drill.md](backup-restore-drill.md). |

## Diagnose

```bash
curl -s localhost:8000/api/v1/readyz | jq .            # which dependency
docker compose --profile app logs --since 15m worker | grep -E "circuit_open|provider|upstream"
```
LLM errors per provider in the last hour (per tenant scope, or cell-wide via your metrics backend):
```sql
BEGIN; SET LOCAL app.tenant_id = '<tenant>';
SELECT provider, status, count(*) FROM llm_calls
WHERE created_at > now() - interval '1 hour' GROUP BY 1, 2 ORDER BY 3 DESC;
COMMIT;
```

## After recovery

Check that `eximflow.outbox.items{status="pending"}` returns to normal and that intake has no
backlog (`eximflow.celery.queue_depth{queue="ingest"}`). Write a short incident note.
