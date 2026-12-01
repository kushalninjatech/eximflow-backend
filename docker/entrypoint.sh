#!/bin/sh
# EximFlow process roles. One image, the role is the first argument:
#   api      uvicorn on :8000 (PORT), WEB_CONCURRENCY processes. Behind a load balancer, set
#            KEEP_ALIVE_S above its idle timeout and FORWARDED_ALLOW_IPS to its subnet.
#   worker   Celery worker on CELERY_QUEUES (comma separated; default: every queue)
#   beat     RedBeat scheduler (run exactly one per cell)
#   migrate  alembic upgrade head with POSTGRES_MIGRATE_DSN, then the reference data (idempotent)
#   <other>  executed as given (e.g. `python -m app.seed reference`)
set -eu

role="${1:-api}"
[ "$#" -gt 0 ] && shift

case "$role" in
  api)
    exec uvicorn app.main:app \
      --host 0.0.0.0 --port "${PORT:-8000}" \
      --workers "${WEB_CONCURRENCY:-2}" \
      --proxy-headers --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-127.0.0.1}" \
      --no-server-header --no-access-log \
      --timeout-worker-healthcheck "${WORKER_HEALTHCHECK_TIMEOUT_S:-60}" \
      --timeout-keep-alive "${KEEP_ALIVE_S:-65}" \
      --timeout-graceful-shutdown "${GRACEFUL_SHUTDOWN_S:-30}" "$@"
    ;;
  worker)
    queues="${CELERY_QUEUES:-default,ingest,ai_fast,ai_heavy,integrations}"
    # The node name carries the queue group so `celery inspect` and logs tell groups apart.
    group="$(printf '%s' "$queues" | tr ',' '-')"
    exec celery -A app.workers.celery_app worker \
      -Q "$queues" -n "${group}@%h" \
      --concurrency "${CELERY_CONCURRENCY:-4}" \
      --loglevel "${LOG_LEVEL:-INFO}" --without-gossip --without-mingle "$@"
    ;;
  beat)
    exec celery -A app.workers.celery_app beat -S redbeat.RedBeatScheduler \
      --loglevel "${LOG_LEVEL:-INFO}" "$@"
    ;;
  migrate)
    alembic upgrade head
    exec python -m app.seed reference
    ;;
  *)
    exec "$role" "$@"
    ;;
esac
