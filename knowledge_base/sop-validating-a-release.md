---
title: SOP - Validating a ForgeOps release
category: Platform
tags: release, validation, tests, migration, verify, uat
summary: Checklist to validate a new ForgeOps version before and after deployment.
---
# SOP - Validating a release

## Before deployment (test environment)
1. `python -m pytest` - all unit, integration and end-to-end tests must pass.
2. `python -m ruff check forgeops tests` - no lint errors.
3. Apply migrations to the test database: `python -m forgeops.cli migrate` (with `FORGEOPS_DB_NAME` pointing to the test DB) and run `migration-status`.
4. Execute the UAT cases in docs/10 that the release touches; record actual results.

## Deployment
1. Back up the database (`pg_dump`).
2. Stop the application (`.\scripts\stop.ps1`), update code and dependencies (`pip install -r requirements-dev.txt`), run `python -m forgeops.cli migrate`.
3. Start (`.\scripts\start.ps1`) and run `.\scripts\verify.ps1`.

## After deployment
- Health and readiness endpoints OK; schema revision matches the release.
- Sign in with each role; check the Overview, one investigation, one SQL query, one reconciliation.
- Watch integration health for one expected-frequency interval.
- Record the validation in the change ticket.
