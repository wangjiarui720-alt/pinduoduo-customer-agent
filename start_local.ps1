$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = Join-Path $repoRoot ".venv\Scripts\pythonw.exe"

if (-not (Test-Path -LiteralPath $python)) {
    Write-Error "Virtual environment not found: $python"
}

Set-Location -LiteralPath $repoRoot
$env:PYTHONUTF8 = "1"
$env:PDD_TITAN_REGISTER_SHOPS = "*"
Start-Process -FilePath $python -ArgumentList "scripts\run_integrated_reception.py" -WorkingDirectory $repoRoot -WindowStyle Hidden
