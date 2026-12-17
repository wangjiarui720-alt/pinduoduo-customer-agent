"""
应用程序入口点

全局单例初始化顺序（重要）：
1. config           → 必须在最前面，其他模块都依赖配置
2. DI 容器           → 通过 configure_standard_services() 统一注册所有服务
3. db_manager       → 通过 DI 容器获取
4. logger           → 日志系统，依赖 config
5. queue_manager    → 通过 DI 容器获取
6. message_consumer_manager → 通过 DI 容器获取
7. status_manager   → 通过 DI 容器获取（ConnectionStatusManager 单例）
8. cache_manager    → 通过 DI 容器获取

关键原则：
- config 必须最先初始化
- DI 容器通过 configure_standard_services() 统一管理所有服务的生命周期
- UI 模块在 main() 中通过延迟加载初始化
- 业务模块间通过延迟导入（lazy import）避免循环依赖
- PDDChannel 每个 AutoReplyThread 独立实例，共享 ConnectionStatusManager
"""
import sys
import os
from pathlib import Path
from core.titan_registration import ensure_titan_registration_scope
from core.application_instance import ensure_single_instance as _ensure_single_instance
import time

# Keep Chinese log text consistent across pythonw, packaged builds and Windows shells.
os.environ.setdefault("PYTHONUTF8", "1")
# Titan business registration must follow the account list loaded by the app,
# including shops added later.  A caller may still set an explicit comma-list
# before launch for a controlled diagnostic run.  Treat a blank inherited
# value as unset: launchers sometimes export the variable with an empty value,
# and ``setdefault`` would otherwise silently disable the registration gate.
ensure_titan_registration_scope()


if hasattr(sys, "stdout") and sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
_services_initialized = False


def _initialize_services():
    """Initialize the original DI/inbox once, after runtime preparation.

    Keeping imports here makes both source and packaged app.py entrypoints
    configure the owned WebEngine/CDP runtime before importing any Qt/UI.
    Importing app as a library does not create services, a window or receivers.
    """
    global _services_initialized, _app_config, _app_db_manager, _get_logger
    if _services_initialized:
        return
    from config import config as _app_config
    from database import db_manager as _app_db_manager
    from utils.logger_loguru import get_logger as _get_logger
    from core.di_container import configure_standard_services
    configure_standard_services(_app_config)
    _services_initialized = True
    try:
        from database.inbox_service import message_inbox_service
        message_inbox_service.recover_stale_processing()
    except Exception as error:
        _get_logger("MessageInbox").error(f"P0 Inbox 启动恢复失败: {error}")

# 设置 Playwright 浏览器路径（支持打包后的 exe）
def get_project_root():
    """获取项目根目录（支持 PyInstaller 打包后的 exe）"""
    import sys
    if getattr(sys, 'frozen', False):
        # One-dir and one-file packages both store writable app state beside
        # their executable, never beside the temporary extraction directory.
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent

def setup_playwright_browsers_path():
    """设置 Playwright 浏览器安装路径"""
    project_root = get_project_root()
    browsers_path = project_root / ".browsers"
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers_path)
    return browsers_path


def _detect_oray_virtual_display():
    """Return True when 向日葵/Oray 的虚拟显示适配器（OrayIdd）存在。

    OrayIdd 会呈现一块虚拟显示器，让 QtWebEngine 的 GPU 渲染进程在启动时
    立即崩溃；而向日葵用的是 SESSIONNAME=Console（不是 RDP），单靠 RDP 判断
    会漏掉它、误走 GPU 渲染。该适配器枚举在
    HKLM\\SYSTEM\\CurrentControlSet\\Enum\\ROOT\\DISPLAY 下，DeviceDesc 形如
    "@oem15.inf,%devicename%;OrayIddDriver Device"。检测失败一律返回 False
    （不阻断启动，交给 SESSIONNAME 判断与显式 env 覆盖兜底）。
    """
    try:
        import winreg
        base = r"SYSTEM\CurrentControlSet\Enum\ROOT\DISPLAY"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as key:
            index = 0
            while True:
                try:
                    instance = winreg.EnumKey(key, index)
                except OSError:
                    break
                index += 1
                try:
                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base + "\\" + instance) as device:
                        description, _ = winreg.QueryValueEx(device, "DeviceDesc")
                except OSError:
                    continue
                if isinstance(description, str) and "OrayIdd" in description:
                    return True
    except OSError:
        pass
    return False

def main(*, store_runtime_factory=None):
    """Use the integrated runtime by default; retain explicit factory injection."""
    if store_runtime_factory is None:
        from scripts.run_integrated_reception import main as start_integrated
        # Pass this function, including when its module is __main__. Importing
        # app again here would create a second DI/application module in an exe.
        return start_integrated(application_main=main)
    _initialize_services()
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QApplication
    # 设置 Playwright 浏览器路径
    browsers_path = setup_playwright_browsers_path()

    # 创建应用
    if os.name == "nt":
        # Remote-desktop sessions lose GL contexts easily (this deployment also
        # sits behind 向日葵 with a virtual OrayIdd display adapter). Software
        # rendering stays the default there. On a local console session the
        # same choice forces a full CPU raster of every heavy SPA page on each
        # shop switch — douyin's workbench made that a multi-second freeze —
        # so GPU rendering is enabled where the session is local. Explicit
        # env overrides win in both directions.
        remote = (os.environ.get("SESSIONNAME", "Console").strip().upper().startswith("RDP")
                  or _detect_oray_virtual_display())
        gpu_choice = os.environ.get("VUTIDE_WEBENGINE_GPU", "").strip().lower()
        gpu_enabled = gpu_choice in ("1", "true", "yes") or (
            not remote and gpu_choice not in ("0", "false", "no"))
        flags = []
        if not gpu_enabled:
            flags.append("--disable-gpu")
            # 软件渲染（--disable-gpu）会连软件 WebGL 一起禁掉，导致
            # canvas.getContext('webgl') 返回 null。字节 msToken 风控 SDK
            # 采集 WebGL 指纹时会据此判定「非真实浏览器」，二维码不生成。
            # 加 --enable-unsafe-swiftshader 允许软件 WebGL（SwiftShader）。
            # 注意：QtWebEngine 6.9（Chromium 122）实测该 flag 未使 WebGL
            # 可用（--disable-gpu 仍拦截），保留作为「能生效则更接近真实
            # 浏览器」的最佳努力；即使无效也不影响其它软件渲染。
            flags.append("--enable-unsafe-swiftshader")
        # 每个店页都承载接收与 SDK，但它们几乎总在后台标签里。Chromium 对
        # 隐藏页的定时器节流（5 分钟后降到每分钟一次）会让页内聚焦/发送
        # 窗口永远超时——这正是"运营者在电脑前发送正常、一离开就停摆"
        # 的形态。自动化驱动多隐藏页必须豁免三件套。
        flags += ["--disable-background-timer-throttling",
                  "--disable-backgrounding-occluded-windows",
                  "--disable-renderer-backgrounding"]
        # 共享渲染进程（对标 OneDesk GetSharedEnvironmentAsync 的效果）：
        # 同一 site 的页面共享一个渲染进程。5 家拼多多店都访问
        # mms.pinduoduo.com、4 家抖音店都访问 im.jinritemai.com，默认
        # Process-per-Site-Instance 下每店一个渲染进程（9 个），改为
        # --process-per-site 后同平台共享（约 2 个），显存占用大幅下降。
        # cookie 仍在 browser 进程按 profile 隔离，不受渲染进程共享影响。
        if os.environ.get("VUTIDE_PROCESS_PER_SITE", "1").strip().lower() not in {"0", "false", "no", "off"}:
            flags.append("--process-per-site")
        flag_key = "QTWEBENGINE_CHROMIUM_FLAGS"
        existing_flags = os.environ.get(flag_key, "")
        # GPU 渲染启用时，剔除环境变量里遗留的 --disable-gpu（如历史预设/
        # 继承），否则软件渲染标志仍在、GPU 不生效。
        if gpu_enabled and "--disable-gpu" in existing_flags.split():
            existing_flags = " ".join(f for f in existing_flags.split() if f != "--disable-gpu")
        # Startup already configured logging and the scoped DevTools origin.
        # Merge these switches before Qt starts the first WebEngine process.
        enabled_flags = set(existing_flags.split())
        missing_flags = [flag for flag in flags if flag not in enabled_flags]
        if missing_flags:
            os.environ[flag_key] = " ".join([existing_flags, *missing_flags]).strip()
        else:
            os.environ[flag_key] = existing_flags
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication(sys.argv)
    app.setApplicationName("观潮客服助手 · Vutide")
    # OneDesk 1:1 视觉令牌（BAML 证据提取）全局应用：QMessageBox 白底
    # 约定保留、基础控件 OneDesk 化、滚动条/工具提示统一。
    from ui.onedesk_theme import apply_onedesk_theme
    apply_onedesk_theme(app)

    # 创建主窗口
    logger = _get_logger("App")
    try:
        from core.version import APP_VERSION
        logger.info("应用版本 {} 启动... SESSIONNAME={!r} VUTIDE_WEBENGINE_GPU={!r} QTWEBENGINE_CHROMIUM_FLAGS={!r}",
                    APP_VERSION,
                    os.environ.get("SESSIONNAME", ""),
                    os.environ.get("VUTIDE_WEBENGINE_GPU", ""),
                    os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", ""))
    except Exception:
        logger.info("应用程序启动...")

    t0 = time.perf_counter()
    t_import = time.perf_counter()

    # 商品知识同步任务中心：上一进程遗留的 queued/running 任务随进程死亡，
    # 启动时标记为 interrupted，避免"假在跑"。
    try:
        from database.product_sync_tasks import ProductSyncTaskStore
        ProductSyncTaskStore().recover_on_boot()
    except Exception as sync_task_error:
        logger.warning("product sync task recovery failed: %s", sync_task_error)

    from ui.main_ui import MainWindow  # noqa: F401
    logger.info(f"  MainWindow 模块导入耗时: {time.perf_counter() - t_import:.2f}s")
    t_window = time.perf_counter()
    window = (MainWindow() if store_runtime_factory is None
              else MainWindow(store_runtime_factory=store_runtime_factory))
    app.main_window = window
    app.aboutToQuit.connect(lambda: logger.info("shutdown_qt_about_to_quit"))
    window.show()
    logger.info(f"  MainWindow 实例化耗时: {time.perf_counter() - t_window:.2f}s")
    logger.info(f"窗口创建与显示总耗时: {time.perf_counter() - t0:.2f}s")

    # Membership login + title-bar quota panel. Skippable during rollout
    # (VUTIDE_MEMBERSHIP_ENFORCE=0); failures never block startup.
    try:
        from ui.membership_login import ensure_membership_login
        if ensure_membership_login(window):
            from core.quota_client import quota_client

            def _push_membership_status():
                client = quota_client()
                window.titleBar.set_user_status(client.status_text())
                # Display snapshot: live when synced, otherwise the last
                # good cache so the header keeps the plan/expiry visible.
                info = client.profile_info() or {}
                if info:
                    window.titleBar.set_quota_usage(
                        info.get("used_today"), info.get("daily_limit"),
                        plan=info.get("plan", ""),
                        detail="今日已用 %s/%s%s" % (
                            info.get("used_today"), info.get("daily_limit"),
                            "（离线缓存）" if info.get("cached") else ""))
                else:
                    window.titleBar.set_quota_usage(0, None)
                if client.logged_in():
                    window.titleBar.set_member_profile(
                        phone=client.phone(),
                        plan=info.get("plan", ""),
                        expires_at=info.get("expires_at", 0),
                        cached=bool(info.get("cached")))

            _push_membership_status()

            def _refresh_membership_status():
                try:
                    _push_membership_status()
                except Exception:
                    pass
            from PyQt6.QtCore import QTimer
            quota_timer = QTimer(window)
            quota_timer.timeout.connect(_refresh_membership_status)
            quota_timer.start(60_000)
    except Exception as membership_error:
        logger.warning("membership panel unavailable: %s", membership_error)

    # 后台线程启动 Chrome（暂时禁用，排查卡死问题）
    # try:
    #     from core.chrome_manager import get_chrome_manager
    #     chrome_mgr = get_chrome_manager()
    #     chrome_mgr.start_in_background(auto_hide_after_login=True)
    #     logger.info("Chrome 后台启动已触发")
    # except Exception as e:
    #     logger.warning(f"Chrome 后台启动失败: {e}")

    # 启动 CDP 网络监听服务（通过 Chrome CDP 监听新消息）
    try:
        pass  # 暂时禁用，排查闪退问题
        # from core.cdp_poller_integration import start_cdp_listener
        # start_cdp_listener()
    except Exception as e:
        logger.warning(f"CDP 监听启动失败: {e}")

    # 平台侧待回复积压快照周期采集（daemon 线程，低频只读）
    try:
        from core.comfort_metrics import start_periodic_collector
        if start_periodic_collector():
            logger.info("积压快照周期采集已启动（每 30 分钟）")
    except Exception as e:
        logger.warning(f"积压快照采集启动失败: {e}")

    # 案例池质量定时巡检（daemon 线程，只读扫描+落盘，可疑记 WARN）
    try:
        from core.knowledge_pool_watch import start_pool_watch
        if start_pool_watch():
            logger.info("案例池质量巡检已启动（每 24 小时）")
    except Exception as e:
        logger.warning(f"案例池巡检启动失败: {e}")

    # 超时未回复巡查（daemon 线程，每 3 分钟读车队状态，把平台计入回复率
    # 但扫描器无法候选的会话快照落盘，保证始终可见、可追溯）
    try:
        from core.reception_watchdog import start_watchdog
        if start_watchdog():
            logger.info("超时未回复巡查已启动（每 3 分钟）")
    except Exception as e:
        logger.warning(f"超时未回复巡查启动失败: {e}")

    # 优雅退出监听：restart.bat 写入 runtime/graceful_shutdown.request 后，
    # 主循环检测到即 app.quit()，走 aboutToQuit 优雅关闭。避免 taskkill //F
    # 强杀损坏显卡导致 render_dead（历史教训：应用不响应 WM_CLOSE，唯一干净
    # 重启原本只能重启电脑）。
    import os as _os
    from pathlib import Path as _Path
    _shutdown_marker = _Path(__file__).resolve().parent / "runtime" / "graceful_shutdown.request"

    def _poll_graceful_shutdown():
        try:
            if _shutdown_marker.exists():
                _shutdown_marker.unlink()
                logger.info("shutdown_graceful_requested_by_marker")
                app.quit()
        except Exception:
            pass

    from PyQt6.QtCore import QTimer as _QTimer
    _shutdown_timer = _QTimer(app)
    _shutdown_timer.timeout.connect(_poll_graceful_shutdown)
    _shutdown_timer.start(2000)
    _shutdown_timer.setObjectName("graceful_shutdown_watcher")
    window._shutdown_timer = _shutdown_timer  # 持有引用，防被垃圾回收

    exit_code = app.exec()
    from threading import current_thread, enumerate as active_threads
    owner = current_thread()
    remaining = sum(thread is not owner and not thread.daemon for thread in active_threads())
    logger.info("shutdown_qt_event_loop_finished code={} non_daemon_threads={}", exit_code, remaining)
    sys.exit(exit_code)

if __name__ == '__main__':
    raise SystemExit(main())
