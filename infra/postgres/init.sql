-- Local/dev only: roles per ADR 0006. In cells these are provisioned by infra with
-- secrets from the secret manager.
--   eximflow_owner : owns the schema, runs migrations
--   eximflow_app   : what the API and workers use; NOBYPASSRLS, owns nothing
CREATE ROLE eximflow_owner LOGIN PASSWORD 'eximflow_owner' NOSUPERUSER NOCREATEROLE NOBYPASSRLS;
CREATE ROLE eximflow_app   LOGIN PASSWORD 'eximflow_app'   NOSUPERUSER NOCREATEROLE NOBYPASSRLS;

ALTER DATABASE eximflow OWNER TO eximflow_owner;
\connect eximflow
ALTER SCHEMA public OWNER TO eximflow_owner;
GRANT USAGE ON SCHEMA public TO eximflow_app;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
