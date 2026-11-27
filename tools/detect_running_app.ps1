# Read-only duplicate-instance probe for start_all.bat.
# Exit code 1 means a matching app process is already running; 0 means it is
# safe for the launcher to request a start.  The app's named mutex is the
# authoritative check.  Win32_Process is only a compatibility fallback for
# an older instance that predates the mutex guard or when the mutex probe is
# unavailable.
foreach ($mutexName in @('Global\VutideLiteSingleInstance_v1', 'Global\VutideCustomerAgentSingleInstance')) {
    try {
        $mutex = [System.Threading.Mutex]::OpenExisting($mutexName)
        try { $mutex.Dispose() } catch { }
        exit 1
    }
    catch {
        # Continue with the other supported mutex and the process fallback.
    }
}

$repoRoot = [string]$args[0]
if ([string]::IsNullOrWhiteSpace($repoRoot)) {
    exit 0
}

try {
    $repoRoot = (Resolve-Path -LiteralPath $repoRoot -ErrorAction Stop).Path.TrimEnd('\')
    $expectedPython = Join-Path $repoRoot '.venv\Scripts\pythonw.exe'
    # Windows venv launchers may resolve to the base interpreter in WMI
    # (the .venv pythonw.exe is a py.exe redirector on this machine). Accept
    # that interpreter only when the command line also identifies this repo.
    $runtimeCandidates = @($expectedPython)
    $venvConfig = Join-Path $repoRoot '.venv\pyvenv.cfg'
    if (Test-Path -LiteralPath $venvConfig) {
        $homeLine = Get-Content -LiteralPath $venvConfig -ErrorAction SilentlyContinue |
            Where-Object { $_ -match '^\s*home\s*=\s*(.+?)\s*$' } |
            Select-Object -First 1
        if ($homeLine -and $homeLine -match '^\s*home\s*=\s*(.+?)\s*$') {
            $homePython = Join-Path $Matches[1].Trim() 'pythonw.exe'
            if ($homePython) { $runtimeCandidates += $homePython }
        }
    }
    $processes = Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" -ErrorAction SilentlyContinue

    foreach ($process in @($processes)) {
        $commandLine = [string]$process.CommandLine
        $executablePath = [string]$process.ExecutablePath

        # Match this project's entry or interpreter, not unrelated Python windows.
        $isAppEntry = $commandLine -match '(?i)(^|[\s"/\\])app\.py(?:[\s"]|$)'
        $isProjectPython = -not [string]::IsNullOrWhiteSpace($executablePath) -and
            @($runtimeCandidates | Where-Object { $_ -ieq $executablePath }).Count -gt 0
        $isProjectCommand = $commandLine -match [regex]::Escape($repoRoot)

        if (-not ($isAppEntry -and ($isProjectPython -or $isProjectCommand))) {
            continue
        }
        # WMI can retain a process record after its last thread is gone. Both
        # views must agree on the older, windowless process before ignoring it.
        if ($null -ne $process.ThreadCount -and $process.ThreadCount -eq 0 -and
            $process.CreationDate -is [datetime]) {
            $candidate = $null
            try {
                $candidate = Get-Process -Id $process.ProcessId -ErrorAction Stop
                $created = $process.CreationDate.ToUniversalTime()
                $started = $candidate.StartTime.ToUniversalTime()
                $threads = $candidate.Threads
                if ([Math]::Abs(($created - $started).TotalSeconds) -lt 1 -and
                    ([datetime]::UtcNow - $started).TotalSeconds -ge 30 -and
                    $candidate.MainWindowHandle -eq [IntPtr]::Zero -and
                    $null -ne $threads -and $threads.Count -eq 0) {
                    continue
                }
            }
            catch {
                # A matching record that cannot be verified still blocks startup.
            }
            finally {
                if ($null -ne $candidate) { $candidate.Dispose() }
            }
        }
        exit 1
    }
}
catch {
    # Fail open: the application itself owns the mutex and will reject a
    # duplicate safely.  A launcher probe must never block a valid startup.
}

exit 0
