#!/usr/bin/env python3
"""
Agent-Customer 打包脚本
使用 PyInstaller 将项目打包成独立的可执行文件
支持 Windows 平台
"""

import sys
import subprocess
import shutil
import platform
import argparse
from ast import literal_eval
from pathlib import Path, PureWindowsPath
import json
import re
import tomllib

def run_command(cmd, cwd=None):
    """运行命令并输出日志"""
    print(f"执行: {' '.join(cmd)}")
    # 在Windows上使用UTF-8编码以避免Unicode字符问题
    encoding = 'utf-8' if platform.system() == 'Windows' else None
    result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding=encoding)
    if result.returncode != 0:
        print(f"错误: {result.stderr}")
        raise subprocess.CalledProcessError(result.returncode, cmd)
    return result

def check_uv():
    """检查 uv 是否已安装"""
    if shutil.which("uv") is None:
        raise RuntimeError("未检测到 uv，请先安装 uv: pip install uv")

def setup_environment(venv_path, python_version="3.11"):
    """设置 Python 环境"""
    # 检查是否在 Windows 上
    if platform.system() != "Windows":
        print("警告：此脚本主要为 Windows 设计，在其他平台可能需要调整")

    if not venv_path.exists():
        print(f"创建虚拟环境: {venv_path}")
        run_command(["uv", "venv", "--python", python_version])

    print("安装依赖...")
    run_command(["uv", "sync"])

    print("安装 PyInstaller...")
    run_command(["uv", "pip", "install", "pyinstaller"])

def create_temp_directory(dist_path):
    """创建 temp 目录"""
    temp_dir = dist_path / "temp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    print(f"创建临时目录: {temp_dir}")
    return temp_dir

def build_executable(mode="release"):
    """构建可执行文件"""
    # 检查 spec 文件是否存在
    spec_file = Path("scripts/agent_customer.spec")
    if not spec_file.exists():
        raise FileNotFoundError(f"找不到 spec 文件: {spec_file}")

    # A copied Windows console launcher can retain the old checkout's interpreter.
    venv_python = Path(".venv/Scripts/python.exe" if platform.system() == "Windows" else ".venv/bin/python")
    python_cmd = str(venv_python) if venv_python.is_file() else sys.executable

    # 构建命令
    cmd = [
        python_cmd, "-m", "PyInstaller",
        "--noconfirm",
        "--distpath", "dist",
        "--workpath", "build",
        str(spec_file)
    ]

    # 注意：当使用 .spec 文件时，优化选项需要在 spec 文件中设置
    print("开始构建...")
    print("正在使用优化的spec配置构建，请耐心等待...")

    try:
        run_command(cmd)
    except subprocess.CalledProcessError as e:
        print(f"构建失败: {e}")
        print("\n可能的解决方案：")
        print("1. 确保所有依赖都已正确安装")
        print("2. 尝试删除 build 和 dist 目录后重新构建")
        print("3. 使用 --mode debug 查看详细错误信息")
        raise

    # 检查构建结果
    dist_path = Path("dist")
    app_dir = dist_path / "AgentCustomer"
    exe_path = app_dir / "AgentCustomer.exe"

    if exe_path.exists():
        file_size = exe_path.stat().st_size / (1024 * 1024)  # MB
        print(f"\n[成功] 构建成功: {exe_path}")
        print(f"文件大小: {file_size:.2f} MB")

        # 创建 temp 目录
        create_temp_directory(app_dir)

        # 创建必要的配置文件
        create_distribution_files(app_dir)

        return exe_path
    else:
        # 列出 dist 目录的内容
        if dist_path.exists():
            print(f"dist 目录内容: {list(dist_path.iterdir())}")
        raise RuntimeError("构建失败，找不到可执行文件")

def create_distribution_files(dist_path):
    """创建分发包需要的额外文件"""
    # 创建 README.txt
    readme_content = """观潮客服助手 · Vutide

将整个文件夹解压到当前 Windows 用户可以写入的目录，再双击 AgentCustomer.exe。
首次启动会在程序目录创建本地配置。登录店铺和配置模型后可开启自动接待。
需要 Playwright 浏览器的旧版功能从程序目录下的 .browsers 读取浏览器。
"""

    (dist_path / "README.txt").write_text(readme_content, encoding="utf-8")

    # 创建运行脚本
    if platform.system() == "Windows":
        bat_content = """@echo off
title Agent-Customer 电商AI客服助手
echo 启动 Agent-Customer...
echo.
AgentCustomer.exe
if errorlevel 1 (
    echo.
    echo 程序异常退出，请检查配置文件或联系技术支持
)
pause
"""
        (dist_path / "run.bat").write_text(bat_content, encoding="gbk")

def _installer_payload(app_dir, collect_manifest):
    """只读取 PyInstaller 本次收集的文件，排除启动后生成的数据。"""
    (entries,) = literal_eval(collect_manifest.read_text(encoding="utf-8"))
    payload = {}
    for name, _, kind in entries:
        rel = PureWindowsPath(name)
        if rel.anchor or ".." in rel.parts or not rel.name or re.search(r'[<>:"|?*\x00-\x1f]', name):
            raise ValueError(f"无效的打包路径: {name}")
        rel = Path(*rel.parts)
        if kind != "EXECUTABLE":
            rel = Path("_internal") / rel
        source = app_dir / rel
        if not source.is_file() or source.resolve() != source:
            raise ValueError(f"构建文件缺失或为链接: {source}")
        key = rel.as_posix().casefold()
        if key in payload:
            raise ValueError(f"重复的打包路径: {name}")
        payload[key] = rel
    if "agentcustomer.exe" not in payload or not any(key.startswith("_internal/") for key in payload):
        raise ValueError("PyInstaller 收集清单缺少主程序或内置资源")
    return sorted(payload.values())


def create_installer_script(dist_path, collect_manifest=Path("build/agent_customer/COLLECT-00.toc")):
    """为本次 Windows 构建生成逐文件安装与卸载脚本。"""
    dist_path = dist_path.resolve()
    app_dir = dist_path / "AgentCustomer"
    if app_dir.resolve() != app_dir:
        raise ValueError(f"构建目录为链接: {app_dir}")
    payload = _installer_payload(app_dir, collect_manifest)
    project = Path(__file__).resolve().parents[1]
    with (project / "pyproject.toml").open("rb") as config:
        version = tomllib.load(config)["project"]["version"]
    if not re.fullmatch(r"[0-9A-Za-z.+!-]+", version):
        raise ValueError(f"无效的版本号: {version}")

    def path_arg(path):
        return "\\".join(path.parts).replace("$", "$$")

    # Absolute builder paths already have native separators including the drive root.
    def build_path_arg(path):
        return str(path).replace("$", "$$")

    install_lines = []
    uninstall_lines = []
    directories = set()
    current_parent = None
    for relative in payload:
        parent = relative.parent
        if current_parent != parent:
            suffix = "" if parent == Path(".") else "\\" + path_arg(parent)
            install_lines.append(f'    SetOutPath "$INSTDIR{suffix}"')
            current_parent = parent
        install_lines.append(f'    File "{build_path_arg(app_dir / relative)}"')
        uninstall_lines.append(f'    Delete "$INSTDIR\\{path_arg(relative)}"')
        directories.update(p for p in relative.parents if p != Path("."))
    for directory in sorted(directories, key=lambda path: (-len(path.parts), path)):
        uninstall_lines.append(f'    RMDir "$INSTDIR\\{path_arg(directory)}"')

    template = (project / "scripts" / "installer.nsi.in").read_text(encoding="utf-8")
    for token, value in (
        ("@VERSION@", version),
        ("@LICENSE@", build_path_arg(project / "LICENSE")),
        ("@ICON@", build_path_arg(project / "icon" / "icon.ico")),
        ("@INSTALL_FILES@", "\n".join(install_lines)),
        ("@UNINSTALL_FILES@", "\n".join(uninstall_lines)),
    ):
        template = template.replace(token, value)

    nsis_file = dist_path / "installer.nsi"
    nsis_file.write_text(template, encoding="utf-8-sig")
    print(f"\nNSIS 安装包脚本已创建: {nsis_file}")
    return nsis_file

def clean_build():
    """清理构建文件"""
    print("清理构建文件...")
    for dir_name in ["build", "dist"]:
        dir_path = Path(dir_name)
        if dir_path.exists():
            shutil.rmtree(dir_path)
            print(f"删除: {dir_path}")

    # 清理其他可能的临时文件
    for pattern in ["*.pyc", "__pycache__"]:
        for path in Path(".").rglob(pattern):
            if path.is_file():
                path.unlink()
            elif path.is_dir():
                shutil.rmtree(path)

def check_dependencies():
    """检查必要的文件是否存在"""
    required_files = [
        "app.py",
        "icon/icon.ico",
        "scripts/agent_customer.spec",
        "pyproject.toml",
    ]

    missing_files = []
    for file_path in required_files:
        if not Path(file_path).exists():
            missing_files.append(file_path)

    if missing_files:
        print("错误：缺少必要的文件：")
        for file_path in missing_files:
            print(f"  - {file_path}")
        return False

    return True

def main():
    # 设置控制台输出编码
    if platform.system() == "Windows":
        # 尝试设置控制台编码为 UTF-8
        try:
            import locale
            import ctypes
            # 设置控制台输出编码
            kernel32 = ctypes.windll.kernel32
            kernel32.SetConsoleOutputCP(65001)  # UTF-8
        except (OSError, AttributeError):
            pass

    parser = argparse.ArgumentParser(
        description="构建 Agent-Customer 发布包",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例用法:
  python scripts/build_exe.py                    # 默认构建
  python scripts/build_exe.py --clean            # 清理后构建
  python scripts/build_exe.py --mode debug       # 调试模式
  python scripts/build_exe.py --installer        # 生成安装包脚本
        """
    )

    parser.add_argument(
        "--python",
        default="3.11",
        help="Python 版本，默认 3.11"
    )

    parser.add_argument(
        "--mode",
        choices=["release", "debug"],
        default="release",
        help="构建模式，release(默认) 或 debug"
    )

    parser.add_argument(
        "--clean",
        action="store_true",
        help="先清理构建文件"
    )

    parser.add_argument(
        "--installer",
        action="store_true",
        help="创建 NSIS 安装包脚本"
    )

    parser.add_argument(
        "--check-only",
        action="store_true",
        help="仅检查依赖，不执行构建"
    )

    args = parser.parse_args()

    print("=" * 60)
    print("Agent-Customer 打包工具")
    print("=" * 60)

    try:
        # 检查必要的文件
        if not check_dependencies():
            sys.exit(1)

        if args.check_only:
            print("\n[成功] 所有依赖文件都存在，可以开始构建")
            return

        # 检查 uv
        check_uv()

        # 清理
        if args.clean:
            clean_build()
            print()

        # 设置环境
        venv_path = Path(".venv").resolve()
        setup_environment(venv_path, args.python)
        print()

        # 构建
        exe_path = build_executable(args.mode)

        # 创建安装包
        if args.installer:
            nsis_file = create_installer_script(Path("dist"))

        print("\n" + "=" * 60)
        print("[成功] 构建完成！")
        print("=" * 60)
        print(f"可执行文件: {exe_path}")
        print(f"发布目录: {Path('dist').absolute()}")

        if args.installer:
            print(f"安装包脚本: {nsis_file}")

        print("\n运行说明：")
        print("1. 进入 dist/AgentCustomer 目录")
        print("2. 双击 AgentCustomer.exe 或运行 run.bat")

    except KeyboardInterrupt:
        print("\n\n构建被用户中断")
        sys.exit(1)
    except Exception as e:
        print(f"\n[错误] 构建失败: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()
