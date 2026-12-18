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
    while ($deadline.Elapsed.TotalSeconds -lt 40) {
        foreach ($e in @(Get-Event -SourceIdentifier $id -ErrorAction SilentlyContinue)) {
            $path = $e.SourceEventArgs.FullPath
            if ($path -match '[\\/]maw-startup-probe-(\d+)-[^\\/]+[\\/](python-entry|launcher-ready)$' -and
                [int]$Matches[1] -eq $started.Id) {
                $marks[$Matches[2]] = Split-Path -Parent $path
            }
            Remove-Event -EventIdentifier $e.EventIdentifier
        }
        if (-not $worker) {
            $worker = Get-CimInstance Win32_Process -Filter "ParentProcessId=$($started.Id)" |
                Where-Object { $_.ExecutablePath -eq $exe } | Select-Object -First 1
        }
        $started.Refresh()
        if ($started.HasExited -and $marks.ContainsKey('launcher-ready') -and $worker) { break }
        Start-Sleep -Milliseconds 200
    }
    if (-not $started.HasExited -or $started.ExitCode -ne 0 -or -not $worker -or
        -not $marks.ContainsKey('python-entry') -or -not $marks.ContainsKey('launcher-ready') -or
        $marks['python-entry'] -ne $marks['launcher-ready']) {
        throw 'No completed same-image handshake with real Launcher bridge readiness.'
    }
    $alive = Get-Process -Id $worker.ProcessId
    if ($alive.Path -ne $exe) { throw 'The Launcher worker is not the packaged executable.' }
    [ordered]@{supervisorPid=$started.Id; workerPid=$worker.ProcessId; executableSha256=(Get-FileHash -LiteralPath $exe).Hash; readiness='python-entry + launcher-ready'} | ConvertTo-Json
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
