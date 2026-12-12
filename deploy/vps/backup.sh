#!/usr/bin/env bash
# Nightly off-box backup of one environment (cron as deploy, see README):
#   1. pg_dump (custom format) of the eximflow database
#   2. the WAL archive since the last run (point-in-time recovery between dumps)
#   3. the documents bucket (RustFS volume)
# to an S3-compatible bucket (AWS S3 or Cloudflare R2) set in /srv/eximflow/backup.env:
#   BACKUP_S3_BUCKET=  BACKUP_S3_ENDPOINT= (R2: https://<account>.r2.cloudflarestorage.com; AWS: empty)
#   AWS_ACCESS_KEY_ID=  AWS_SECRET_ACCESS_KEY=  AWS_DEFAULT_REGION=auto|ap-south-1
# The key should be able to write to that bucket only. Retention is the bucket's lifecycle rule.
set -euo pipefail

env="${1:?usage: backup.sh prod|staging}"
dir="/srv/eximflow/$env"
project="eximflow-$env"
set -a; . /srv/eximflow/backup.env; set +a
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
dest="s3://${BACKUP_S3_BUCKET}/${env}"
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT

# AWS CLI in a container; global options (endpoint) go before the command.
s3() {
  docker run --rm -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY -e AWS_DEFAULT_REGION \
    -v "$work:/work" amazon/aws-cli:2.27.0 \
    ${BACKUP_S3_ENDPOINT:+--endpoint-url "$BACKUP_S3_ENDPOINT"} s3 "$@"
}

pg="$(docker ps -qf "label=com.docker.compose.project=$project" -f "label=com.docker.compose.service=postgres")"
[ -n "$pg" ] || { echo "postgres for $project is not running" >&2; exit 1; }

echo "== pg_dump"
docker exec "$pg" pg_dump -U postgres -d eximflow -Fc -Z 6 > "$work/eximflow-$stamp.dump"
s3 cp "/work/eximflow-$stamp.dump" "$dest/db/eximflow-$stamp.dump" --only-show-errors

echo "== WAL archive"
docker run --rm -v "${project}_wal:/wal" -v "$work:/work" alpine:3.22 \
  sh -c 'mkdir -p /work/wal && cp -a /wal/. /work/wal/ 2>/dev/null || true'
s3 sync /work/wal "$dest/wal/" --only-show-errors
# Segments older than 8 days are covered by a dump; drop them locally (the bucket keeps them).
docker run --rm -v "${project}_wal:/wal" alpine:3.22 find /wal -type f -mtime +8 -delete

echo "== documents"
docker run --rm -v "${project}_rustfs:/data:ro" -v "$work:/work" alpine:3.22 \
  tar -C /data -czf "/work/rustfs-$stamp.tgz" .
s3 cp "/work/rustfs-$stamp.tgz" "$dest/files/rustfs-$stamp.tgz" --only-show-errors

echo "== done $env $stamp"
