param([Parameter(Mandatory)][string]$ExePath)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$exe = (Resolve-Path -LiteralPath $ExePath).Path
$tmp = New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) ("maw-native-smoke-" + [guid]::NewGuid()))
$oldTemp = $env:TEMP
$oldTmp = $env:TMP
$watch = [IO.FileSystemWatcher]::new($tmp.FullName)
$watch.IncludeSubdirectories = $true
$id = 'MAWStartupCreated'
$null = Register-ObjectEvent -InputObject $watch -EventName Created -SourceIdentifier $id
$watch.EnableRaisingEvents = $true
$started = $null
$worker = $null
try {
    if (Test-Path Env:MAW_STARTUP_PROBE_DIR) { throw 'Smoke must not bypass the supervisor.' }
    $env:TEMP = $env:TMP = $tmp.FullName
    $started = Start-Process -FilePath $exe -PassThru
    $deadline = [Diagnostics.Stopwatch]::StartNew()
    $marks = @{}
    $attemptSeen = $false
    $workerCimError = $null
    while ($deadline.Elapsed.TotalSeconds -lt 40) {
        foreach ($e in @(Get-Event -SourceIdentifier $id -ErrorAction SilentlyContinue)) {
            $path = $e.SourceEventArgs.FullPath
            if ($path -match '[\\/]maw-startup-probe-(\d+)-[^\\/]+[\\/](python-entry|webview-starting|launcher-page-loaded|launcher-ready|launcher-init-error)$' -and
                [int]$Matches[1] -eq $started.Id) {
                $marks[$Matches[2]] = Split-Path -Parent $path
            }
            Remove-Event -EventIdentifier $e.EventIdentifier
        }
        foreach ($attempt in @(Get-ChildItem -LiteralPath $tmp.FullName -Directory -Filter "maw-startup-probe-$($started.Id)-*")) {
            $attemptSeen = $true
            foreach ($mark in @('python-entry', 'webview-starting', 'launcher-page-loaded', 'launcher-ready', 'launcher-init-error')) {
                if (Test-Path -LiteralPath (Join-Path $attempt.FullName $mark) -PathType Leaf) {
                    $marks[$mark] = $attempt.FullName
                }
            }
        }
        if (-not $worker) {
            try {
                $worker = Get-CimInstance Win32_Process -Filter "ParentProcessId=$($started.Id)" |
                    Where-Object { $_.ExecutablePath -eq $exe } | Select-Object -First 1
            } catch {
                $workerCimError = $_.Exception.Message
            }
        }
        $started.Refresh()
        if ($started.HasExited -and $marks.ContainsKey('launcher-ready') -and $worker) { break }
        Start-Sleep -Milliseconds 200
    }
    $supervisorExit = if ($started.HasExited) { $started.ExitCode } else { 'running' }
    $workerPid = if ($worker) { $worker.ProcessId } else { $null }
    $workerWindow = if ($worker) {
        $observed = Get-Process -Id $worker.ProcessId -ErrorAction SilentlyContinue
        if ($observed) { $observed.MainWindowTitle }
    }
    Write-Host ([ordered]@{
        supervisorPid = $started.Id
        supervisorExit = $supervisorExit
        supervisorWindow = $started.MainWindowTitle
        attemptSeen = ($attemptSeen -or $marks.Count -gt 0)
        observedMarkers = @($marks.Keys | Sort-Object)
        workerPid = $workerPid
        workerWindow = $workerWindow
        workerCimError = $workerCimError
    } | ConvertTo-Json -Compress)
    if (-not $started.HasExited -or $started.ExitCode -ne 0 -or -not $worker -or
        -not $marks.ContainsKey('python-entry') -or -not $marks.ContainsKey('webview-starting') -or
        -not $marks.ContainsKey('launcher-page-loaded') -or -not $marks.ContainsKey('launcher-ready') -or
        $marks['python-entry'] -ne $marks['launcher-ready']) {
        throw 'No completed same-image handshake with real Launcher bridge readiness.'
    }
    foreach ($mark in @('python-entry', 'webview-starting', 'launcher-page-loaded')) {
        if ($marks[$mark] -ne $marks['launcher-ready']) {
            throw 'Startup milestones came from different attempts.'
        }
    }
    $alive = Get-Process -Id $worker.ProcessId
    if ($alive.Path -ne $exe) { throw 'The Launcher worker is not the packaged executable.' }
    [ordered]@{supervisorPid=$started.Id; workerPid=$worker.ProcessId; executableSha256=(Get-FileHash -LiteralPath $exe).Hash; readiness='python-entry + webview-starting + launcher-page-loaded + launcher-ready'} | ConvertTo-Json
}
finally {
    $watch.Dispose()
    Unregister-Event -SourceIdentifier $id
    Remove-Event -SourceIdentifier $id -ErrorAction SilentlyContinue
    $env:TEMP = $oldTemp
    $env:TMP = $oldTmp
    if ($started) {
        # Only terminate this disposable smoke process tree.
        if (-not $started.HasExited) { $null = taskkill.exe /F /T /PID $started.Id 2>&1 }
        if ($worker) {
            $left = Get-Process -Id $worker.ProcessId -ErrorAction SilentlyContinue
            if ($left -and $left.Path -eq $exe) { Stop-Process -Id $left.Id -Force -ErrorAction SilentlyContinue }
        }
    }
    Remove-Item -LiteralPath $tmp.FullName -Force -Recurse -ErrorAction SilentlyContinue
}
