-- =============================================================================
-- ForgeOps database bootstrap (run ONCE as a PostgreSQL superuser, e.g. postgres)
-- -----------------------------------------------------------------------------
-- Normally executed by scripts/create_database.ps1, which passes:
--   psql variables : db_name, test_db_name, owner_user, app_user, ro_user
--   environment    : FORGEOPS_DB_OWNER_PASSWORD, FORGEOPS_DB_APP_PASSWORD,
--                    FORGEOPS_DB_READONLY_PASSWORD  (read with \getenv so the
--                    passwords never appear on a command line)
--
-- Idempotent and non-destructive:
--   * roles and databases are created only when missing
--   * role passwords are re-synchronised with .env
--   * nothing is ever dropped
-- Table-level privileges are applied by the Alembic migrations (run as owner).
-- =============================================================================
\set ON_ERROR_STOP on
\getenv owner_password FORGEOPS_DB_OWNER_PASSWORD
\getenv app_password FORGEOPS_DB_APP_PASSWORD
\getenv ro_password FORGEOPS_DB_READONLY_PASSWORD

\echo '--- Creating / updating roles'
SELECT format('CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION', :'owner_user')
 WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'owner_user') \gexec
SELECT format('CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION', :'app_user')
 WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'app_user') \gexec
SELECT format('CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION', :'ro_user')
 WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'ro_user') \gexec

SELECT format('ALTER ROLE %I WITH LOGIN PASSWORD %L', :'owner_user', :'owner_password') \gexec
SELECT format('ALTER ROLE %I WITH LOGIN PASSWORD %L', :'app_user', :'app_password') \gexec
SELECT format('ALTER ROLE %I WITH LOGIN PASSWORD %L', :'ro_user', :'ro_password') \gexec

-- Safety rails enforced by the server itself, whatever the client does:
--   the read-only role can never write, and runaway queries are cancelled.
SELECT format('ALTER ROLE %I SET default_transaction_read_only = on', :'ro_user') \gexec
SELECT format('ALTER ROLE %I SET statement_timeout = %L', :'ro_user', '20s') \gexec
SELECT format('ALTER ROLE %I SET idle_in_transaction_session_timeout = %L', :'ro_user', '60s') \gexec
SELECT format('ALTER ROLE %I SET statement_timeout = %L', :'app_user', '60s') \gexec
SELECT format('ALTER ROLE %I SET idle_in_transaction_session_timeout = %L', :'app_user', '120s') \gexec

\echo '--- Creating databases (if missing)'
SELECT format('CREATE DATABASE %I OWNER %I ENCODING %L TEMPLATE template0', :'db_name', :'owner_user', 'UTF8')
 WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'db_name') \gexec
SELECT format('CREATE DATABASE %I OWNER %I ENCODING %L TEMPLATE template0', :'test_db_name', :'owner_user', 'UTF8')
 WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'test_db_name') \gexec

\echo '--- Restricting database connections to the ForgeOps roles'
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', d) FROM unnest(ARRAY[:'db_name', :'test_db_name']) AS d \gexec
SELECT format('GRANT CONNECT, TEMPORARY ON DATABASE %I TO %I', d, :'owner_user') FROM unnest(ARRAY[:'db_name', :'test_db_name']) AS d \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO %I, %I', d, :'app_user', :'ro_user') FROM unnest(ARRAY[:'db_name', :'test_db_name']) AS d \gexec

\echo '--- Hardening the public schema in each database'
\connect :db_name
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
SELECT format('GRANT USAGE ON SCHEMA public TO %I, %I', :'app_user', :'ro_user') \gexec
\connect :test_db_name
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
SELECT format('GRANT USAGE ON SCHEMA public TO %I, %I', :'app_user', :'ro_user') \gexec

\echo 'ForgeOps database bootstrap complete.'
