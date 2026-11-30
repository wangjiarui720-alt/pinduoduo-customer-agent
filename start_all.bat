@echo off
setlocal enabledelayedexpansion
set "ROOT=%~dp0"
cd /d "%ROOT%"

rem === Doubao Customer Agent - start script ===
rem 1) Enable Titan business registration for ALL current/future shops
rem 2) Detect an already running app instance to avoid duplicates
rem 3) Launch pythonw.exe app.py (no console window; logs -> logs\app.log)

set "PDD_TITAN_REGISTER_SHOPS=*"
rem 向日葵/OrayIdd 虚拟显示适配器下 WebEngine 渲染进程会崩（render_dead exit=5），
rem 强制软件渲染（--disable-gpu）；本地物理控制台需要 GPU 时改回 1。
set "VUTIDE_WEBENGINE_GPU=0"
rem JEV (TypeSafe System One) is enabled only when the key is supplied by the
rem user/system environment. Never store the credential in this script.
if defined TYPESAFE_API_KEY (
    set "PDD_JEV_ENABLED=1"
) else (
    set "PDD_JEV_ENABLED=0"
    echo [WARN] TYPESAFE_API_KEY is not set; JEV gate will stay unavailable.
)

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%ROOT%tools\detect_running_app.ps1" "%ROOT%" >nul 2>&1
if errorlevel 1 (
    echo [WARN] App is already running. Not starting a duplicate.
    echo Stop the existing instance first if you want a restart.
    goto end_script
)

:start_app
echo [OK] Starting app with Titan registration for all current/future shops.
echo PDD_TITAN_REGISTER_SHOPS=%PDD_TITAN_REGISTER_SHOPS%
start "" "%ROOT%.venv\Scripts\pythonw.exe" "%ROOT%app.py"
echo [OK] App launched. Logs: logs\app.log

:end_script
exit /b 0
