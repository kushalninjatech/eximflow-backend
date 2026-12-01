#!/usr/bin/env bash
# Backup + point-in-time-restore drill on local Postgres 16 (docs/runbooks/backup-restore-drill.md).
#
#   scripts/restore_drill.sh            # PITR drill in throwaway containers (no app data touched)
#   scripts/restore_drill.sh dump SVC   # also: logical dump of the compose database and a restore
#                                       # into a scratch database, row counts compared per table
#
# PITR: a primary with WAL archiving, a base backup, then good writes, a recorded target time and a
# "mistake" (DELETE). A second server restores the base backup, replays archived WAL to the target
# time and must show the good writes and not the mistake. Everything it starts, it removes.
set -euo pipefail

IMAGE="${PG_IMAGE:-postgres:16.16-alpine}"
RUN="drill-$(date +%s)-$$"
PRIMARY="eximflow-pitr-primary-$RUN"
RESTORED="eximflow-pitr-restored-$RUN"
ARCHIVE="eximflow-pitr-archive-$RUN"
BACKUP="eximflow-pitr-backup-$RUN"

cleanup() {
  docker rm -f "$PRIMARY" "$RESTORED" >/dev/null 2>&1 || true
  docker volume rm "$ARCHIVE" "$BACKUP" >/dev/null 2>&1 || true
}
trap cleanup EXIT

psql_in() { docker exec -i "$1" psql -U postgres -d drill -v ON_ERROR_STOP=1 -Atq -c "$2"; }
wait_ready() {
  for _ in $(seq 1 60); do
    docker exec "$1" pg_isready -U postgres -d drill >/dev/null 2>&1 && return 0
    sleep 1
  done
  echo "server $1 did not become ready" >&2; docker logs "$1" | tail -20 >&2; return 1
}

echo "== PITR drill ($IMAGE)"
docker volume create "$ARCHIVE" >/dev/null
docker volume create "$BACKUP" >/dev/null
docker run -d --name "$PRIMARY" -e POSTGRES_PASSWORD=drill -e POSTGRES_DB=drill \
  -v "$ARCHIVE":/archive -v "$BACKUP":/backup "$IMAGE" \
  -c wal_level=replica -c archive_mode=on -c archive_timeout=1 \
  -c "archive_command=test ! -f /archive/%f && cp %p /archive/%f" >/dev/null
docker exec "$PRIMARY" sh -c 'chown postgres /archive /backup' 
wait_ready "$PRIMARY"

psql_in "$PRIMARY" "CREATE TABLE shipments (id serial PRIMARY KEY, ref text NOT NULL)"
psql_in "$PRIMARY" "INSERT INTO shipments (ref) SELECT 'EXP-' || g FROM generate_series(1, 100) g"
docker exec -u postgres "$PRIMARY" pg_basebackup -U postgres -D /backup/base -Fp -Xs -c fast
psql_in "$PRIMARY" "INSERT INTO shipments (ref) SELECT 'EXP-' || g FROM generate_series(101, 150) g"
sleep 1
TARGET="$(psql_in "$PRIMARY" "SELECT now()")"
sleep 1
psql_in "$PRIMARY" "DELETE FROM shipments"   # the mistake we recover from
psql_in "$PRIMARY" "SELECT pg_switch_wal()" >/dev/null
sleep 3   # archive_timeout + archiver
echo "   base backup taken, 150 rows written, target time $TARGET, then every row deleted"

docker stop "$PRIMARY" >/dev/null
docker run -d --name "$RESTORED" -e POSTGRES_PASSWORD=drill \
  -v "$ARCHIVE":/archive -v "$BACKUP":/backup "$IMAGE" sh -c "
    set -e
    rm -rf /var/lib/postgresql/data/pgdata && mkdir -p /var/lib/postgresql/data/pgdata
    cp -a /backup/base/. /var/lib/postgresql/data/pgdata/
    touch /var/lib/postgresql/data/pgdata/recovery.signal
    chown -R postgres /var/lib/postgresql/data/pgdata && chmod 700 /var/lib/postgresql/data/pgdata
    exec su-exec postgres postgres -D /var/lib/postgresql/data/pgdata \
      -c restore_command='cp /archive/%f %p' \
      -c recovery_target_time='$TARGET' -c recovery_target_action=promote
  " >/dev/null
wait_ready "$RESTORED"
for _ in $(seq 1 30); do
  [ "$(psql_in "$RESTORED" "SELECT pg_is_in_recovery()")" = "f" ] && break
  sleep 1
done
ROWS="$(psql_in "$RESTORED" "SELECT count(*) FROM shipments")"
echo "   restored to $TARGET: $ROWS rows"
if [ "$ROWS" != "150" ]; then
  echo "PITR drill FAILED: expected 150 rows" >&2; exit 1
fi
echo "PITR drill passed"

if [ "${1:-}" = "dump" ]; then
  SVC="${2:?compose postgres container name}"
  echo "== Logical dump/restore drill ($SVC)"
  SCRATCH="drill_restore_$RANDOM"
  docker exec "$SVC" sh -c "pg_dump -U postgres -Fc -d eximflow -f /tmp/eximflow.dump"
  docker exec "$SVC" psql -U postgres -v ON_ERROR_STOP=1 -q -c "CREATE DATABASE $SCRATCH"
  docker exec "$SVC" sh -c "pg_restore -U postgres -d $SCRATCH --no-owner --exit-on-error /tmp/eximflow.dump"
  COUNTS="SELECT string_agg(relname || '=' || n_live_tup, ',' ORDER BY relname) FROM (SELECT c.relname, (xpath('/row/n/text()', query_to_xml('SELECT count(*) AS n FROM ' || quote_ident(c.relname), false, true, '')))[1]::text AS n_live_tup FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relkind IN ('r','p') AND NOT c.relispartition) t"
  SRC="$(docker exec "$SVC" psql -U postgres -d eximflow -Atq -c "$COUNTS")"
  DST="$(docker exec "$SVC" psql -U postgres -d "$SCRATCH" -Atq -c "$COUNTS")"
  docker exec "$SVC" psql -U postgres -q -c "DROP DATABASE $SCRATCH" >/dev/null
  docker exec "$SVC" rm -f /tmp/eximflow.dump
  if [ "$SRC" != "$DST" ]; then
    echo "dump/restore drill FAILED: row counts differ" >&2; exit 1
  fi
  echo "   $(echo "$SRC" | tr ',' '\n' | wc -l | tr -d ' ') tables, row counts identical"
  echo "Dump/restore drill passed"
fi
