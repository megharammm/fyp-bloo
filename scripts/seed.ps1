# Bloo AI - seed the demo corpus in one command.
#   1. sync content/seed into the index
#   2. wait for the ingest worker
#   3. publish every seed document (only published documents are answerable)
#   4. print what landed
#
# Safe to re-run: unchanged files are skipped and already-published documents
# are left alone. Documents that were uploaded by hand are never published here.

[CmdletBinding()]
param(
    [string]$BaseUrl = 'http://127.0.0.1:27810',
    [switch]$SkipPublish,
    [int]$TimeoutSeconds = 300
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo

$seed = Join-Path $repo 'content/seed'
if (-not (Test-Path $seed)) { throw "Missing content/seed" }

$files = Get-ChildItem -Path $seed -Recurse -File -Include *.pdf, *.docx, *.html, *.md, *.txt |
    Where-Object { $_.Name -notin @('README.md', 'manifest.json') }
Write-Host "seed corpus: $($files.Count) files" -ForegroundColor Cyan
if ($files.Count -eq 0) {
    Write-Warning 'No seed files yet. Drop PDFs into content/seed and re-run.'
    exit 0
}

function Get-Documents {
    $response = Invoke-RestMethod -Method Get -Uri "$BaseUrl/api/admin/documents?limit=200" -TimeoutSec 30
    return @($response.documents)
}

Write-Host 'syncing content...' -ForegroundColor DarkGray
try {
    $sync = Invoke-RestMethod -Method Post -Uri "$BaseUrl/api/admin/sync" -TimeoutSec 120
    $sync | ConvertTo-Json -Depth 5 | Write-Host
} catch {
    Write-Warning "sync failed: $($_.Exception.Message)"
    Write-Host 'Is the app running?  scripts\upgrade.ps1  (or  make full )' -ForegroundColor DarkGray
    exit 1
}

Write-Host 'waiting for ingestion...' -ForegroundColor DarkGray
$deadline = (Get-Date).AddSeconds($TimeoutSeconds)
do {
    Start-Sleep -Seconds 2
    $docs = Get-Documents
    $processing = @($docs | Where-Object { $_.status -eq 'processing' }).Count
} while ($processing -gt 0 -and (Get-Date) -lt $deadline)

if ($processing -gt 0) {
    Write-Warning "$processing document(s) are still processing after $TimeoutSeconds s. Check: docker logs blooai-app"
    exit 1
}

$failed = @($docs | Where-Object { $_.status -eq 'failed' })
if ($failed.Count -gt 0) {
    Write-Host 'ingestion failed for:' -ForegroundColor Red
    $failed | ForEach-Object { Write-Host ("  {0}: {1}" -f $_.title, $_.error) -ForegroundColor Red }
    exit 1
}

$seedDocs = @($docs | Where-Object { $_.source_path -like 'seed/*' -and $_.status -ne 'archived' })
if ($seedDocs.Count -eq 0) {
    Write-Warning 'Sync reported no seed documents. Is content/seed inside the image?'
    exit 1
}

if (-not $SkipPublish) {
    $ready = @($seedDocs | Where-Object { $_.status -eq 'ready' })
    foreach ($doc in $ready) {
        try {
            Invoke-RestMethod -Method Post -Uri "$BaseUrl/api/admin/documents/$($doc.id)/publish" -TimeoutSec 30 | Out-Null
        } catch {
            Write-Warning "publish $($doc.title) failed: $($_.Exception.Message)"
            exit 1
        }
    }
    if ($ready.Count -gt 0) {
        Write-Host "published $($ready.Count) document(s)" -ForegroundColor Green
    }
}

$final = Get-Documents | Where-Object { $_.source_path -like 'seed/*' -and $_.status -ne 'archived' }
$published = @($final | Where-Object { $_.status -eq 'published' })
$chunks = ($final | Measure-Object -Property chunks -Sum).Sum
$final |
    Sort-Object title |
    Format-Table title, status, chunks, version -AutoSize |
    Out-String |
    Write-Host

Write-Host ("seed ready: {0} published documents, {1} chunks" -f $published.Count, $chunks) -ForegroundColor Green
if ($published.Count -ne $final.Count) {
    Write-Warning 'Some seed documents are not published; the chat cannot answer from them.'
    exit 1
}