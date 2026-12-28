<#
.SYNOPSIS
    Start the ForgeOps API (FastAPI) and web interface (Streamlit) in the background.

.DESCRIPTION
    - Starts the API with:  python -m forgeops.cli serve-api   (log: logs\api.log)
    - Starts the UI  with:  python -m forgeops.cli serve-ui    (log: logs\ui.log)
    - Waits until both health endpoints answer, then prints the URLs.
    - Generates one round of simulated live partner traffic so the integration monitor shows
      current activity (skip with -NoTraffic).
    - Opens the web interface in your default browser (skip with -NoBrowser).

    Process ids are written to .run\api.pid and .run\ui.pid; .\scripts\stop.ps1 stops exactly those
    processes and nothing else. Already-running ForgeOps processes are reused, not duplicated.
    To run a component in the foreground instead (logs in the terminal, Ctrl+C to stop):
      - API: .\.venv\Scripts\python.exe -m forgeops.cli serve-api
      - UI:  .\.venv\Scripts\python.exe -m forgeops.cli serve-ui

.PARAMETER NoTraffic
    Do not generate the round of simulated partner traffic after start-up.

.PARAMETER NoBrowser
    Do not open the web interface in the default browser.

.PARAMETER TimeoutSeconds
    How long to wait for each health endpoint before giving up (default 90).

.EXAMPLE
    .\scripts\start.ps1
    .\scripts\start.ps1 -NoTraffic -NoBrowser
#>
param(
    [switch]$NoTraffic,
    [switch]$NoBrowser,
    [int]$TimeoutSeconds = 90
)

. "$PSScriptRoot\_common.ps1"
$root = Get-ProjectRoot
Set-Location $root
$py = Assert-Venv

if (-not (Test-Path (Join-Path $root '.env'))) {
    Write-Fail '.env not found. Run .\scripts\setup.ps1 first.'
    exit 1
}
$cfg = Read-DotEnv (Join-Path $root '.env')
$apiPort = if ($cfg['FORGEOPS_API_PORT']) { [int]$cfg['FORGEOPS_API_PORT'] } else { 8000 }
$uiPort = if ($cfg['FORGEOPS_UI_PORT']) { [int]$cfg['FORGEOPS_UI_PORT'] } else { 8501 }
$runDir = Join-Path $root '.run'
$logDir = Join-Path $root 'logs'
foreach ($d in $runDir, $logDir) { if (-not (Test-Path $d)) { New-Item -ItemType Directory -Path $d | Out-Null } }

function Get-OwnProcess([string]$Name) {
    # Returns the process recorded in .run\<name>.pid if it is still a running ForgeOps process.
    $pidFile = Join-Path $runDir "$Name.pid"
    if (-not (Test-Path $pidFile)) { return $null }
    $procId = (Get-Content $pidFile -TotalCount 1).Trim()
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId = $procId" -ErrorAction SilentlyContinue
    if ($proc -and $proc.CommandLine -match 'forgeops\.cli') { return $proc }
    return $null
}

function Start-Component([string]$Name, [string]$Command, [int]$Port, [string]$HealthUrl) {
    $existing = Get-OwnProcess $Name
    if ($existing) {
        Write-Ok "$Name is already running (PID $($existing.ProcessId))"
        return
    }
    if (Test-PortInUse $Port) {
        $owner = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue | Select-Object -First 1
        $ownerName = if ($owner) { (Get-Process -Id $owner.OwningProcess -ErrorAction SilentlyContinue).ProcessName } else { 'unknown' }
        Write-Fail "Port $Port is already used by another program ($ownerName, PID $($owner.OwningProcess))."
        Write-Info "Close that program, or choose another port in .env (FORGEOPS_API_PORT / FORGEOPS_UI_PORT)."
        exit 1
    }
    $log = Join-Path $logDir "$Name.log"
    $stdout = Join-Path $logDir "$Name.stdout.log"
    # Launch through cmd.exe so the log redirection happens there: Start-Process without -Redirect* uses
    # ShellExecute, so the background process does not inherit this console's handles and the script
    # returns immediately even when its own output is piped (CI, Tee-Object, ...).
    $cmdLine = '/s /c ""' + $py + '" -m forgeops.cli ' + $Command + ' 1> "' + $stdout + '" 2> "' + $log + '""'
    $proc = Start-Process -FilePath "$env:SystemRoot\System32\cmd.exe" -ArgumentList $cmdLine `
        -WorkingDirectory $root -WindowStyle Hidden -PassThru
    Set-Content -Path (Join-Path $runDir "$Name.pid") -Value $proc.Id -Encoding ascii
    if (-not (Wait-HttpOk $HealthUrl $TimeoutSeconds)) {
        Write-Fail "$Name did not become healthy within $TimeoutSeconds s. Last log lines ($log):"
        if (Test-Path $log) { Get-Content $log -Tail 15 | ForEach-Object { Write-Info $_ } }
        Write-Info 'Stop what was started with .\scripts\stop.ps1, fix the problem and start again.'
        exit 1
    }
    Write-Ok "$Name is running (PID $($proc.Id)) - log: logs\$Name.log"
}

Write-Step 'Starting the ForgeOps API'
Start-Component 'api' 'serve-api' $apiPort "http://127.0.0.1:$apiPort/api/v1/health"

Write-Step 'Starting the ForgeOps web interface'
Start-Component 'ui' 'serve-ui' $uiPort "http://127.0.0.1:$uiPort/_stcore/health"

$ready = $null
try { $ready = Invoke-RestMethod -Uri "http://127.0.0.1:$apiPort/api/v1/health/ready" -TimeoutSec 10 } catch { }
if ($ready -and -not $ready.checks.demo_data_loaded) {
    Write-Warn 'No demo data loaded yet - run .\scripts\seed_demo_data.ps1, then refresh the browser.'
} elseif ($ready -and -not $NoTraffic) {
    Write-Step 'Simulating one round of live partner traffic (REST poll, stream, signed webhook)'
    $null = & $py -m forgeops.cli traffic
    if ($LASTEXITCODE -eq 0) { Write-Ok 'Partner traffic generated - integration health reflects current activity' }
    else { Write-Warn 'Traffic simulation failed (see logs). The application itself is running.' }
}

Write-Host ''
Write-Host 'ForgeOps is running.' -ForegroundColor Green
Write-Info "Web interface     http://127.0.0.1:$uiPort"
Write-Info "API (Swagger UI)  http://127.0.0.1:$apiPort/docs"
Write-Info "API health        http://127.0.0.1:$apiPort/api/v1/health/ready"
Write-Info 'Demo users        admin, analyst, ops.viewer, partner.acw (password: FORGEOPS_DEMO_USER_PASSWORD in .env)'
Write-Info 'Stop              .\scripts\stop.ps1'
if (-not $NoBrowser) { Start-Process "http://127.0.0.1:$uiPort" }
