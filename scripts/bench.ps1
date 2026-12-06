# Bloo AI - WP-08 benchmark: RAM, latency, index size.
#
#   scripts\bench.ps1                 start the dev stack if needed, measure, write docs/BENCHMARKS.md
#   scripts\bench.ps1 -UseRunning     measure the stack that is already up
#   scripts\bench.ps1 -Runs 3         fewer samples (faster, noisier)
#
# RAM is sampled idle and while all published documents are re-ingested. The
# app runs as a host process in dev; if blooai-app is running, its container is
# measured instead and both numbers are labelled in the report.

[CmdletBinding()]
param(
    [string]$BaseUrl = 'http://127.0.0.1:27810',
    [int]$Runs = 5,
    [switch]$UseRunning,
    [switch]$SkipIngest
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo

function Sql([string]$q) {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $out = & docker exec blooai-db psql -U bloo -d blooai -t -A -c $q 2>&1
    $code = $LASTEXITCODE
    $ErrorActionPreference = $prev
    if ($code -ne 0) { throw "psql failed: $out" }
    return (@($out | Where-Object { $_ -notmatch '^(NOTICE|WARNING|HINT):' }) -join "`n").Trim()
}

function Wait-Health([int]$Seconds = 90) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    do {
        try {
            $h = Invoke-RestMethod -Uri "$BaseUrl/health" -TimeoutSec 3
            if ($h.status -eq 'ok') { return $true }
        } catch { }
        Start-Sleep -Milliseconds 800
    } while ((Get-Date) -lt $deadline)
    return $false
}

function To-MB([string]$text) {
    if ($text -match '([\d.]+)\s*([KMG]i?B)') {
        $value = [double]$Matches[1]
        switch -Regex ($Matches[2]) {
            '^K' { return $value / 1024 }
            '^M' { return $value }
            '^G' { return $value * 1024 }
        }
    }
    return 0.0
}

function Container-Running([string]$name) {
    $found = & docker ps --filter "name=^/$name$" --format '{{.Names}}' 2>$null
    return ($found -eq $name)
}

function Container-MB([string]$name) {
    if (-not (Container-Running $name)) { return $null }
    $line = & docker stats --no-stream --format '{{.MemUsage}}' $name 2>$null
    if (-not $line) { return $null }
    return [math]::Round((To-MB (($line -split '/')[0].Trim())), 1)
}

function Local-MB {
    $api = 0.0; $worker = 0.0
    $procs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -like 'python*' -and $_.CommandLine -match '-m bloo\.(api|worker)' }
    foreach ($p in $procs) {
        $mb = $p.WorkingSetSize / 1MB
        if ($p.CommandLine -match '-m bloo\.api') { $api += $mb }
        elseif ($p.CommandLine -match '-m bloo\.worker') { $worker += $mb }
    }
    return [pscustomobject]@{ Api = [math]::Round($api, 1); Worker = [math]::Round($worker, 1) }
}

Write-Host "`n== Bloo AI benchmark ==" -ForegroundColor Cyan

if (-not $UseRunning) {
    if (-not (Wait-Health 3)) {
        Write-Host '  starting API and worker...' -ForegroundColor DarkGray
        Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -like 'python*' -and $_.CommandLine -match '-m bloo\.(api|worker)' } |
            ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        Start-Sleep -Milliseconds 600
        $api = Start-Process -FilePath '.venv\Scripts\python.exe' -ArgumentList '-m','bloo.api' `
            -WorkingDirectory $repo -WindowStyle Hidden -PassThru `
            -RedirectStandardOutput 'data\api.out.log' -RedirectStandardError 'data\api.err.log'
        $wk = Start-Process -FilePath '.venv\Scripts\python.exe' -ArgumentList '-m','bloo.worker' `
            -WorkingDirectory $repo -WindowStyle Hidden -PassThru `
            -RedirectStandardOutput 'data\worker.out.log' -RedirectStandardError 'data\worker.err.log'
        Write-Host "  api=$($api.Id) worker=$($wk.Id)" -ForegroundColor DarkGray
    }
}
if (-not (Wait-Health 90)) { throw "API did not become healthy at $BaseUrl" }

$corpus = Sql "select (select count(*) from documents where status = 'published'), (select count(*) from searchable_chunks);"
$parts = $corpus -split '\|'
$docCount = [int]$parts[0]
$chunkCount = [int]$parts[1]
Write-Host "  corpus: $docCount published documents, $chunkCount chunks" -ForegroundColor DarkGray

# -- idle RAM ---------------------------------------------------------------
Start-Sleep -Seconds 2
$appContainer = Container-Running 'blooai-app'
$idleDb = Container-MB 'blooai-db'
$idleApp = Container-MB 'blooai-app'
$idleLocal = Local-MB

# Index size of the shipped corpus, measured before the stress re-ingest.
# Re-ingest creates a new document version and archives the old one, so
# pg_total_relation_size('chunks') afterwards counts both copies and would
# overstate what a fresh demo actually stores.
$indexParts = (Sql "select pg_total_relation_size('chunks'), pg_total_relation_size('documents'), pg_database_size(current_database());") -split '\|'
$chunksBytes = [long]$indexParts[0]
$documentsBytes = [long]$indexParts[1]
$databaseBytes = [long]$indexParts[2]

# -- peak RAM during a full re-ingest --------------------------------------
$peakDb = $idleDb; $peakApp = $idleApp; $peakApi = $idleLocal.Api; $peakWorker = $idleLocal.Worker
$ingestSeconds = $null
if (-not $SkipIngest) {
    Write-Host '  re-ingesting every published document while sampling RAM...' -ForegroundColor DarkGray
    $ids = @((Sql "select id from documents where status = 'published' order by title;") -split "`n" | Where-Object { $_.Trim() })
    $published = @()
    $started = Get-Date
    foreach ($id in $ids) {
        $clean = $id.Trim()
        if (-not $clean) { continue }
        $published += $clean
        try {
            Invoke-RestMethod -Method Post -Uri "$BaseUrl/api/admin/documents/$clean/reingest" -TimeoutSec 30 | Out-Null
        } catch {
            Write-Warning "reingest failed for $clean : $($_.Exception.Message)"
        }
    }

    $deadline = (Get-Date).AddSeconds(240)
    do {
        $db = Container-MB 'blooai-db'
        if ($null -ne $db -and $db -gt $peakDb) { $peakDb = $db }
        $app = Container-MB 'blooai-app'
        if ($null -ne $app -and $app -gt $peakApp) { $peakApp = $app }
        $local = Local-MB
        if ($local.Api -gt $peakApi) { $peakApi = $local.Api }
        if ($local.Worker -gt $peakWorker) { $peakWorker = $local.Worker }
        $busy = [int](Sql "select count(*) from jobs where state in ('queued', 'running');")
        Start-Sleep -Milliseconds 400
    } while ($busy -gt 0 -and (Get-Date) -lt $deadline)
    $ingestSeconds = [math]::Round(((Get-Date) - $started).TotalSeconds, 1)

    # Re-ingest leaves documents 'ready'; publish them again so retrieval works.
    foreach ($id in $published) {
        try {
            Invoke-RestMethod -Method Post -Uri "$BaseUrl/api/admin/documents/$id/publish" -TimeoutSec 30 | Out-Null
        } catch {
            Write-Warning "re-publish failed for $id : $($_.Exception.Message)"
        }
    }
    $after = Sql "select (select count(*) from documents where status = 'published'), (select count(*) from searchable_chunks);"
    Write-Host "  ingest: $ingestSeconds s, corpus after: $after" -ForegroundColor DarkGray
}

# -- latency + index size ---------------------------------------------------
Write-Host "  measuring latency ($Runs samples per question)..." -ForegroundColor DarkGray
$benchOut = Join-Path $env:TEMP 'bloo-bench.json'
& uv run python -m bloo.eval.bench --runs $Runs --base-url $BaseUrl --json --out $benchOut 2>$null | Out-Null
if ($LASTEXITCODE -ne 0 -or -not (Test-Path $benchOut)) { throw 'benchmark run failed' }
$bench = Get-Content $benchOut -Raw | ConvertFrom-Json

$hostCpu = (Get-CimInstance Win32_Processor | Select-Object -First 1).Name
$hostRam = [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB, 1)
$commit = (& git rev-parse --short HEAD).Trim()
$now = [DateTime]::UtcNow.ToString("yyyy-MM-dd HH:mm 'UTC'", [Globalization.CultureInfo]::InvariantCulture)
$model = (Get-Content '.env' -ErrorAction SilentlyContinue |
    Where-Object { $_ -match '^LLM_MODEL=' } |
    Select-Object -First 1) -replace '^LLM_MODEL=', ''
if (-not $model) { $model = 'not configured' }

function Row([string]$name, $idle, $peak) {
    $idleText = if ($null -eq $idle) { 'n/a' } else { "{0:N1}" -f $idle }
    $peakText = if ($null -eq $peak) { 'n/a' } else { "{0:N1}" -f $peak }
    return "| $name | $idleText | $peakText |"
}

$ramRows = @()
$ramRows += Row 'Postgres (`blooai-db` container)' $idleDb $peakDb
if ($appContainer) {
    $ramRows += Row 'App + worker (`blooai-app` container)' $idleApp $peakApp
} else {
    $ramRows += Row 'API (host process)' $idleLocal.Api $peakApi
    $ramRows += Row 'Worker (host process)' $idleLocal.Worker $peakWorker
}
$totalIdle = if ($appContainer) { [double]$idleDb + [double]$idleApp } else { [double]$idleDb + $idleLocal.Api + $idleLocal.Worker }
$totalPeak = if ($appContainer) { [double]$peakDb + [double]$peakApp } else { [double]$peakDb + $peakApi + $peakWorker }
$ramRows += Row '**Total**' $totalIdle $totalPeak

$latencyRows = @()
foreach ($name in @('route','embed','retrieve','prompt','prepare')) {
    $s = $bench.phase_ms.$name
    $latencyRows += "| $name | $($s.p50) | $($s.p95) | $($s.min) | $($s.max) |"
}
$ft = $bench.http_ms.first_token
$tt = $bench.http_ms.total
$latencyRows += "| first token (SSE) | $($ft.p50) | $($ft.p95) | $($ft.min) | $($ft.max) |"
$latencyRows += "| total (SSE) | $($tt.p50) | $($tt.p95) | $($tt.min) | $($tt.max) |"

$chunksMB = [math]::Round($chunksBytes / 1MB, 2)
$docsMB = [math]::Round($documentsBytes / 1MB, 2)
$dbMB = [math]::Round($databaseBytes / 1MB, 2)

$template = @'
# Benchmarks

Measured on the local demo stack. Every number below was produced by
`scripts\bench.ps1`; there are no estimates or placeholders.

- Date: __DATE__
- Commit: `__COMMIT__`
- Host: __HOSTCPU__, __HOSTRAM__ GB RAM
- Corpus: __DOCS__ published documents, __CHUNKS__ chunks
- LLM: __MODEL__ via NVIDIA NIM (network latency dominates first token)
- Runs: __RUNS__ samples per question for route/embed/retrieve/prompt, 8 questions x __SSERUNS__ samples for SSE
__INGEST__

## RAM

| Component | Idle (MB) | Peak during ingest (MB) |
|---|---:|---:|
__RAMROWS__

__RAMNOTE__

## Latency

All values in milliseconds. `route` is the THX-01 decision call, `embed` the
bge-small query embedding, `retrieve` the single hybrid SQL statement (dense +
lexical + RRF fusion), `prompt` the prompt assembly, and `prepare` the real
concurrent route+retrieve path. `first token` and `total` are measured over
SSE against `/api/chat` and include the model call.

| Phase | p50 | p95 | min | max |
|---|---:|---:|---:|---:|
__LATENCYROWS__

There is no separate rerank stage in this design. Dense and lexical candidates
are fused by Reciprocal Rank Fusion inside the retrieval SQL, so rerank cost is
included in `retrieve` rather than reported as a separate row.

## Index size

| Relation | Size |
|---|---:|
| `chunks` (table + indexes + TOAST) | __CHUNKSMB__ MB |
| `documents` (table + indexes + TOAST) | __DOCSMB__ MB |
| Whole database | __DBMB__ MB |

Index size is measured on the seeded corpus before the re-ingest stress pass,
so it describes the demo database, not the temporary duplicate versions that
re-ingest leaves behind.

## Notes

- The free NVIDIA NIM tier is rate limited (40 rpm). The client retries 429/503
  with `Retry-After`; an occasional retry inflates the first-token p95.
- Retrieval is fast relative to generation: the model call, not Postgres, sets
  the p95 for total latency.
- Peak ingest RAM covers parsing, chunking and embedding of every seed document
  in one worker pass.
'@

$ingestLine = if ($null -ne $ingestSeconds) { "- Re-ingest of the whole corpus: $ingestSeconds s" } else { '- Re-ingest skipped (-SkipIngest)' }
$ramNote = if ($appContainer) {
    'Both containers were measured with `docker stats --no-stream`.'
} else {
    'The app and worker ran as host processes for this measurement (dev mode). Start the full container stack with `scripts\upgrade.ps1` to measure `blooai-app` instead; the same rows are then reported from `docker stats`.'
}
$sseruns = [math]::Min($Runs, 3)

$md = $template.
    Replace('__DATE__', $now).
    Replace('__COMMIT__', $commit).
    Replace('__HOSTCPU__', $hostCpu).
    Replace('__HOSTRAM__', [string]$hostRam).
    Replace('__DOCS__', [string]$docCount).
    Replace('__CHUNKS__', [string]$chunkCount).
    Replace('__MODEL__', [string]$model).
    Replace('__RUNS__', [string]$Runs).
    Replace('__SSERUNS__', [string]$sseruns).
    Replace('__INGEST__', $ingestLine).
    Replace('__RAMROWS__', ($ramRows -join "`n")).
    Replace('__RAMNOTE__', $ramNote).
    Replace('__LATENCYROWS__', ($latencyRows -join "`n")).
    Replace('__CHUNKSMB__', [string]$chunksMB).
    Replace('__DOCSMB__', [string]$docsMB).
    Replace('__DBMB__', [string]$dbMB)

$out = Join-Path $repo 'docs/BENCHMARKS.md'
Set-Content -Path $out -Value $md -Encoding utf8
Write-Host "`n  wrote $out" -ForegroundColor Green
Write-Host $md