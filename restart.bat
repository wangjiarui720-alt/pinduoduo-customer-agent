@echo off
setlocal enabledelayedexpansion
set "ROOT=%~dp0"
cd /d "%ROOT%"

rem === Vutide Agent - graceful restart ===
rem 1) request graceful shutdown via marker file
echo shutdown> "runtime\graceful_shutdown.request"

rem 2) wait for the app to exit (up to 60s)
set /a waited=0
:wait_loop
powershell.exe -NoProfile -Command "Start-Sleep -Seconds 2" >nul
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%ROOT%tools\detect_running_app.ps1" "%ROOT%" >nul 2>&1
if errorlevel 1 (
    set /a waited+=2
    if !waited! geq 60 goto force
    goto wait_loop
)

rem 3) start a fresh instance
call "%ROOT%start_all.bat"
echo [OK] Graceful restart completed.
exit /b 0

:force
echo [WARN] App did not exit within 60s. Reboot the computer and run start_all.bat.
exit /b 1
