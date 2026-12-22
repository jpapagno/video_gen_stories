param(
    [Parameter(Mandatory)] [string] $RunFolder,
    [int] $PreviousCoordinatorId
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repo '.venv\Scripts\python.exe'
$comparison = Join-Path $PSScriptRoot 'compare_sleep_stories.py'
$run = (Resolve-Path -LiteralPath $RunFolder).Path
Set-Location -LiteralPath $repo

function Get-DesktopPipeline {
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object { $_.CommandLine -match 'run_pipeline\.py --handoff\s+desktop\s*$' }
}

function Write-ProgressLog([string] $Message) {
    "$(Get-Date -Format o) $Message" | Add-Content -LiteralPath (Join-Path $run 'workflow.log')
}

$restart = $false
try {
    Write-ProgressLog 'Waiting for model downloads before reserving the GPU.'
    if ($PreviousCoordinatorId -and (Get-Process -Id $PreviousCoordinatorId -ErrorAction SilentlyContinue)) {
        Wait-Process -Id $PreviousCoordinatorId -Timeout 900
    }
    $downloads = 'muse-q8', 'muse-q4', 'deepseek'
    $deadline = (Get-Date).AddMinutes(35)
    do {
        $pending = @($downloads | Where-Object {
            [string](Get-Content -LiteralPath (Join-Path $run "$_-download.out") -Raw) -notmatch '\.gguf\s*$'
        })
        if (!$pending.Count) { break }
        Start-Sleep -Seconds 10
    } while ((Get-Date) -lt $deadline)
    if ($pending.Count) {
        Write-ProgressLog "Download deadline reached for $($pending -join ', '). The preflight will record missing models."
    }

    $pipeline = @(Get-DesktopPipeline)
    if (!$pipeline.Count) { throw 'Could not find the running desktop pipeline to pause.' }
    $root = @($pipeline | Where-Object { $_.ParentProcessId -notin $pipeline.ProcessId })
    if ($root.Count -ne 1) { throw 'Expected one desktop pipeline process tree.' }
    $processes = @(Get-CimInstance Win32_Process)
    $allowed = @($root.ProcessId)
    do {
        $count = $allowed.Count
        $allowed += @($processes | Where-Object {
            $_.ParentProcessId -in $allowed -and $_.ProcessId -notin $allowed
        } | ForEach-Object ProcessId)
    } while ($allowed.Count -gt $count)
    Write-ProgressLog "Pausing desktop pipeline PID $($root.ProcessId) with Ctrl+C."
    & $python $comparison interrupt $run $root.ProcessId @allowed
    if ($LASTEXITCODE) { throw 'The pipeline console could not be interrupted safely.' }
    $restart = $true

    $deadline = (Get-Date).AddSeconds(60)
    while (@(Get-DesktopPipeline).Count) {
        if ((Get-Date) -ge $deadline) { throw 'The desktop pipeline did not exit after Ctrl+C.' }
        Start-Sleep -Seconds 2
    }
    Write-ProgressLog 'Pipeline paused. Starting preflight and draft generation.'
    & $python $comparison generate $run
    if ($LASTEXITCODE) { throw 'Comparison exited with an error. See the manifest and model logs.' }
    Write-ProgressLog 'Draft generation finished.'
} catch {
    Write-ProgressLog $_.Exception.Message
    if (!(Test-Path -LiteralPath (Join-Path $run 'manifest.json'))) {
        @{status = 'failed'; error = $_.Exception.Message} | ConvertTo-Json |
            Set-Content -LiteralPath (Join-Path $run 'manifest.json') -Encoding utf8NoBOM
    }
    throw
} finally {
    if ($restart -and !@(Get-DesktopPipeline).Count) {
        $restartLog = "desktop-resumed-$(Get-Date -Format yyyyMMdd-HHmmss)"
        $process = Start-Process -FilePath $python -ArgumentList @('-u', 'run_pipeline.py', '--handoff', 'desktop') `
            -WorkingDirectory $repo -WindowStyle Hidden -PassThru `
            -RedirectStandardOutput (Join-Path $run "$restartLog.stdout.log") `
            -RedirectStandardError (Join-Path $run "$restartLog.stderr.log")
        Write-ProgressLog "Restarted desktop pipeline with PID $($process.Id). Logs: $restartLog."
    }
    New-Item -ItemType File -Path (Join-Path $run 'workflow-finished.flag') -Force | Out-Null
}
