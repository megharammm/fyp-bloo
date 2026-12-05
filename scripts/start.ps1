# Bloo AI - start the server. Everything else is already provisioned.
#
#   scripts\start.ps1            start (pulls nothing, keeps your local state)
#   scripts\start.ps1 -Pull      git pull --ff-only first
#   scripts\start.ps1 -Fast      skip the dependency sync step

[CmdletBinding()]
param(
    [switch]$Pull,
    [switch]$Fast
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo

if (-not (Test-Path '.env')) {
    Write-Host 'First run detected. Running setup instead...' -ForegroundColor Yellow
    & (Join-Path $PSScriptRoot 'setup.ps1')
    exit $LASTEXITCODE
}

if (-not (Select-String -Path '.env' -Pattern '^\s*HALX_API_KEY\s*=\s*\S' -Quiet)) {
    Write-Host '  note: HALX_API_KEY is empty - run scripts\setup.ps1 to add it' -ForegroundColor Yellow
}
if (-not (Select-String -Path '.env' -Pattern '^\s*LLM_API_KEY\s*=\s*\S' -Quiet)) {
    Write-Host '  note: LLM_API_KEY is empty - chat answers will be unavailable' -ForegroundColor Yellow
}

if ($Pull) {
    Write-Host 'pulling...' -ForegroundColor DarkGray
    git pull --ff-only
    if ($LASTEXITCODE -ne 0) { throw 'git pull failed - resolve the branch state first.' }
}

# Docker must be awake; start it if it is installed but asleep.
try { docker info 2>$null | Out-Null } catch {
    $desktop = Join-Path $env:ProgramFiles 'Docker\Docker\Docker Desktop.exe'
    if (Test-Path $desktop) {
        Write-Host 'starting Docker Desktop...' -ForegroundColor DarkGray
        Start-Process $desktop | Out-Null
        $deadline = (Get-Date).AddSeconds(180)
        $up = $false
        do {
            Start-Sleep -Seconds 4
            try { docker info 2>$null | Out-Null; $up = $true } catch { $up = $false }
        } while (-not $up -and (Get-Date) -lt $deadline)
        if (-not $up) { throw 'Docker daemon did not start. Open Docker Desktop manually.' }
    } else { throw 'Docker is not running and Docker Desktop was not found.' }
}

& (Join-Path $PSScriptRoot 'check-ports.ps1') -AllowBound

& docker compose -p blooai -f docker-compose.yml up -d db | Out-Null
$deadline = (Get-Date).AddSeconds(60)
do {
    Start-Sleep -Seconds 2
    $s = (& docker inspect --format '{{.State.Health.Status}}' blooai-db 2>$null)
} while ($s -ne 'healthy' -and (Get-Date) -lt $deadline)
if ($s -ne 'healthy') { throw 'Postgres did not become healthy. Run: docker logs blooai-db' }

$python = Join-Path $repo '.venv\Scripts\python.exe'
$worker = $null

if (-not (Test-Path $python)) {
    $Fast = $false
}

if (-not $Fast) {
    Write-Host '  syncing python environment...' -ForegroundColor DarkGray
    & uv sync --quiet
    if ($LASTEXITCODE -ne 0) { throw 'uv sync failed' }
    if (-not (Test-Path $python)) { throw 'python venv missing after uv sync' }
}

$env:BLOO_BIND = '127.0.0.1:27810'

# The worker is a second process, mirroring the old Rust layout. It shares the
# console so Ctrl+C stops both; its output is kept for support.
$logDir = Join-Path $repo 'data\logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$workerLog = Join-Path $logDir 'worker.log'
$workerErr = Join-Path $logDir 'worker.err.log'
$worker = Start-Process -FilePath $python -ArgumentList '-m', 'bloo.worker' -PassThru `
    -NoNewWindow -RedirectStandardOutput $workerLog -RedirectStandardError $workerErr

Start-Job -ScriptBlock {
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Milliseconds 800
        try {
            $r = Invoke-RestMethod 'http://127.0.0.1:27810/health' -TimeoutSec 2
            if ($r.status -eq 'ok') { Start-Process 'http://127.0.0.1:27810'; break }
        } catch { }
    }
} | Out-Null

Write-Host "`nBloo AI live at http://127.0.0.1:27810  (Ctrl+C to stop)`n" -ForegroundColor Green
$ErrorActionPreference = 'Continue'
try {
    & $python -m bloo.api
} finally {
    if ($worker -and -not $worker.HasExited) {
        Stop-Process -Id $worker.Id -Force -ErrorAction SilentlyContinue
    }
}
