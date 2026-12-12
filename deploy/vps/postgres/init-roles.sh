#!/bin/sh
# First start of an empty volume only: the ADR 0006 roles from init.sql (the same file local
# compose uses), with this environment's passwords instead of the local defaults.
set -eu
: "${DB_OWNER_PASSWORD:?}" "${DB_APP_PASSWORD:?}"
sed -e "s/PASSWORD 'eximflow_owner'/PASSWORD '${DB_OWNER_PASSWORD}'/" \
    -e "s/PASSWORD 'eximflow_app'/PASSWORD '${DB_APP_PASSWORD}'/" \
    /docker-entrypoint-initdb.d/init.sql.tpl \
  | psql -v ON_ERROR_STOP=1 --username postgres --dbname eximflow
