"""Start the integrated workbench with the platform network receive path.

Uses the ordinary database, profiles, window, enable controls and shutdown.
Outside pilot-only mode, the workbench may attempt to resume eligible stores
after startup. Existing identity and unverified-delivery guards still apply.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import socket
import sys
import sysconfig

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def prepare_runtime():
    """Finish native-runtime validation and configuration before importing Qt."""
    from scripts.run_native_reception import configure_environment
    from core.reception_debugging import configure_owned_debugging
    from core.reception_binary_resources import prepare_binary_worker_command

    packaged = getattr(sys, "frozen", False)
    runtime_root = PROJECT_ROOT if packaged else Path(sysconfig.get_path("purelib"))
    executable = "node.exe" if os.name == "nt" else "node"
    driver = runtime_root / "playwright" / "driver" / executable
    bundled_node = driver if driver.is_file() else None
    if packaged:
        node = bundled_node or shutil.which("node")
    else:
        node = shutil.which("node") or bundled_node
    if node is None:
        raise RuntimeError("integrated_reception_node_unavailable")
    node = str(Path(node).resolve(strict=True))
    prepare_binary_worker_command(node)
    configure_environment()
    for _ in range(3):
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        if 1 <= port <= 65534:
            break
    else:
        raise RuntimeError("integrated_reception_port_unavailable")
    config = configure_owned_debugging(port, os.environ)
    return node, config


def _schedule_single_shop_start(host, session_id):
    """Use the existing production fleet and stop its automatic multi-shop start."""
    from PyQt6.QtCore import QTimer

    host._startup_session_id = session_id

    def start():
        if host._disposed:
            return
        host._fleet_start_timer.stop()
        try:
            record = host.registry.get(session_id)
        except (OSError, ValueError):
            record = None
        if (
            host.fleet is None
            or record is None
            or record.get("identity_verified") is not True
            or not record.get("shop_id")
            or not record.get("user_id")
        ):
            host.status.setText("指定店铺的原账号绑定未核验，自动接待保持暂停")
            return
        host.open_session(session_id)
        if host.current_session_id != session_id:
            host.status.setText("指定店铺页面尚未打开，自动接待保持暂停")
            return
        host.fleet.set_enabled(session_id, True)

    QTimer.singleShot(0, start)


def main(*, application_main=None, pilot_once_intent=None, startup_session_id=None):
    """One source/packaged bootstrap; an injected app function avoids reimport.

    app.py delegates with its own function when executed as __main__. The
    script/shortcut route imports the lightweight app library only after all
    native runtime checks and the single-instance gate have succeeded.
    """
    if application_main is not None and not callable(application_main):
        raise ValueError("integrated_application_main_required")
    if pilot_once_intent is not None and startup_session_id is not None:
        raise ValueError("conflicting_reception_startup_modes")
    working_root = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else PROJECT_ROOT
    os.chdir(working_root)
    from core.application_instance import ensure_single_instance
    if ensure_single_instance() is not True:
        return 3
    node, config = prepare_runtime()
    # app owns the original DI/database initialization. This function owns the
    # sole startup gate; no second app module is imported from app.py __main__.
    if application_main is None:
        import app as entry
        application_main = entry.main
    from ui.reception_store_dual_factory import create_dual_store_reception_bundle

    def factory(host):
        bundle = create_dual_store_reception_bundle(host, config,
            node_executable=node, preload_transport=False)
        if pilot_once_intent is not None:
            from ui.auto_reply.manager import auto_reply_manager
            from ui.reception_pilot_once import OneShotPilot
            host._pilot_once = OneShotPilot(host, pilot_once_intent, auto_reply_manager)
        if startup_session_id is not None:
            _schedule_single_shop_start(host, startup_session_id)
        return bundle

    return application_main(store_runtime_factory=factory)


def _command_line():
    from scripts.run_native_reception import _session_reference

    parser = argparse.ArgumentParser(description="启动正式客服工作台")
    parser.add_argument("--only-session", type=_session_reference,
                        help="启动时仅恢复一个已绑定的店铺，沿用正式会话和账本")
    args = parser.parse_args()
    return main(startup_session_id=args.only_session)


if __name__ == "__main__":
    raise SystemExit(_command_line())
