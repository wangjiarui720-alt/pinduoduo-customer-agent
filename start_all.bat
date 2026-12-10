@echo off
setlocal enabledelayedexpansion
set "ROOT=%~dp0"
cd /d "%ROOT%"

rem === Doubao Customer Agent - start script ===
rem 1) Enable Titan business registration for ALL current/future shops
rem 2) Detect an already running app instance to avoid duplicates
rem 3) Launch pythonw.exe app.py (no console window; logs -> logs\app.log)

set "PDD_TITAN_REGISTER_SHOPS=*"
rem Force software rendering (--disable-gpu): this host's GPU cannot run
rem WebEngine hardware rendering (renderer crashes even after reboot).
set "VUTIDE_WEBENGINE_GPU=0"
rem Page pool: park idle RUNNING stores after 3 min, re-probe after 3 min
rem (bounded renderer count; software rendering already avoids render_dead).
set "VUTIDE_PAGE_POOL_PARK_IDLE=180"
set "VUTIDE_PAGE_POOL_PROBE=180"
rem Bypass the (possibly stopped) local proxy for DeepSeek: the API is
rem directly reachable, so route it outside HTTPS_PROXY.
set "NO_PROXY=%NO_PROXY%,api.deepseek.com,.deepseek.com"
rem JEV (TypeSafe System One) is enabled only when the key is supplied by the
rem user/system environment. Never store the credential in this script.
rem 自建 TypeSafe 接口地址（非公网 api.typesafe.ai）。
set "PDD_JEV_API_BASE=https://43.143.48.9/typesafe"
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
