@echo off
setlocal
set "ROOT=%~dp0"
set "PYTHONUTF8=1"
set "PDD_TITAN_REGISTER_SHOPS=*"
set "PYTHON=%ROOT%.venv\Scripts\pythonw.exe"

if not exist "%PYTHON%" (
  echo Virtual environment not found: "%PYTHON%"
  exit /b 1
)

cd /d "%ROOT%"
start "" /D "%ROOT%" "%PYTHON%" scripts\run_integrated_reception.py
