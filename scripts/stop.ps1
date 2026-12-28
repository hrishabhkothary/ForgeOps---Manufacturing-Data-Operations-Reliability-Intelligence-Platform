<#
.SYNOPSIS
    Stop the ForgeOps API and web interface that .\scripts\start.ps1 started.

.DESCRIPTION
    Reads .run\api.pid and .run\ui.pid and stops only those processes (and the child processes they
    started). A PID that no longer belongs to a ForgeOps process is never touched. No data is changed.

.EXAMPLE
    .\scripts\stop.ps1
#>
param()

. "$PSScriptRoot\_common.ps1"
$root = Get-ProjectRoot
$runDir = Join-Path $root '.run'

function Stop-ProcessTree([int]$ProcessId) {
    # The venv python.exe is a launcher that runs the real interpreter as a child process: stop children first.
    Get-CimInstance Win32_Process -Filter "ParentProcessId = $ProcessId" -ErrorAction SilentlyContinue |
        ForEach-Object { Stop-ProcessTree ([int]$_.ProcessId) }
    Stop-Process -Id $ProcessId -Force -ErrorAction SilentlyContinue
}

Write-Step 'Stopping ForgeOps'
$stopped = 0
foreach ($name in 'ui', 'api') {
    $pidFile = Join-Path $runDir "$name.pid"
    if (-not (Test-Path $pidFile)) {
        Write-Info "${name}: not running (no PID file)"
        continue
    }
    $procId = [int](Get-Content $pidFile -TotalCount 1).Trim()
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId = $procId" -ErrorAction SilentlyContinue
    if (-not $proc) {
        Write-Info "${name}: process $procId had already exited"
    } elseif ($proc.CommandLine -notmatch 'forgeops\.cli') {
        Write-Warn "${name}: PID $procId now belongs to another program ($($proc.Name)) - left untouched"
    } else {
        Stop-ProcessTree $procId
        Write-Ok "${name} stopped (PID $procId)"
        $stopped++
    }
    Remove-Item -LiteralPath $pidFile -ErrorAction SilentlyContinue
}
if ($stopped -eq 0) { Write-Info 'Nothing to stop.' }
