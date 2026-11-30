"""Start the integrated workbench with the platform network receive path.

Uses the ordinary database, profiles, window, enable controls and shutdown.
Outside pilot-only mode, the workbench may attempt to resume eligible stores
after startup. Existing identity and unverified-delivery guards still apply.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import socket
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def prepare_runtime():
    """Finish native-runtime validation and configuration before importing Qt."""
    from scripts.run_native_reception import configure_environment
    from core.reception_debugging import configure_owned_debugging
    from core.reception_binary_resources import prepare_binary_worker_command

    node = None
    if getattr(sys, "frozen", False):
        driver = PROJECT_ROOT / "playwright" / "driver" / ("node.exe" if os.name == "nt" else "node")
        if driver.is_file():
            node = driver
    node = node or shutil.which("node")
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


def main(*, application_main=None, pilot_once_intent=None):
    """One source/packaged bootstrap; an injected app function avoids reimport.

    app.py delegates with its own function when executed as __main__. The
    script/shortcut route imports the lightweight app library only after all
    native runtime checks and the single-instance gate have succeeded.
    """
    if application_main is not None and not callable(application_main):
        raise ValueError("integrated_application_main_required")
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
        return bundle

    return application_main(store_runtime_factory=factory)


if __name__ == "__main__":
    raise SystemExit(main())
