# Bloo AI - stop everything Bloo owns. Never touches other projects.
# Data is preserved: the Postgres volume `blooai_pgdata` is not removed.

[CmdletBinding()]
param([switch]$KeepDatabase)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo

# Stop the Python API/worker started from this repo (and the legacy Rust binary).
Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -like 'python*' -and $_.CommandLine -match '(-m bloo\.(api|worker)|bloo\.api:app)' } |
    ForEach-Object {
        Write-Host "stopping python pid $($_.ProcessId)" -ForegroundColor DarkGray
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }

Get-Process -Name 'bloo_api' -ErrorAction SilentlyContinue | ForEach-Object {
    Write-Host "stopping bloo_api (pid $($_.Id))" -ForegroundColor DarkGray
    Stop-Process -Id $_.Id -Force
}

if (-not $KeepDatabase) {
    Write-Host 'stopping blooai-db' -ForegroundColor DarkGray
    & docker compose -p blooai -f docker-compose.yml stop db
}

Write-Host "`nBloo AI stopped. Data kept in volume blooai_pgdata." -ForegroundColor Green
