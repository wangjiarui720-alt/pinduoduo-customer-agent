@echo off
setlocal
set "ROOT=%~dp0"
set "PYTHONUTF8=1"
set "PDD_TITAN_REGISTER_SHOPS=*"
rem Force software rendering (--disable-gpu) under Sunlogin/OrayIdd virtual
rem display; set to 1 only on a physical local console that needs GPU.
set "VUTIDE_WEBENGINE_GPU=0"
set "VUTIDE_PAGE_POOL=0"
set "PYTHON=%ROOT%.venv\Scripts\pythonw.exe"

if not exist "%PYTHON%" (
  echo Virtual environment not found: "%PYTHON%"
  exit /b 1
)

cd /d "%ROOT%"
start "" /D "%ROOT%" "%PYTHON%" scripts\run_integrated_reception.py
