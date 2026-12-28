<#
.SYNOPSIS
    Non-destructive, repeatable setup of ForgeOps on Windows.

.DESCRIPTION
    1. Checks the installed Python version (3.12 is required).
    2. Checks system dependencies (PostgreSQL service and psql, Git).
    3. Creates the virtual environment .venv (only if it does not exist yet).
    4. Installs the pinned dependencies (requirements-dev.txt, or requirements.txt with -RuntimeOnly).
    5. Creates or completes .env (random secrets) and validates the configuration.
    6. Checks database connectivity for the owner, app and read-only roles.
    7. Runs the database migrations (main and test database).
    8. Prepares the application (partner drop folders, knowledge base).

    The script never deletes files, folders or data. Re-running it is safe.
    Demo data is loaded separately with .\scripts\seed_demo_data.ps1.

.PARAMETER PythonPath
    Full path to a Python 3.12 python.exe, if it cannot be found automatically.

.PARAMETER RuntimeOnly
    Install only the runtime dependencies (no pytest/ruff).

.PARAMETER CreateDatabase
    If the database is not reachable, run .\scripts\create_database.ps1 (asks for the postgres password).

.PARAMETER SkipTestDatabase
    Do not migrate the test database (FORGEOPS_DB_TEST_NAME).

.EXAMPLE
    .\scripts\setup.ps1
    .\scripts\setup.ps1 -CreateDatabase
    .\scripts\setup.ps1 -PythonPath "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
#>
param(
    [string]$PythonPath = '',
    [switch]$RuntimeOnly,
    [switch]$CreateDatabase,
    [switch]$SkipTestDatabase
)

. "$PSScriptRoot\_common.ps1"
$root = Get-ProjectRoot
Set-Location $root

function Get-PythonVersion([string]$Exe, [string[]]$PrefixArgs = @()) {
    $ErrorActionPreference = 'Continue'
    try {
        $out = & $Exe @PrefixArgs -c "import sys; print('%d.%d.%d|%s' % (sys.version_info[:3] + (sys.executable,)))" 2>$null
        if ($LASTEXITCODE -eq 0 -and $out) {
            $parts = ($out | Select-Object -First 1).Trim().Split('|')
            return [pscustomobject]@{ Version = $parts[0]; Executable = $parts[1] }
        }
    } catch { }
    return $null
}

function Find-Python312([string]$Explicit) {
    $candidates = New-Object System.Collections.Generic.List[hashtable]
    if ($Explicit) { $candidates.Add(@{ Exe = $Explicit; Args = @() }) }
    if (Get-Command py -ErrorAction SilentlyContinue) { $candidates.Add(@{ Exe = 'py'; Args = @('-3.12') }) }
    foreach ($name in 'python3.12', 'python') {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        # The WindowsApps "python" is the Microsoft Store placeholder, not a real interpreter.
        if ($cmd -and $cmd.Source -notlike '*\WindowsApps\*') { $candidates.Add(@{ Exe = $cmd.Source; Args = @() }) }
    }
    foreach ($path in "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe", "$env:ProgramFiles\Python312\python.exe") {
        if (Test-Path $path) { $candidates.Add(@{ Exe = $path; Args = @() }) }
    }
    foreach ($c in $candidates) {
        $info = Get-PythonVersion $c.Exe $c.Args
        if ($info -and $info.Version.StartsWith('3.12.')) { return $info }
        if ($info) { Write-Info "Found Python $($info.Version) at $($info.Executable) (not 3.12 - skipped)" }
    }
    return $null
}

Write-Host 'ForgeOps setup (non-destructive)' -ForegroundColor White

# ------------------------------------------------------------------ 1. Python
Write-Step '1/8 Checking Python 3.12'
$python = Find-Python312 $PythonPath
if (-not $python) {
    Write-Fail 'Python 3.12 was not found.'
    Write-Info 'Install it (per-user, no administrator rights needed):'
    Write-Info '  winget install --id Python.Python.3.12 -e --scope user'
    Write-Info 'or download it from https://www.python.org/downloads/windows/ - then open a NEW terminal and re-run this script.'
    exit 1
}
Write-Ok "Python $($python.Version) at $($python.Executable)"

# ------------------------------------------------------------------ 2. System dependencies
Write-Step '2/8 Checking system dependencies'
$services = Get-Service -Name 'postgresql*' -ErrorAction SilentlyContinue
if ($services) {
    foreach ($svc in $services) {
        if ($svc.Status -eq 'Running') { Write-Ok "PostgreSQL service '$($svc.Name)' is running" }
        else { Write-Warn "PostgreSQL service '$($svc.Name)' is $($svc.Status). Start it from the Services app (services.msc)." }
    }
} else {
    Write-Warn 'No local PostgreSQL Windows service found. That is fine if PostgreSQL runs elsewhere (see FORGEOPS_DB_HOST).'
}
$psql = Resolve-Psql ''
if ($psql) { Write-Ok "psql: $psql" } else { Write-Warn 'psql.exe not found - only needed by .\scripts\create_database.ps1 (pass -PsqlPath there).' }
if (Get-Command git -ErrorAction SilentlyContinue) { Write-Ok 'Git is installed' } else { Write-Warn 'Git not found (optional - only needed for version control).' }

# ------------------------------------------------------------------ 3. Virtual environment
Write-Step '3/8 Virtual environment (.venv)'
$venvPython = Get-VenvPython
if (Test-Path $venvPython) {
    $venvInfo = Get-PythonVersion $venvPython
    if (-not $venvInfo -or -not $venvInfo.Version.StartsWith('3.12.')) {
        Write-Fail "The existing .venv does not use Python 3.12 ($($venvInfo.Version)). It was left untouched."
        Write-Info 'Rename it (for example: Rename-Item .venv .venv-old) and re-run this script.'
        exit 1
    }
    Write-Ok "Reusing existing .venv (Python $($venvInfo.Version))"
} else {
    & $python.Executable -m venv (Join-Path $root '.venv')
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $venvPython)) { Write-Fail 'Creating the virtual environment failed.'; exit 1 }
    Write-Ok 'Created .venv'
}

# ------------------------------------------------------------------ 4. Dependencies
Write-Step '4/8 Installing pinned dependencies (first run downloads ~250 MB, a few minutes)'
$requirements = if ($RuntimeOnly) { 'requirements.txt' } else { 'requirements-dev.txt' }
& $venvPython -m pip install --disable-pip-version-check -r (Join-Path $root $requirements)
if ($LASTEXITCODE -ne 0) {
    Write-Fail "pip could not install $requirements."
    Write-Info 'Check your internet connection / proxy and re-run. See docs/12 -> Troubleshooting -> Dependency installation errors.'
    exit 1
}
& $venvPython -m pip install --disable-pip-version-check --no-deps -e $root | Out-Null
if ($LASTEXITCODE -ne 0) { Write-Fail 'Installing the forgeops package (editable) failed.'; exit 1 }
& $venvPython -m pip check --disable-pip-version-check
if ($LASTEXITCODE -ne 0) { Write-Fail 'pip check reports inconsistent dependencies (see above).'; exit 1 }
Write-Ok "Dependencies installed from $requirements"

# ------------------------------------------------------------------ 5. Configuration
Write-Step '5/8 Configuration (.env)'
& $venvPython -m forgeops.cli init-env
if ($LASTEXITCODE -ne 0) { Write-Fail 'Could not create or complete .env.'; exit 1 }
$null = & $venvPython -m forgeops.cli check-config
if ($LASTEXITCODE -ne 0) {
    Write-Fail 'Configuration problems were found (listed above). Edit .env and re-run.'
    exit 1
}
Write-Ok 'Configuration is valid (secrets are masked in all output)'

# ------------------------------------------------------------------ 6. Database connectivity
Write-Step '6/8 Database connectivity'
function Test-Database {
    $script:dbCheckOutput = & $venvPython -m forgeops.cli db-check
    return ($LASTEXITCODE -eq 0)
}
if (-not (Test-Database)) {
    $script:dbCheckOutput | Select-String -Pattern '"error"' | ForEach-Object { Write-Info $_.Line.Trim() }
    if ($CreateDatabase) {
        Write-Warn 'Database roles/databases are not ready - running create_database.ps1'
        & (Join-Path $PSScriptRoot 'create_database.ps1')
        if (-not (Test-Database)) { Write-Fail 'Database is still not reachable.'; exit 1 }
    } else {
        Write-Fail 'Cannot connect to PostgreSQL with the roles configured in .env.'
        Write-Info 'If this is the first setup, create the roles and databases (asks for the postgres password):'
        Write-Info '  .\scripts\create_database.ps1      then re-run  .\scripts\setup.ps1'
        Write-Info 'Details: python -m forgeops.cli db-check   (docs/12 -> Troubleshooting -> Database connection errors)'
        exit 1
    }
}
Write-Ok 'owner, app and read-only roles connect'

# ------------------------------------------------------------------ 7. Migrations
Write-Step '7/8 Database migrations'
& $venvPython -m forgeops.cli migrate
if ($LASTEXITCODE -ne 0) { Write-Fail 'Migration of the main database failed.'; exit 1 }
Write-Ok 'Main database is at the latest schema revision'
if (-not $SkipTestDatabase) {
    $cfg = Read-DotEnv (Join-Path $root '.env')
    $testDb = $cfg['FORGEOPS_DB_TEST_NAME']
    if ($testDb) {
        $env:FORGEOPS_DB_NAME = $testDb
        try { & $venvPython -m forgeops.cli migrate } finally { Remove-Item Env:FORGEOPS_DB_NAME -ErrorAction SilentlyContinue }
        if ($LASTEXITCODE -ne 0) { Write-Warn "Migration of the test database '$testDb' failed - automated tests will not run." }
        else { Write-Ok "Test database '$testDb' is at the latest schema revision" }
    }
}

# ------------------------------------------------------------------ 8. Prepare the application
Write-Step '8/8 Preparing the application'
foreach ($dir in 'logs', '.run', 'data\inbound\ACW', 'data\inbound\KAG', 'data\inbound\NDS', 'data\inbound\SPA') {
    $full = Join-Path $root $dir
    if (-not (Test-Path $full)) { New-Item -ItemType Directory -Path $full | Out-Null }
}
Write-Ok 'Folders: logs, .run, data\inbound\<PARTNER> (batch drop folders)'
& $venvPython -m forgeops.cli kb-load
if ($LASTEXITCODE -ne 0) { Write-Warn 'Loading the knowledge base failed.' } else { Write-Ok 'Knowledge base loaded from knowledge_base\*.md' }

Write-Host ''
Write-Host 'Setup complete.' -ForegroundColor Green
Write-Info 'Next steps:'
Write-Info '  .\scripts\seed_demo_data.ps1   load the synthetic demo data (once, about a minute)'
Write-Info '  .\scripts\start.ps1            start the API and the web interface'
Write-Info '  .\scripts\verify.ps1           check that everything works'
