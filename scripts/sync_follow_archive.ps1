[CmdletBinding()]
param(
    [string]$IdentityCapture,
    [string]$FiddlerExecAction,
    [string]$NasHost,
    [string]$NasDirectory,
    [string]$MainOrigin,
    [string]$TaogubaUrl
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$archive = Join-Path $repo 'data/follow_archive'
$inbox = Join-Path $archive 'inbox'
$site = Join-Path $archive 'site'
$coverage = Join-Path $archive 'image-coverage.json'
$env:PYTHONPATH = Join-Path $repo 'src'
$env:PYTHONUTF8 = '1'

function Invoke-FollowCommand {
    & python -m tidewatch.follow_archive --database (Join-Path $archive 'archive.sqlite3') --site $site @args
    if ($LASTEXITCODE -ne 0) { throw "Follow archive command failed ($LASTEXITCODE)" }
}

function Copy-FiddlerDumpToInbox {
    param([string]$CaptureFile)
    $digest = (Get-FileHash -LiteralPath $CaptureFile -Algorithm SHA256).Hash.ToLowerInvariant()
    $destination = Join-Path $inbox "fiddler-$digest.saz"
    if (!(Test-Path -LiteralPath $destination)) {
        $pending = "$destination.pending"
        Copy-Item -LiteralPath $CaptureFile -Destination $pending
        if ((Get-FileHash -LiteralPath $pending -Algorithm SHA256).Hash.ToLowerInvariant() -ne $digest) {
            throw 'Capture changed during export. The original is still on disk.'
        }
        Move-Item -LiteralPath $pending -Destination $destination
    }
    if ((Get-FileHash -LiteralPath $destination -Algorithm SHA256).Hash.ToLowerInvariant() -ne $digest) {
        throw 'Existing capture copy failed verification.'
    }
}

$mutex = [System.Threading.Mutex]::new($false, 'Local\TidewatchFollowArchiveSync')
$locked = $false
try {
    try { $locked = $mutex.WaitOne(0) }
    catch [System.Threading.AbandonedMutexException] { $locked = $true }
    if (!$locked) { throw 'Follow archive sync is already running.' }
    New-Item -Path $inbox -ItemType Directory -Force | Out-Null
    if ($FiddlerExecAction) {
        $fiddler = @(Get-Process -Name Fiddler -ErrorAction SilentlyContinue)
        if ($fiddler.Count -eq 1 -and $fiddler[0].Responding) {
            $documents = [Environment]::GetFolderPath('MyDocuments')
            $dump = Join-Path $documents 'Fiddler2/Captures/dump.saz'
            $previousWrite = [datetime]::MinValue
            if (Test-Path -LiteralPath $dump) {
                $previousWrite = (Get-Item -LiteralPath $dump).LastWriteTimeUtc
                Copy-FiddlerDumpToInbox $dump
            }
            & $FiddlerExecAction dump
            for ($attempt = 0; $attempt -lt 15; $attempt++) {
                Start-Sleep -Seconds 1
                $saved = Get-Item -LiteralPath $dump -ErrorAction SilentlyContinue
                if ($saved -and $saved.LastWriteTimeUtc -gt $previousWrite) {
                    try {
                        $zip = [IO.Compression.ZipFile]::OpenRead($dump)
                        $zip.Dispose()
                    } catch [IO.IOException], [IO.InvalidDataException] {
                        continue
                    }
                    Copy-FiddlerDumpToInbox $dump
                    break
                }
            }
        } else {
            Write-Output 'Fiddler export skipped. Expected one responsive instance.'
        }
    }
    $syncOptions = @()
    if ($IdentityCapture) { $syncOptions = @('--identity-capture', $IdentityCapture) }
    & python -m tidewatch.follow_archive --database (Join-Path $archive 'archive.sqlite3') --site $site sync-captures --defer-build @syncOptions
    $importExitCode = $LASTEXITCODE
    $dirty = Join-Path $archive 'follow-build.pending'
    $receipt = Join-Path $archive 'nas-publish/receipt.txt'
    $last = Get-Item -LiteralPath $coverage -ErrorAction SilentlyContinue
    if ($importExitCode -eq 0 -and $last -and $last.LastWriteTime -gt (Get-Date).AddHours(-12) -and
        !(Test-Path -LiteralPath $dirty) -and (Test-Path -LiteralPath (Join-Path $site 'index.html')) -and
        (!$NasHost -or (Test-Path -LiteralPath $receipt)) -and
        !(Select-String -LiteralPath $coverage -SimpleMatch 'download_failed' -Quiet)) {
        Write-Output 'No new reports. Skipping full image scan and rendering.'
        return
    }
    Invoke-FollowCommand backfill-images (Join-Path $archive 'input') $inbox --report $coverage
    Invoke-FollowCommand build
    if ($NasHost) {
        if (!$NasDirectory -or !$MainOrigin -or !$TaogubaUrl) {
            throw 'NAS publishing requires NasDirectory, MainOrigin and TaogubaUrl.'
        }
        $stage = Join-Path $archive 'nas-publish'
        New-Item -Path $stage -ItemType Directory -Force | Out-Null
        $shellFile = Join-Path $stage 'main.html'
        $output = Join-Path $stage 'follow'
        Invoke-WebRequest -Uri $MainOrigin -OutFile $shellFile
        Invoke-FollowCommand integrate --output $output --tidewatch-home $shellFile --main-origin $MainOrigin --taoguba-url $TaogubaUrl
        & python (Join-Path $repo 'scripts/publish_follow_archive.py') $output --host $NasHost --root $NasDirectory --receipt (Join-Path $stage "receipt.txt")
        if ($LASTEXITCODE -ne 0) { throw "NAS publish failed ($LASTEXITCODE)" }
    }
    if ($NasHost -and $importExitCode -eq 0 -and (Test-Path -LiteralPath $dirty)) {
        Move-Item -LiteralPath $dirty -Destination (Join-Path $archive 'follow-build.done') -Force
    }
    if ($importExitCode -ne 0) { throw "One or more captures could not be imported. Inspect the output above." }
} finally {
    if ($locked) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
