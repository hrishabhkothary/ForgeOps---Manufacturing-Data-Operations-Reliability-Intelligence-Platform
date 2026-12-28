<#
.SYNOPSIS
    Load the synthetic ForgeOps demonstration data (once - never duplicates).

.DESCRIPTION
    Applies pending migrations, then runs  python -m forgeops.cli seed  which generates reproducible,
    entirely fictional manufacturing data (partners, facilities, devices, production events, shipments,
    partner integrations and traffic, tickets, RCAs, data-quality findings) and replays the seven
    demonstration scenarios through the real services.

    Idempotent: if the database already contains demo data, nothing is loaded again. To start over, use
    the separate, explicitly confirmed .\scripts\reset_database.ps1 -Reseed.

.PARAMETER DataProfile
    small (7 days, ~1 min less), default (21 days, ~40k events) or large (30 days, more lines).

.PARAMETER Seed
    Random seed (default: FORGEOPS_SEED from .env, 42). The same seed and anchor date give the same data.

.PARAMETER AnchorDate
    YYYY-MM-DD used as "today" for the dataset (default: today, UTC).

.EXAMPLE
    .\scripts\seed_demo_data.ps1
    .\scripts\seed_demo_data.ps1 -DataProfile small
#>
param(
    [ValidateSet('small', 'default', 'large')]
    [string]$DataProfile = 'default',
    [int]$Seed = 0,
    [string]$AnchorDate = ''
)

. "$PSScriptRoot\_common.ps1"
$root = Get-ProjectRoot
Set-Location $root
$py = Assert-Venv

Write-Step 'Applying database migrations (no-op when already up to date)'
& $py -m forgeops.cli migrate
if ($LASTEXITCODE -ne 0) { Write-Fail 'Migrations failed - run .\scripts\setup.ps1 first.'; exit 1 }

Write-Step "Loading demo data (profile: $DataProfile) - this takes about a minute"
$seedArgs = @('-m', 'forgeops.cli', 'seed', '--profile', $DataProfile)
if ($Seed -gt 0) { $seedArgs += @('--seed', "$Seed") }
if ($AnchorDate) { $seedArgs += @('--anchor-date', $AnchorDate) }
$started = Get-Date
$output = & $py @seedArgs
$code = $LASTEXITCODE
if ($code -ne 0) {
    Write-Fail 'Seeding failed. Nothing was half-loaded: the seed runs in a single transaction.'
    exit $code
}
$summary = ($output -join "`n") | ConvertFrom-Json
if ($summary.status -eq 'skipped') {
    Write-Ok "Demo data is already loaded (profile $($summary.profile), anchor date $($summary.anchor_date)) - nothing was added."
} else {
    $seconds = [int]((Get-Date) - $started).TotalSeconds
    Write-Ok "Demo data loaded in $seconds s (profile $($summary.profile), seed $($summary.seed), anchor date $($summary.anchor_date), $($summary.days_of_history) days)"
    $summary.totals.PSObject.Properties | ForEach-Object { Write-Info ("  {0,-22} {1,10:N0}" -f $_.Name, [int64]$_.Value) }
    if ($summary.scenario_tickets) {
        Write-Info 'Demonstration scenario tickets:'
        $summary.scenario_tickets.PSObject.Properties | ForEach-Object { Write-Info ("  {0,-4} {1}" -f $_.Name, $_.Value) }
    }
}

Write-Step 'Refreshing the knowledge base'
& $py -m forgeops.cli kb-load
Write-Host ''
Write-Info 'Next: .\scripts\start.ps1  - sign in as analyst (password: FORGEOPS_DEMO_USER_PASSWORD in .env)'
