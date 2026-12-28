# Shared helpers for the ForgeOps PowerShell scripts. Dot-source it:  . "$PSScriptRoot\_common.ps1"
# Nothing in this file deletes files or data.

$ErrorActionPreference = 'Stop'

function Get-ProjectRoot {
    return (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
}

function Write-Step([string]$Message) { Write-Host "`n==> $Message" -ForegroundColor Cyan }
function Write-Ok([string]$Message)   { Write-Host "  [OK]   $Message" -ForegroundColor Green }
function Write-Warn([string]$Message) { Write-Host "  [WARN] $Message" -ForegroundColor Yellow }
function Write-Fail([string]$Message) { Write-Host "  [FAIL] $Message" -ForegroundColor Red }
function Write-Info([string]$Message) { Write-Host "         $Message" -ForegroundColor Gray }

function Get-VenvPython {
    $root = Get-ProjectRoot
    return (Join-Path $root '.venv\Scripts\python.exe')
}

function Assert-Venv {
    $py = Get-VenvPython
    if (-not (Test-Path $py)) {
        Write-Fail "Virtual environment not found at .venv. Run .\scripts\setup.ps1 first."
        exit 1
    }
    return $py
}

function Read-DotEnv([string]$Path) {
    # Minimal KEY=VALUE parser (comments and blank lines ignored). Returns a hashtable.
    $values = @{}
    if (-not (Test-Path $Path)) { return $values }
    foreach ($line in Get-Content -LiteralPath $Path -Encoding UTF8) {
        $trimmed = $line.Trim()
        if ($trimmed -eq '' -or $trimmed.StartsWith('#') -or -not $trimmed.Contains('=')) { continue }
        $idx = $trimmed.IndexOf('=')
        $values[$trimmed.Substring(0, $idx).Trim()] = $trimmed.Substring($idx + 1).Trim()
    }
    return $values
}

function Resolve-Psql([string]$Explicit) {
    if ($Explicit -and (Test-Path $Explicit)) { return $Explicit }
    $cmd = Get-Command psql -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $candidates = Get-ChildItem 'C:\Program Files\PostgreSQL\*\bin\psql.exe' -ErrorAction SilentlyContinue |
        Sort-Object { [int]($_.Directory.Parent.Name -replace '[^0-9]', '') } -Descending
    if ($candidates) { return $candidates[0].FullName }
    return $null
}

function Test-PortInUse([int]$Port) {
    $conn = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue
    return [bool]$conn
}

function Wait-HttpOk([string]$Url, [int]$TimeoutSeconds = 60) {
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 5
            if ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 300) { return $true }
        } catch { Start-Sleep -Milliseconds 750 }
    }
    return $false
}
