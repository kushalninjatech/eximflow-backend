# Runbook · Self-hosted Langfuse (local)

> **Status: waiting for approval.** This runbook applies once ADR 0070 is accepted and its `langfuse` compose profile has been added to `docker-compose.yml`. Until then, `docker compose --profile langfuse …` starts nothing extra, and the app keeps `LLM_TRACING=none`.

What you get: Langfuse v4 (web, worker, Postgres, ClickHouse, Redis), using our RustFS for blob storage. Headless initialization pre-creates a project and API keys, so the app can trace with no setup in the UI.

| What | Where |
|---|---|
| Langfuse UI | http://localhost:53000 (`dev@eximflow.local` / `local-dev-password`) |
| Project keys | public `pk-lf-local-eximflow`, secret `sk-lf-local-eximflow` |
| Langfuse Postgres (debug) | `127.0.0.1:55433`, user/db `langfuse` |
| Langfuse Redis (debug) | `127.0.0.1:56380`, password `langfuse-local` |
| ClickHouse HTTP (debug) | `127.0.0.1:58123`, user `clickhouse` / `clickhouse` |
| Blob bucket | `langfuse` in our RustFS (http://localhost:9001 console) |

None of these clash with the core stack: Postgres 55432, Redis 56379, Qdrant 6333/6334, RustFS 9000/9001, API 8000, web app 3000. All credentials are local-only placeholders.

## 1. Start it

```bash
docker compose --profile langfuse up -d          # core stack + Langfuse
docker compose --profile langfuse ps             # wait until langfuse-web is "running"
docker compose logs -f langfuse-web langfuse-worker   # first start runs Postgres + ClickHouse migrations (about 1 min)
curl -fsS http://localhost:53000/api/public/health    # TODO(verify) endpoint path on v4; or just open the UI
```

`make up` (without the profile) still starts only the core services. Langfuse adds about 2–3 GB of RAM, mostly ClickHouse.

## 2. Point the app at it

In `.env`:

```dotenv
LLM_TRACING=langfuse
LANGFUSE_PUBLIC_KEY=pk-lf-local-eximflow
LANGFUSE_SECRET_KEY=sk-lf-local-eximflow
LANGFUSE_BASE_URL=http://localhost:53000
LANGFUSE_CAPTURE_CONTENT=false
```

Then restart the processes that make LLM calls: `make run`, `make worker`, and the eval runs (`uv run pytest evals -m eval`). The app runs on the host, so it uses `localhost:53000`. A containerised app on the compose network would use `http://langfuse-web:3000` instead.

If `LLM_TRACING=langfuse` is set but either key is missing, the tracer factory refuses to start with `ConfigError: Unsupported or unconfigured LLM tracing` (`app/clients/llmtrace/factory.py`). That is intentional.

## 3. Find a trace

Every AI run's trace id is derived from its `ai_runs.id`, and `ai_runs.trace_id` stores it. To open a trace, take `trace_id` from the run (API or DB) and go to:

```
http://localhost:53000/project/eximflow-local/traces/<trace_id>
```

Each LLM call is a `generation` observation. It carries:
- model and provider, token usage, cost, latency, status and error
- `run_id`, `prompt_id` and `prompt_version` (in metadata)

Spans are exported in background batches, so allow a few seconds, or stop the process cleanly so `shutdown()` flushes.

## 4. Content capture

`LANGFUSE_CAPTURE_CONTENT=false` is the default and stays that way anywhere real customer data could appear (CLAUDE.md rule 10). Locally, with **synthetic data only** (`evals/synth`, demo tenants), you may set it to `true` to see prompts and responses in the UI. Set it back afterwards, and never commit it as `true`.

## 5. Stop, reset

```bash
docker compose --profile langfuse stop langfuse-web langfuse-worker langfuse-clickhouse langfuse-redis langfuse-postgres
```

To wipe only Langfuse data (keys and the project are re-created on next start):

```bash
docker compose --profile langfuse rm -sf langfuse-web langfuse-worker langfuse-clickhouse langfuse-redis langfuse-postgres langfuse-bucket
docker volume rm eximflow_langfuse_pgdata eximflow_langfuse_redis eximflow_langfuse_clickhouse_data eximflow_langfuse_clickhouse_logs
```

**Do not** run `docker compose down -v` to reset Langfuse. It also deletes the app's `pgdata`, `qdrant` and `rustfs` volumes.

## 6. Troubleshooting

| Symptom | Check |
|---|---|
| `langfuse-web` / `-worker` restart in a loop | `docker compose logs langfuse-web`. Usually ClickHouse is not healthy yet, or `CLICKHOUSE_CLUSTER_ENABLED` is not `false`. |
| `langfuse-bucket` exited non-zero | RustFS not up yet. Run `docker compose up -d rustfs`, then `docker compose --profile langfuse up -d langfuse-bucket`. |
| No traces appear | The app's `.env` has `LLM_TRACING=langfuse` and the keys above. The process was restarted. Check `langfuse-worker` logs for ingestion errors. Check that the `langfuse` bucket exists in RustFS (events are written there first). |
| Port already in use | Another local service uses 53000/55433/56380/58123. Change the left-hand side of `ports:` only. |
| ClickHouse uses too much memory | Expected on small laptops. Stop the profile when not needed. |

## 7. In a cell

Per-cell Langfuse on ECS (ADR 0070 §3) has its own runbook once that part is approved and built. The app side is the same four settings. `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` go into the cell's `app-runtime` secret (add them to `vendor_secret_keys` in the cell Terraform), and `LANGFUSE_BASE_URL` / `LLM_TRACING` are Terraform variables.
