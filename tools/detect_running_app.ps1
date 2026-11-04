# Read-only duplicate-instance probe for start_all.bat.
# Exit code 1 means a matching app process is already running; 0 means it is
# safe for the launcher to request a start.  The app's named mutex is the
# authoritative check.  Win32_Process is only a compatibility fallback for
# an older instance that predates the mutex guard or when the mutex probe is
# unavailable.
$mutexName = 'Global\VutideCustomerAgentSingleInstance'

try {
    $mutex = [System.Threading.Mutex]::OpenExisting($mutexName)
    try { $mutex.Dispose() } catch { }
    exit 1
}
catch {
    # Mutex not found, inaccessible, or unsupported: continue with the
    # conservative process query below.  Never terminate another process.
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

        # app.py is launched as a relative argument by start_all.bat.  Keep
        # executable-path matching strict so unrelated pythonw processes are
        # never treated as this application.
        $isAppEntry = $commandLine -match '(?i)(^|[\s"/\\])app\.py(?:[\s"]|$)'
        $isProjectPython = -not [string]::IsNullOrWhiteSpace($executablePath) -and
            @($runtimeCandidates | Where-Object { $_ -ieq $executablePath }).Count -gt 0
        $isProjectCommand = $commandLine -match [regex]::Escape($repoRoot)

        if ($isAppEntry -and ($isProjectPython -or $isProjectCommand)) {
            exit 1
        }
    }
}
catch {
    # Fail open: the application itself owns the mutex and will reject a
    # duplicate safely.  A launcher probe must never block a valid startup.
}

exit 0
