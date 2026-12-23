"""打包 vutide-lite 为「解压即用」的自包含目录（对齐 OneDesk AI 免安装体验）。

产出 dist/vutide-lite/，包含：
  - python/           便携 Python 3.11（完整解释器 + site-packages，免装 Python）
  - native/webview2_host/bin/publish/  自包含 WebView2 宿主（免装 .NET）
  - 应用代码 + 启动.bat
目标机器只需 WebView2 Runtime（Win10/11 大多预装，缺失时应用会提示安装链接）。

用法：python scripts/package.py
"""
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist" / "vutide-lite"
PYBASE = Path(os.environ.get("PYTHON_BASE", r"C:\Program Files\Python311"))
VENV_SP = ROOT / ".venv" / "Lib" / "site-packages"
HOST_DIR = ROOT / "native" / "webview2_host"

# 不进入交付包的目录（开发态/运行态数据）。
EXCLUDE_DIRS = {
    ".git", ".venv", "runtime", "temp", "dist", "logs", "__pycache__",
    ".codebuddy", ".idea", ".vscode", "chroma_db", "node_modules",
    "native/webview2_host/obj", "native/webview2_host/bin/Release",
    "%SystemDrive%",  # 某依赖误建的字面量目录（Windows 缓存残留），非应用内容
}

# 不进入交付包的根级文件：config.json 含开发者 API Key（交给 config.example.json），
# 其余是运行态日志/审计数据。
EXCLUDE_FILES = {"config.json", "@AutomationLog.txt", "audit_labels.txt"}

LAUNCHER = """@echo off
setlocal enabledelayedexpansion
set "ROOT=%~dp0"
cd /d "%ROOT%"

set "PDD_TITAN_REGISTER_SHOPS=*"
set "VUTIDE_WEBENGINE_GPU=0"
set "VUTIDE_PAGE_POOL=0"
set "VUTIDE_WEBVIEW2_ENABLED=1"
set "NO_PROXY=%NO_PROXY%,api.deepseek.com,.deepseek.com,.jinritemai.com,.douyin.com,.pstatp.com,.byteimg.com,.snssdk.com,.bytecdn.cn,.iesdouyin.com"
set "PDD_JEV_API_BASE=https://43.143.48.9/typesafe"
if defined TYPESAFE_API_KEY (set "PDD_JEV_ENABLED=1") else (set "PDD_JEV_ENABLED=0")

start "" "%ROOT%python\\pythonw.exe" -X utf8 app.py
exit /b 0
"""


def _copy_tree(src: Path, dst: Path, rel: Path = Path()):
    for item in src.iterdir():
        rel_path = (rel / item.name).as_posix()
        if rel_path in EXCLUDE_DIRS:
            continue
        if item.is_dir():
            if item.name == "__pycache__":
                continue
            _copy_tree(item, dst / item.name, rel / item.name)
        else:
            if item.name in EXCLUDE_FILES and not rel.parts:
                continue
            dst.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, dst / item.name)


def main():
    # 1) 构建自包含宿主。
    print("[1/4] building WebView2 host ...")
    subprocess.run(["cmd", "/c", "build.bat"], cwd=str(HOST_DIR), check=True)

    # 2) 清空并重建 dist。
    if DIST.exists():
        shutil.rmtree(DIST)
    DIST.mkdir(parents=True)

    # 3) 拷贝应用代码。
    print("[2/4] copying app code ...")
    _copy_tree(ROOT, DIST)

    # 4) 拷贝便携 Python（完整解释器 + site-packages）。
    print("[3/4] copying portable Python ...")
    _copy_tree(PYBASE, DIST / "python")
    _copy_tree(VENV_SP, DIST / "python" / "Lib" / "site-packages")

    # 5) 写启动器。
    (DIST / "启动.bat").write_text(LAUNCHER, encoding="ascii")

    print(f"[4/4] done -> {DIST}")


if __name__ == "__main__":
    main()
