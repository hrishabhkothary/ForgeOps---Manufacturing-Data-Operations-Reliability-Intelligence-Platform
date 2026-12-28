<#
.SYNOPSIS
    DESTRUCTIVE - delete ALL ForgeOps data in one database and recreate the empty schema.

.DESCRIPTION
    This is intentionally separate from setup/start/seed, which never delete anything.

    It drops every ForgeOps table in the target database (production data, tickets, RCAs, findings,
    ingestion history, users AND the audit trail) by downgrading the migrations to base, then recreates
    the empty schema at the latest revision. Database roles, the database itself and files on disk are
    not touched.

    You must confirm by typing  RESET <database name>  (or pass it with -Confirm). The application must
    be stopped first (.\scripts\stop.ps1).

.PARAMETER Database
    Database to reset (default: FORGEOPS_DB_NAME from .env).

.PARAMETER Confirm
    The confirmation text, exactly:  RESET <database name>

.PARAMETER Reseed
    Load the demo data again after the reset.

.EXAMPLE
    .\scripts\reset_database.ps1
    .\scripts\reset_database.ps1 -Reseed
#>
param(
    [string]$Database = '',
    [string]$Confirm = '',
    [switch]$Reseed
)

. "$PSScriptRoot\_common.ps1"
$root = Get-ProjectRoot
Set-Location $root
$py = Assert-Venv
$cfg = Read-DotEnv (Join-Path $root '.env')
$target = if ($Database) { $Database } else { $cfg['FORGEOPS_DB_NAME'] }
if (-not $target) { Write-Fail 'No database configured (FORGEOPS_DB_NAME in .env).'; exit 1 }

Write-Host ''
Write-Host '  *** DESTRUCTIVE OPERATION ***' -ForegroundColor Red
Write-Host "  This permanently deletes ALL ForgeOps data in database '$target' on $($cfg['FORGEOPS_DB_HOST']):$($cfg['FORGEOPS_DB_PORT'])," -ForegroundColor Red
Write-Host '  including users, tickets, RCAs, ingestion history and the audit trail. It cannot be undone.' -ForegroundColor Red
Write-Host '  Take a backup first if you need the data:  pg_dump -U forgeops_owner -d <database> -f backup.sql' -ForegroundColor Yellow
Write-Host ''

foreach ($name in 'api', 'ui') {
    $pidFile = Join-Path $root ".run\$name.pid"
    if (Test-Path $pidFile) {
        $procId = (Get-Content $pidFile -TotalCount 1).Trim()
        if (Get-Process -Id $procId -ErrorAction SilentlyContinue) {
            Write-Fail "ForgeOps is still running ($name, PID $procId). Stop it first: .\scripts\stop.ps1"
            exit 1
        }
    }
}

$expected = "RESET $target"
if (-not $Confirm) {
    $Confirm = Read-Host "Type '$expected' to delete everything (anything else cancels)"
}
if ($Confirm -cne $expected) {
    Write-Warn 'Cancelled - nothing was changed.'
    exit 2
}

if ($Database) { $env:FORGEOPS_DB_NAME = $Database }
try {
    Write-Step "Resetting database '$target'"
    & $py -m forgeops.cli reset-db --confirm $expected
    if ($LASTEXITCODE -ne 0) { Write-Fail 'Reset failed (see the messages above).'; exit 1 }
    Write-Ok 'Schema recreated (empty).'
    if ($Reseed) {
        & (Join-Path $PSScriptRoot 'seed_demo_data.ps1')
        if ($LASTEXITCODE -ne 0) { Write-Fail 'Seeding failed.'; exit 1 }
    } else {
        Write-Info 'Load demo data again with: .\scripts\seed_demo_data.ps1'
    }
} finally {
    if ($Database) { Remove-Item Env:FORGEOPS_DB_NAME -ErrorAction SilentlyContinue }
}
