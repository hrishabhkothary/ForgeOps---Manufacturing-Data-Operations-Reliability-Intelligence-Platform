#!/bin/sh
# Runs once, when the PostgreSQL container initialises an empty data volume.
# Re-uses the same idempotent bootstrap SQL as scripts/create_database.ps1 (roles, databases, hardening).
# Role names and passwords come from the .env file passed to the db service (env_file).
set -e
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
  -v "db_name=${FORGEOPS_DB_NAME:-forgeops}" \
  -v "test_db_name=${FORGEOPS_DB_TEST_NAME:-forgeops_test}" \
  -v "owner_user=${FORGEOPS_DB_OWNER_USER:-forgeops_owner}" \
  -v "app_user=${FORGEOPS_DB_APP_USER:-forgeops_app}" \
  -v "ro_user=${FORGEOPS_DB_READONLY_USER:-forgeops_readonly}" \
  -f /forgeops-sql/create_database.sql
