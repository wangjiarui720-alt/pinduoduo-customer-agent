"""Reproduce a shop-binding TOCTOU with synthetic records only.

DIAGNOSTIC, NOT ACCEPTANCE: exit 0 means the simulated defect was observed.
Run in a disposable environment; process-level blockers below are not an OS sandbox.
Copies source code only to a fresh temporary directory; never copies profiles,
configuration JSON, logs, databases, session records or .env files.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile

sys.dont_write_bytecode = True


def is_reparse(path: Path) -> bool:
    try:
        st = path.lstat()
    except OSError:
        return True
    return path.is_symlink() or bool(getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def copy_source(source: Path, target: Path) -> None:
    required = ("ui", "core", "utils", "database")
    for name in required:
        tree = source / name
        if not tree.is_dir() or is_reparse(tree):
            raise RuntimeError(f"missing or linked source directory: {name}")
        for parent, dirs, files in os.walk(tree, followlinks=False):
            parent = Path(parent)
            dirs[:] = [d for d in dirs if d != "__pycache__" and not is_reparse(parent / d)]
            for file in files:
                p = parent / file
                if p.suffix.lower() not in (".py", ".js") or is_reparse(p):
                    continue
                dst = target / p.relative_to(source)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(p, dst)
    config = source / "config.py"
    if not config.is_file() or is_reparse(config):
        raise RuntimeError("missing or linked config.py source")
    shutil.copyfile(config, target / "config.py")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path,
                        help="project source root (only .py/.js source is copied)")
    args = parser.parse_args()
    source = args.source.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="stale-shop-diagnostic-", ignore_cleanup_errors=True) as folder:
        root = Path(folder).resolve()
        if root == source or root.is_relative_to(source) or source.is_relative_to(root):
            raise RuntimeError("temporary copy must be outside the source tree")
        copy_source(source, root)
        # Discard inherited application-specific paths and credentials before
        # importing app code. Keep only Windows runtime and scale settings.
        allowed = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "PATH", "COMSPEC", "PATHEXT", "QT_SCALE_FACTOR") if key in os.environ}
        os.environ.clear()
        os.environ.update(allowed)
        for key in ("USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "TEMP", "TMP", "HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
            os.environ[key] = str(root)
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
        os.environ["VUTIDE_TEST_MODE"] = "1"
        os.environ["VUTIDE_LOG_FILE"] = str(root / "logs" / "test.log")
        os.chdir(root)
        sys.path.insert(0, str(root))
        import socket
        import sqlite3
        import subprocess
        from unittest.mock import Mock, patch
        from types import SimpleNamespace

        def deny(*_args, **_kwargs):
            raise RuntimeError("external/network/database/process access blocked")
        socket.socket.connect = deny
        socket.socket.connect_ex = deny
        socket.socket.sendto = deny
        socket.socket.bind = deny
        socket.socket.listen = deny
        if hasattr(socket.socket, "sendmsg"):
            socket.socket.sendmsg = deny
        socket.create_connection = deny
        socket.getaddrinfo = deny
        sqlite3.connect = deny
        sqlite3.dbapi2.connect = deny
        subprocess.Popen = deny
        os.system = deny
        import multiprocessing.process
        multiprocessing.process.BaseProcess.start = deny
        for name in ("spawnl", "spawnle", "spawnlp", "spawnlpe", "spawnv", "spawnve", "spawnvp", "spawnvpe", "startfile"):
            if hasattr(os, name):
                setattr(os, name, deny)

        from PyQt6.QtCore import QSettings, Qt, pyqtSignal, QProcess
        from PyQt6.QtNetwork import QNetworkAccessManager, QAbstractSocket, QTcpSocket, QUdpSocket, QSslSocket, QHostInfo
        from PyQt6.QtSql import QSqlDatabase
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QApplication, QWidget
        for name in ("get", "post", "put", "head", "deleteResource", "sendCustomRequest", "createRequest"):
            setattr(QNetworkAccessManager, name, deny)
        for cls in (QAbstractSocket, QTcpSocket, QUdpSocket, QSslSocket):
            if hasattr(cls, "connectToHost"):
                setattr(cls, "connectToHost", deny)
        QSslSocket.connectToHostEncrypted = deny
        QUdpSocket.writeDatagram = deny
        QHostInfo.lookupHost = deny
        QSqlDatabase.addDatabase = deny
        for name in ("start", "startDetached", "execute"):
            setattr(QProcess, name, deny)
        # Self-check the exact process-level entry points we claim to block.
        def expect_blocked(label, call):
            try:
                call()
            except RuntimeError as exc:
                if str(exc) == "external/network/database/process access blocked":
                    return
                raise
            raise RuntimeError("blocker failed: " + label)
        probes = (
            ("python_socket", lambda: socket.create_connection(("127.0.0.1", 1))),
            ("dns", lambda: socket.getaddrinfo("localhost", 1)),
            ("sqlite", lambda: sqlite3.connect(str(root / "blocked.sqlite"))),
            ("subprocess", lambda: subprocess.Popen(["not-a-real-command"])),
            ("os_system", lambda: os.system("not-a-real-command")),
            ("qt_network", lambda: QNetworkAccessManager.get(None, None)),
            ("qt_socket", lambda: QTcpSocket.connectToHost(None, "127.0.0.1", 1)),
            ("qt_process", lambda: QProcess.start(None, "not-a-real-command")),
            ("qt_sql", lambda: QSqlDatabase.addDatabase("QSQLITE")),
        )
        for label, call in probes:
            expect_blocked(label, call)
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        for scope in (QSettings.Scope.UserScope, QSettings.Scope.SystemScope):
            QSettings.setPath(QSettings.Format.IniFormat, scope, str(root))

        import hashlib
        print("ISOLATED_COPY_SHA256", hashlib.sha256((root / "ui" / "native_reception.py").read_bytes()).hexdigest(), flush=True)
        print("PROCESS_BLOCKER_SELF_CHECK", len(probes), "passed", flush=True)
        from core.embedded_sessions import EmbeddedSessionRegistry
        from ui.native_reception import NativeReceptionUI
        import core.embedded_sessions as registry_module
        import ui.native_reception as reception_module
        if (Path(registry_module.__file__).resolve() != root / "core" / "embedded_sessions.py"
                or Path(reception_module.__file__).resolve() != root / "ui" / "native_reception.py"):
            raise RuntimeError("not using the isolated source copy")

        browser_births = []
        class FakeBrowser(QWidget):
            page_state = pyqtSignal(str, str)
            page_title = pyqtSignal(str)
            avatar_ready = pyqtSignal(str, str)
            def __init__(self, session, parent=None):
                super().__init__(parent)
                self.session = dict(session)
                browser_births.append((session.get("session_id"), session.get("profile_dir")))
                self.current_route_kind = "chat_url"
            def open(self):
                self.page_state.emit("ready", "synthetic ready")
            def dispose(self):
                pass

        app = QApplication.instance() or QApplication(["isolated-fake-diagnostic"])
        with patch("core.embedded_sessions._report_shop_binding"), \
             patch.object(NativeReceptionUI, "_load_avatar_store", return_value={}), \
             patch.object(NativeUI := NativeReceptionUI, "_load_shop_logos", return_value={}):
            registry = EmbeddedSessionRegistry(root / "synthetic_sessions.json")
            a = registry.create("douyin", "Synthetic A")
            b = registry.create("douyin", "Synthetic B")
            ui = NativeUI(registry=registry, browser_factory=FakeBrowser,
                          enable_auto_reply=False, enable_identity_probe=False, import_legacy=False)
            ui.open_session(a["session_id"])
            ui.draft_text.setPlainText("synthetic unsent draft")
            # Suppress synthetic startup prewarming to exercise a new target browser.
            ui._restored = True
            old_page = ui.pages.currentWidget()
            # Consistent synthetic visibility; not a claim about real platform state.
            def flags(_session):
                return {"all": True, "duty": True, "verified": True, "pending": False,
                        "observing": False, "login_required": False,
                        "_status_read_failed": False, "backlog": 0}
            with patch.object(ui, "_session_flags", side_effect=flags):
                ui.show()
                app.processEvents()
                ui.refresh_sessions()
                app.processEvents()
                item = next(ui.shop_list.item(i) for i in range(ui.shop_list.count())
                            if ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == b["session_id"])
                card = ui.shop_list.itemWidget(item)
                if b["session_id"] in ui.browsers:
                    raise RuntimeError("synthetic target unexpectedly prewarmed")
                original_get = registry.get
                old = original_get(b["session_id"])
                rebound = dict(old)
                rebound["profile_dir"] = str(root / "synthetic_rebound_profile")
                # Deliberately change the synthetic binding only at the independent
                # registry read inside ensure_session_browser.
                reads = []
                import inspect
                def changing_get(sid):
                    if sid == b["session_id"]:
                        native_frames = [frame.function for frame in inspect.stack()
                                         if frame.filename.replace("\\", "/").endswith("/ui/native_reception.py")]
                        caller = native_frames[0] if native_frames else "unknown"
                        reads.append(caller)
                        return rebound if caller == "ensure_session_browser" else old
                    return original_get(sid)
                once = SimpleNamespace(_selecting=False, sid=a["session_id"], cancel=Mock())
                ui._pilot_once = once
                ui._pilot_guard_sid = a["session_id"]
                ui._stop_douyin_pilot = Mock()
                with patch.object(registry, "get", side_effect=changing_get):
                    QTest.mousePress(card, Qt.MouseButton.LeftButton)
                created = ui.browsers.get(b["session_id"])
                rebound_birth = (b["session_id"], rebound["profile_dir"]) in browser_births
                ordered_reads = ("open_session" in reads and "ensure_session_browser" in reads
                                 and reads.index("open_session") < reads.index("ensure_session_browser"))
                observed = (ordered_reads and once.cancel.call_count >= 1
                            and ui._stop_douyin_pilot.call_count >= 1 and rebound_birth)
                print("SYNTHETIC_OBSERVED", observed, "target_reads", len(reads),
                      "once_cancel_calls", once.cancel.call_count,
                      "pilot_stop_calls", ui._stop_douyin_pilot.call_count,
                      "rebound_fake_browser", rebound_birth, "births", [("B" if sid==b["session_id"] else "other", profile==rebound["profile_dir"]) for sid,profile in browser_births], "read_callers", reads,
                      "old_page_still_selected", ui.pages.currentWidget() is old_page,
                      "draft_preserved", ui.draft_text.toPlainText() == "synthetic unsent draft", flush=True)
                ui._pilot_once = None
                ui._pilot_guard_sid = ""
                ui.close()
                ui.deleteLater()
                app.processEvents()
                from loguru import logger
                logger.remove()
                os.chdir(tempfile.gettempdir())
                if not observed:
                    print("OBSERVATION_NOT_REPRODUCED: do not infer the platform is safe or unsafe.", file=sys.stderr)
                    return 2
        print("DIAGNOSTIC_ONLY: simulated defect observed; this is NOT a successful delivery acceptance.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
