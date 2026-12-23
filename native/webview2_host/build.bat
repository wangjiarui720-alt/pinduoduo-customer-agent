@echo off
setlocal enabledelayedexpansion
rem Build the WebView2 host (self-contained, no .NET runtime needed at runtime).
rem Output: native\webview2_host\bin\publish\WebView2Host.exe
rem Requires .NET 8 SDK.
cd /d "%~dp0"

set "DOTNET="
if exist "%USERPROFILE%\.dotnet\dotnet.exe" set "DOTNET=%USERPROFILE%\.dotnet\dotnet.exe"
if not defined DOTNET where dotnet >nul 2>&1 && set "DOTNET=dotnet"
if not defined DOTNET (
    echo [ERROR] .NET 8 SDK not found. Install from https://dotnet.microsoft.com/download/dotnet/8.0
    echo         or run the dotnet-install script into %%USERPROFILE%%\.dotnet
    exit /b 1
)

echo [OK] Building WebView2 host (self-contained) with %DOTNET% ...
"%DOTNET%" publish -c Release -r win-x64 --self-contained true -o bin\publish
if errorlevel 1 (
    echo [ERROR] Build failed.
    exit /b 1
)

echo [OK] Built to %~dp0bin\publish\WebView2Host.exe
exit /b 0
