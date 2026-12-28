<#
.SYNOPSIS
    One-time creation of the ForgeOps PostgreSQL roles and databases.

.DESCRIPTION
    Uses a PostgreSQL superuser (default: postgres). psql prompts you for that
    password in this terminal - it is never stored or written to disk.

    Creates (only if missing):
      - roles: forgeops_owner, forgeops_app, forgeops_readonly (names from .env)
      - databases: forgeops, forgeops_test
    Re-running is safe: passwords are re-synchronised with .env, nothing is dropped.

.PARAMETER SuperUser
    PostgreSQL superuser used for the bootstrap (default postgres).

.PARAMETER PsqlPath
    Full path to psql.exe if it is not on PATH or in C:\Program Files\PostgreSQL\<version>\bin.

.EXAMPLE
    .\scripts\create_database.ps1
    .\scripts\create_database.ps1 -SuperUser postgres -PsqlPath "C:\Program Files\PostgreSQL\19\bin\psql.exe"
#>
param(
    [string]$SuperUser = 'postgres',
    [string]$PsqlPath = ''
)

. "$PSScriptRoot\_common.ps1"
$root = Get-ProjectRoot
$envFile = Join-Path $root '.env'

Write-Step 'Reading configuration'
if (-not (Test-Path $envFile)) {
    Write-Fail '.env not found. Run .\scripts\setup.ps1 (or: python -m forgeops.cli init-env) first.'
    exit 1
}
$cfg = Read-DotEnv $envFile
foreach ($key in 'FORGEOPS_DB_HOST', 'FORGEOPS_DB_PORT', 'FORGEOPS_DB_NAME', 'FORGEOPS_DB_TEST_NAME',
                 'FORGEOPS_DB_OWNER_USER', 'FORGEOPS_DB_APP_USER', 'FORGEOPS_DB_READONLY_USER',
                 'FORGEOPS_DB_OWNER_PASSWORD', 'FORGEOPS_DB_APP_PASSWORD', 'FORGEOPS_DB_READONLY_PASSWORD') {
    if (-not $cfg.ContainsKey($key) -or $cfg[$key] -eq '' -or $cfg[$key] -eq '<generated>') {
        Write-Fail "$key is missing in .env. Run: python -m forgeops.cli init-env"
        exit 1
    }
}
Write-Ok "Target: $($cfg.FORGEOPS_DB_HOST):$($cfg.FORGEOPS_DB_PORT)  databases: $($cfg.FORGEOPS_DB_NAME), $($cfg.FORGEOPS_DB_TEST_NAME)"

Write-Step 'Locating psql'
$psql = Resolve-Psql $PsqlPath
if (-not $psql) {
    Write-Fail 'psql.exe not found. Install PostgreSQL or pass -PsqlPath "C:\Program Files\PostgreSQL\<version>\bin\psql.exe".'
    exit 1
}
Write-Ok $psql

Write-Step "Connecting as PostgreSQL superuser '$SuperUser' (psql will ask for its password)"
$env:FORGEOPS_DB_OWNER_PASSWORD = $cfg.FORGEOPS_DB_OWNER_PASSWORD
$env:FORGEOPS_DB_APP_PASSWORD = $cfg.FORGEOPS_DB_APP_PASSWORD
$env:FORGEOPS_DB_READONLY_PASSWORD = $cfg.FORGEOPS_DB_READONLY_PASSWORD
try {
    & $psql -h $cfg.FORGEOPS_DB_HOST -p $cfg.FORGEOPS_DB_PORT -U $SuperUser -d postgres `
        -v "db_name=$($cfg.FORGEOPS_DB_NAME)" -v "test_db_name=$($cfg.FORGEOPS_DB_TEST_NAME)" `
        -v "owner_user=$($cfg.FORGEOPS_DB_OWNER_USER)" -v "app_user=$($cfg.FORGEOPS_DB_APP_USER)" `
        -v "ro_user=$($cfg.FORGEOPS_DB_READONLY_USER)" `
        -f (Join-Path $root 'scripts\sql\create_database.sql')
    $code = $LASTEXITCODE
} finally {
    Remove-Item Env:FORGEOPS_DB_OWNER_PASSWORD, Env:FORGEOPS_DB_APP_PASSWORD, Env:FORGEOPS_DB_READONLY_PASSWORD -ErrorAction SilentlyContinue
}

if ($code -ne 0) {
    Write-Fail "psql exited with code $code. Check the superuser password and that the PostgreSQL service is running."
    Write-Info 'See docs/12_Beginner_Installation_and_Setup_Handbook.md -> Troubleshooting -> Database connection errors.'
    exit $code
}
Write-Ok 'Roles and databases are ready.'
Write-Info 'Next: .\scripts\setup.ps1  (runs migrations)  then  .\scripts\seed_demo_data.ps1'
