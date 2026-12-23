"""打包 vutide-lite 为「解压即用」的自包含目录（对齐 OneDesk AI 免安装体验）。

产出 dist/vutide-lite/，包含：
  - python/           便携 Python 3.11（仅运行时必需的解释器 + site-packages，免装 Python）
  - native/webview2_host/bin/publish/  自包含 WebView2 宿主（免装 .NET）
  - 应用代码 + 启动.bat
目标机器只需 WebView2 Runtime（Win10/11 大多预装，缺失时应用会提示安装链接）。

排除原则：只带走「运行应用必需」的文件，不带开发态/运行态数据和私有店铺数据。
尤其不能带 user_data/（7 家店的浏览器登录态、cookies、扫码目录）与 config.json
（含开发者 DeepSeek API Key）——这两类是隐私泄漏，且 user_data 单独占 ~550MB。

用法：python scripts/package.py
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist" / "vutide-lite"
PYBASE = Path(os.environ.get("PYTHON_BASE", r"C:\Program Files\Python311"))
VENV_SP = ROOT / ".venv" / "Lib" / "site-packages"
HOST_DIR = ROOT / "native" / "webview2_host"

# ---- 应用代码树排除（相对 ROOT 的路径）----
APP_EXCLUDE_DIRS = {
    ".git", ".venv", "runtime", "temp", "dist", "logs", "__pycache__",
    ".codebuddy", ".idea", ".vscode", "chroma_db", "node_modules",
    ".ade",  # Agent 运行时数据库/缓存
    "user_data",  # 店铺浏览器登录态 + cookies + 扫码目录（隐私 + ~550MB）
    "_archive", "docs", "tests", "tools", "site",  # 开发/归档/诊断资料
    "native/webview2_host/obj", "native/webview2_host/bin/Release",
    "%SystemDrive%",  # 某依赖误建的字面量目录（Windows 缓存残留），非应用内容
}
APP_EXCLUDE_FILES = {"config.json", "@AutomationLog.txt", "audit_labels.txt"}

# ---- 便携 Python 排除（相对 PYBASE 的路径；仅保留运行必需）----
PYTHON_EXCLUDE_DIRS = {
    "Doc", "include", "Tools", "Scripts", "tcl", "python.exe.WebView2",
    "libs",
    "Lib/idlelib", "Lib/lib2to3", "Lib/pydoc_data", "Lib/ensurepip",
    "Lib/venv", "Lib/tkinter", "Lib/test",
    # 关键：排除基础 Python 自带的 site-packages，只拷 .venv 的（见步骤 3）。
    # 否则两套 numpy（基础 2.4.6 vs venv 1.26.4）文件混合，导致 pandas 导入失败。
    "Lib/site-packages",
}
PYTHON_EXCLUDE_FILES = {"NEWS.txt"}

# ---- site-packages 排除（相对 VENV_SP 的路径；构建/开发期依赖）----
# 注意：playwright 是生产登录路径（ui/user_ui.py -> Channel/pinduoduo/pdd_login.py）
# 的真实依赖，必须保留；pandas 被 ui/Knowledge_ui.py 使用，也保留。
SP_EXCLUDE_DIRS = {
    "PyInstaller", "_pyinstaller_hooks_contrib", "pip",
}
SP_EXCLUDE_FILES = {"PyWin32.chm"}

LAUNCHER = """@echo off
setlocal enabledelayedexpansion
set "ROOT=%~dp0"
cd /d "%ROOT%"

set "PDD_TITAN_REGISTER_SHOPS=*"
set "VUTIDE_WEBENGINE_GPU=0"
set "VUTIDE_PAGE_POOL=0"
set "VUTIDE_WEBVIEW2_ENABLED=1"
rem Bypass the local proxy for DeepSeek and Douyin/Feige login pages.
rem Guard NO_PROXY with `if defined` so an unset value does not create a
rem leading comma in the list.
set "VUTIDE_NO_PROXY=api.deepseek.com,.deepseek.com,.jinritemai.com,.douyin.com,.pstatp.com,.byteimg.com,.snssdk.com,.bytecdn.cn,.iesdouyin.com"
if defined NO_PROXY (set "NO_PROXY=%NO_PROXY%,%VUTIDE_NO_PROXY%") else (set "NO_PROXY=%VUTIDE_NO_PROXY%")
rem JEV (TypeSafe System One) is opt-in via the user's own TYPESAFE_API_KEY.
rem Do not hardcode a private API endpoint here: an end user's key must not be
rem sent to a third-party server. Absent PDD_JEV_API_BASE, jev_client defaults
rem to the official https://api.typesafe.ai; users may set their own override.
if defined TYPESAFE_API_KEY (set "PDD_JEV_ENABLED=1") else (set "PDD_JEV_ENABLED=0")

start "" "%ROOT%python\\pythonw.exe" -X utf8 app.py
exit /b 0
"""


def _copy_tree(src: Path, dst: Path, exclude_dirs, exclude_files,
               rel: Path = Path(), is_root: bool = True):
    for item in src.iterdir():
        rel_path = (rel / item.name).as_posix()
        if rel_path in exclude_dirs:
            continue
        if item.is_dir():
            if item.name == "__pycache__":
                continue
            _copy_tree(item, dst / item.name, exclude_dirs, exclude_files,
                       rel / item.name, is_root=False)
        else:
            if is_root and item.name in exclude_files:
                continue
            dst.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, dst / item.name)


def main():
    skip_build = "--skip-build" in sys.argv

    if not skip_build:
        print("[1/5] building WebView2 host ...")
        subprocess.run(["cmd", "/c", "build.bat"], cwd=str(HOST_DIR), check=True)
    else:
        print("[1/5] skipping WebView2 host build (--skip-build)")

    # 清空并重建 dist。
    if DIST.exists():
        shutil.rmtree(DIST)
    DIST.mkdir(parents=True)

    print("[2/5] copying app code ...")
    _copy_tree(ROOT, DIST, APP_EXCLUDE_DIRS, APP_EXCLUDE_FILES)
    # 字节级 SHA256 校验的资源必须保持 LF：即便打包机 core.autocrlf=true 把
    # 源文件检出成 CRLF，交付包里也要还原成 git 中冻结的 LF 字节，否则
    # core/reception_binary_resources.py 校验失败、应用无法启动。
    for name in ("reception_binary_worker.cjs", "reception_binary_codec.cjs",
                 "reception_binary_metadata.cjs"):
        res = DIST / "core" / name
        if res.is_file():
            res.write_bytes(res.read_bytes().replace(b"\r\n", b"\n"))

    print("[3/5] copying portable Python (runtime only) ...")
    _copy_tree(PYBASE, DIST / "python", PYTHON_EXCLUDE_DIRS, PYTHON_EXCLUDE_FILES)
    _copy_tree(VENV_SP, DIST / "python" / "Lib" / "site-packages",
               SP_EXCLUDE_DIRS, SP_EXCLUDE_FILES)

    print("[4/5] writing launcher ...")
    (DIST / "启动.bat").write_text(LAUNCHER, encoding="ascii")

    total = sum(f.stat().st_size for f in DIST.rglob("*") if f.is_file())
    print(f"[5/5] done -> {DIST} ({total / 1024**3:.2f} GB)")


if __name__ == "__main__":
    main()
