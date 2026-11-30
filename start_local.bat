@echo off
setlocal
set "ROOT=%~dp0"
set "PYTHONUTF8=1"
set "PDD_TITAN_REGISTER_SHOPS=*"
rem 向日葵/OrayIdd 虚拟显示适配器下 WebEngine 渲染进程会崩（render_dead exit=5），
rem 强制软件渲染（--disable-gpu）；本地物理控制台需要 GPU 时改回 1。
set "VUTIDE_WEBENGINE_GPU=0"
set "PYTHON=%ROOT%.venv\Scripts\pythonw.exe"

if not exist "%PYTHON%" (
  echo Virtual environment not found: "%PYTHON%"
  exit /b 1
)

cd /d "%ROOT%"
start "" /D "%ROOT%" "%PYTHON%" scripts\run_integrated_reception.py
