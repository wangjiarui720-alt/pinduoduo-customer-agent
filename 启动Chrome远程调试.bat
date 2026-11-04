@echo off
chcp 65001 >nul
title 拼多多客服 - Chrome 远程调试模式

echo ========================================
echo   拼多多客服 Chrome 远程调试启动器
echo ========================================
echo.

:: 查找 Chrome 路径
set CHROME_PATH=""
if exist "C:\Program Files\Google\Chrome\Application\chrome.exe" (
    set CHROME_PATH="C:\Program Files\Google\Chrome\Application\chrome.exe"
) else if exist "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe" (
    set CHROME_PATH="C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"
) else if exist "%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe" (
    set CHROME_PATH="%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"
) else (
    echo [错误] 找不到 Chrome，请手动安装到默认路径
    pause
    exit /b 1
)

echo [信息] Chrome 路径: %CHROME_PATH%
echo [信息] 远程调试端口: 9222
echo.
echo [信息] 正在启动 Chrome...
echo [信息] 启动后请登录拼多多客服后台
echo.

:: 启动 Chrome，带远程调试
start "" %CHROME_PATH% --remote-debugging-port=9222 --user-data-dir="%LOCALAPPDATA%\pdd-cdp-profile" "https://mms.pinduoduo.com/chat-merchant/index.html"

echo [成功] Chrome 已启动
echo [提示] 请在 Chrome 里登录拼多多客服后台
echo [提示] 登录完成后，回到软件点击"连接 CDP"按钮
echo.
pause
