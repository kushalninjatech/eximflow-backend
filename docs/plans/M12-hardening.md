# M12 · Hardening: containers, security (ASVS L2), data rights, load, observability, deployment

Scope of this branch (`feat/hardening`, BUILD_PROMPT §12, §14, §16 M12). Tally bridge and Zoho
Books are separate work items; the demo seed and final wiring are another engineer's.

- Migration `0031` (down `0026`): `tenant_data_requests` (RLS), `documents.retain_until`,
  `tenants.status` + `deleted`, purge-aware rule-pack freeze triggers, `ops_outbox_status_counts()`
  / `ops_timer_lag_seconds()` (scheduler-owned, counts only), seven FK lookup indexes.
- ADRs: 0066 hardening baseline, 0067 field-level encryption of bank details, 0068 tenant export
  and deletion, 0069 AWS cells (**proposed**), 0070 Langfuse self-hosting (**proposed**).
- API: `POST /workspace/export`, `POST /workspace/delete`, `POST /workspace/delete/cancel`,
  `GET /workspace/data-requests`, `GET /workspace/data-requests/{id}` (owner only).

## 1. Containers

`Dockerfile` (uv 0.5.30 build stage, `python:3.12.12-slim-bookworm` runtime, Pango/HarfBuzz/fonts for
WeasyPrint, `WITH_TESSERACT=1` for OCR, uid 10001, tini) and `docker/entrypoint.sh
api|worker|beat|migrate`. `docker compose --profile app up -d --build` runs migrate (alembic +
reference data) → api, worker (`default,ingest,ai_fast,integrations`), worker-ai-heavy, beat, with
healthchecks (api `/healthz`; workers `celery inspect ping` on their own node).

Evidence: `docker build` OK (672 MB); in compose (isolated ports) every service healthy and
```
$ curl -s localhost:8010/api/v1/readyz
{"status":"ok","message":"All systems working","cell_id":"local-compose","dependencies":{"postgres":{"status":"ok",...},"redis":{"status":"ok",...},"vectors":{"status":"ok",...},"storage":{"status":"ok",...}}}
```
Found and fixed on the way: uvicorn's multi-process supervisor killed workers whose startup (vector
collections) took longer than its 5 s health ping; `--timeout-worker-healthcheck 60`.

## 2. Security (ASVS L2)

Checklist with evidence and gaps: [`docs/security/ASVS-L2.md`](../security/ASVS-L2.md).
Built here:
- security headers, `Cache-Control: no-store`, HSTS in production (`app/core/http_security.py`);
- body size limits before parsing on every route (uploads, webhooks, JSON), 413 problem+json;
- strict JSON content types (415), forms only on upload routes, signed webhooks exempt;
- CORS: explicit methods/headers; exact `https://` origins outside development or boot fails;
- rate limits on the `RateLimiter` port: refused tokens per IP, webhooks per provider and IP,
  owner-level actions per user (`app/api/ratelimits.py`);
- log redaction: recursive, value scrubbing (JWT, bearer, DSN passwords, signed URLs, IBANs), stdlib
  filter, and a test over every log call in `app/`;
- bank details encrypted at rest with envelope encryption (ADR 0067) + re-encryption script;
- S3 client uses the default credential chain when no static keys are set (cells: task role);
- CI: `pip-audit` job (`make audit`, clean), gitleaks secret scan (`make secrets`, clean, reviewed
  allowlist in `.gitleaks.toml`), ruff `S` (flake8-bandit) rules confirmed on `app/` with only `S101`
  ignored (`tests/test_security_tooling.py`).

## 3. Tenant data rights (M12 acceptance: "tenant data export and delete work")

ADR 0068. Export: every tenant table as JSON lines + files + manifest, signed URL, archive expires.
Deletion: typed confirmation, 14-day grace, cancellable; purge keeps statutory documents (country
pack `RecordRetention`: IN 8 years, `_global` 7) until their date, deletes everything else,
tombstones the tenant, removes files and vectors; retention purge at the date.

Evidence (`tests/integration/data_rights/`, 16 tests): the purge test seeds two workspaces across
17+ tables (starter rule packs, shipments, orders, documents with an encrypted bank detail, vectors),
deletes one and asserts the other's **row counts in every tenant table**, files and vectors are
unchanged, the deleted one keeps only its deletion record, the statutory invoice (unlinked,
`retain_until` + 8 years) and its file, and after the retention date nothing but the request row.
The export test checks no byte of the other tenant appears anywhere in the archive.

## 4. Load and performance

`loadtests/generate.py` creates the M12 shape (500 tenants, 50k shipments, 2M messages at
`--scale 1`; each tenant 100 shipments, 20 customers, 50 products, 400 threads × 10 messages);
`--scale` changes the number of tenants, not their size. `loadtests/locustfile.py`: a browsing
user (shipment list/board/detail, inbox, parties, products, orders, approvals, activity, me) and a
live-stream user (SSE time to first event); the run fails if any read's p95 > 300 ms or > 1 %
errors.

Procedure:
```bash
docker compose --profile app up -d --build                 # or any running API
uv run python -m loadtests.generate --scale 0.1            # POSTGRES_DSN of that stack
uv run locust -f loadtests/locustfile.py --host http://localhost:8000 \
  --headless -u 40 -r 10 -t 3m --csv loadtests/results/run  # `make loadtest`
```
Full scale (`--scale 1`) belongs on staging-sized hardware (ADR 0069), not a laptop.

### Results (2026-12-01, local, scale 0.1)

Data: 50 tenants, 5,000 shipments, 200,000 messages (+ the reference data). API: 2 uvicorn
processes in one container; Postgres 16, Redis, Qdrant in compose on the same laptop, which was
also running other engineers' test containers. 40 users (36 browsing, 4 streams), 3 min, 5,071
requests, 0 failures, 28 req/s.

| Endpoint | p50 ms | p95 ms | p99 ms |
|---|---|---|---|
| shipments: list | 34 | 280 | 1900 |
| shipments: board (group_by=stage) | 40 | 240 | 610 |
| shipments: detail | 37 | 270 | 820 |
| inbox: threads | 29 | 180 | 750 |
| inbox: needs linking | 28 | 230 | 820 |
| parties: list | 25 | 200 | 680 |
| products: list | 23 | 150 | 400 |
| orders: sales orders | 26 | 120 | 310 |
| approvals: list | 28 | 140 | 350 |
| activity: feed | 24 | 100 | 560 |
| me | 25 | 110 | 300 |
| **all reads** | **31** | **230** | **850** |
| SSE time to first event | 33 | 490 | 2700 |

All reads meet the §2 target (p95 < 300 ms). The stream's connect p95 (490 ms) is above the
300 ms we set for it (not a §2 bar); its tail and the reads' p99 track CPU contention on the shared
laptop (a `set_config` taking 47 ms in the slow-statement log), not the database: with
`log_min_duration_statement = 20 ms` only 7 statements in a minute crossed it, and
`pg_stat_user_tables` showed no sequential scans on tenant tables. Re-run on staging hardware
before launch.

### Indexes the load test revealed (migration 0031)

Reads were index-backed, but deleting a tenant's shipments (the purge, and any parent delete)
checks every referencing table; seven foreign keys had no index, so each parent row scanned the
whole child table across tenants:

```
EXPLAIN ANALYZE DELETE FROM shipments WHERE tenant_id = ...   (100 shipments, 20k threads)
  before: Trigger for constraint fk_message_threads_shipment_id_shipments: time=165.9 ms calls=100
  after:  Trigger for constraint fk_message_threads_shipment_id_shipments: time=5.3 ms calls=100
```
Added (partial, `WHERE col IS NOT NULL`): `message_threads(shipment_id)`, `(party_id)`,
`(order_id)`, `approvals(subject_shipment_id)`, `documents(received_via_message_id)`,
`message_attachments(document_id)`, `tracking_events(container_id)`. They also serve the shipment
file's thread list and a message's attachments.

### N+1 queries

`tests/integration/test_query_counts.py` counts SQL statements per request (SQLAlchemy
`before_cursor_execute`) for 12 list endpoints (shipments list/board/timeline/map, parties,
products, sales and purchase orders, inbox threads, documents, activity, audit) with 2 and then 12
more rows: the counts are equal for all of them, so no N+1 was found to fix; the test now guards it.

## 5. Observability

`app/core/metrics.py` (OTLP/HTTP when `OTEL_EXPORTER_OTLP_ENDPOINT` is set): request latency
(FastAPI instrumentation), `eximflow.celery.queue_depth{queue}`, `eximflow.outbox.items{status}`,
`eximflow.timers.lag`, `eximflow.timers.dispatch_lag{kind}`, `eximflow.ai.cost{tenant_id,task}`,
`eximflow.approvals.latency{action_type,outcome}`. Beat runs `eximflow.ops.collect_metrics` every
30 s (scheduler-owned count functions, Redis `LLEN` per queue) and logs the same values as
`ops_metrics`. Runbooks with alert conditions: [`docs/runbooks/`](../runbooks/README.md).
Langfuse self-hosting: proposal only (ADR 0070, `docs/runbooks/langfuse-self-host.md`).

## 6. Deployment (proposed, ADR 0069)

AWS cell per region (ap-south-1 first, then eu-central-1, us-east-1), ECS Fargate (EKS revisited
later), RDS Postgres 16 Multi-AZ with 35-day PITR, ElastiCache Redis, Qdrant Cloud (or EC2+EBS),
S3, ALB, workers autoscaled on queue depth, Secrets Manager + one KMS key per cell. Terraform
module skeletons in `deploy/terraform/` (not validated: no Terraform binary here; run
`terraform validate` before use). `.github/workflows/release.yml` builds, scans (Trivy) and pushes
on `v*` tags, disabled until `vars.RELEASE_ENABLED == 'true'`.

## 7. Migration safety

`tests/integration/test_migrations.py` (`make migrate-check`): one head; upgrade 0001 → head →
base → head on an empty database; `alembic check` finds no difference between models and the
migrated schema (partitions are skipped by `include_object`; the outbox GIN index is now declared
on the model).

## Acceptance (M12)

- [x] Restore drill passes: `scripts/restore_drill.sh` (`make restore-drill`): PITR to a target
  time restored 150/150 rows and not the later deletion; dump/restore of the load database: 108
  tables, identical row counts. Runbook: `docs/runbooks/backup-restore-drill.md`.
- [x] p95 targets met under load: all reads p95 < 300 ms at scale 0.1 locally (table above);
  full scale on staging hardware remains to be run.
- [x] Tenant data export and delete work: `tests/integration/data_rights/` (16 tests).
- [x] Security review against ASVS L2: `docs/security/ASVS-L2.md` with gaps listed for the owner.
- [x] Runbooks, backups and restore drill, deployment ADR (proposed).
- [ ] Tally bridge, Zoho Books connector: not in this branch.
