-- Local/dev only: roles per ADR 0006. In cells these are provisioned by infra with
-- secrets from the secret manager.
--   eximflow_owner : owns the schema, runs migrations
--   eximflow_app   : what the API and workers use; NOBYPASSRLS, owns nothing
--   eximflow_scheduler : NOLOGIN; owns the due-work lookup functions
CREATE ROLE eximflow_owner LOGIN PASSWORD 'eximflow_owner' NOSUPERUSER NOCREATEROLE NOBYPASSRLS;
CREATE ROLE eximflow_app   LOGIN PASSWORD 'eximflow_app'   NOSUPERUSER NOCREATEROLE NOBYPASSRLS;
-- Owns only SECURITY DEFINER functions that return which tenants have due work (no row data).
CREATE ROLE eximflow_scheduler NOLOGIN BYPASSRLS;
GRANT eximflow_scheduler TO eximflow_owner;

ALTER DATABASE eximflow OWNER TO eximflow_owner;
\connect eximflow
ALTER SCHEMA public OWNER TO eximflow_owner;
GRANT USAGE ON SCHEMA public TO eximflow_app;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
