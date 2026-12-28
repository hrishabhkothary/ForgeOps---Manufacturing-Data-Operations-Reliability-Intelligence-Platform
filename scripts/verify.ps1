<#
.SYNOPSIS
    Verify a ForgeOps installation end to end. Changes nothing.

.DESCRIPTION
    Checks, in order:
      - Python environment: .venv exists and uses Python 3.12
      - Dependency installation: pip check + every pinned package at its pinned version
      - Configuration: .env present and valid
      - Database: connectivity for the owner/app/read-only roles, migration status, demo data
      - Application modules: every ForgeOps module imports; SQL catalog files present
      - Backend: API health and readiness, essential endpoints incl. role restrictions
      - Frontend: Streamlit health endpoint
      - MCP server: starts over stdio, lists its tools and answers a tool call

    Start the application first (.\scripts\start.ps1) or skip the running-service checks with -NoServices.

.PARAMETER NoServices
    Skip the checks that need the running API and web interface.

.PARAMETER NoMcp
    Skip starting the MCP server over stdio.

.EXAMPLE
    .\scripts\verify.ps1
    .\scripts\verify.ps1 -NoServices
#>
param(
    [switch]$NoServices,
    [switch]$NoMcp
)

. "$PSScriptRoot\_common.ps1"
$root = Get-ProjectRoot
Set-Location $root

Write-Step 'Python environment'
$py = Get-VenvPython
if (-not (Test-Path $py)) {
    Write-Fail '.venv not found - run .\scripts\setup.ps1'
    exit 1
}
$version = & $py -c "import sys; print('%d.%d.%d' % sys.version_info[:3])"
if (-not $version.StartsWith('3.12.')) { Write-Fail ".venv uses Python $version (3.12 required)"; exit 1 }
Write-Ok ".venv with Python $version"

Write-Step 'Dependency consistency (pip check)'
& $py -m pip check --disable-pip-version-check
if ($LASTEXITCODE -ne 0) { Write-Fail 'Dependencies are inconsistent - re-run .\scripts\setup.ps1'; exit 1 }
Write-Ok 'No broken requirements'

Write-Step 'Application checks (python -m forgeops.cli verify)'
$cliArgs = @('-m', 'forgeops.cli', 'verify')
if ($NoServices) { $cliArgs += '--no-services' }
if ($NoMcp) { $cliArgs += '--no-mcp' }
& $py @cliArgs
$code = $LASTEXITCODE
Write-Host ''
if ($code -eq 0) {
    Write-Host 'Verification passed.' -ForegroundColor Green
} else {
    Write-Host 'Verification found problems (see [FAIL] lines above).' -ForegroundColor Red
    Write-Info 'Troubleshooting: docs/12_Beginner_Installation_and_Setup_Handbook.md -> Troubleshooting'
}
exit $code
