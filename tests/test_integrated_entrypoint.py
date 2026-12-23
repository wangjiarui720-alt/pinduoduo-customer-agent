"""Actual app/integrated entry functions with injected services; no Qt or DB."""
import builtins
import importlib.util
import os
from pathlib import Path
import runpy
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from scripts import run_integrated_reception as integrated


APP_PATH = integrated.PROJECT_ROOT / "app.py"


def module(name, **values):
    result = ModuleType(name)
    result.__dict__.update(values)
    return result


def load_app_library():
    spec = importlib.util.spec_from_file_location("synthetic_app_entry_library", APP_PATH)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


class BootstrapFakes:
    def __init__(self):
        self.order, self.windows, self.apps = [], [], []
        self.host, self.config = object(), object()
        self.bundle = SimpleNamespace(fleet_factory=Mock(), runtime=SimpleNamespace(enable=Mock()),
            source=SimpleNamespace(start=Mock()), controller=SimpleNamespace(set_enabled=Mock()))
        self.create = Mock(side_effect=lambda *_args, **_kwargs: self.order.append("binary-fleet") or self.bundle)
        self.instance = Mock(side_effect=lambda: self.order.append("instance") or True)
        self.prepare = Mock(side_effect=lambda: self.order.append("prepare") or ("SYNTHETIC_NODE", self.config))
        self.configure = Mock(side_effect=lambda _config: self.order.append("services"))
        self.recover = Mock(side_effect=lambda: self.order.append("recover"))
        self.logger = SimpleNamespace(info=Mock(), error=Mock(), warning=Mock())
        timer_factory = Mock(side_effect=lambda _parent: Mock())
        fakes = self

        class Application:
            @staticmethod
            def setAttribute(*_args):
                fakes.order.append("qt-attribute")
            def __init__(self, _args):
                fakes.order.append("qapp")
                self.chromium_flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
                fakes.apps.append(self)
                self.aboutToQuit = SimpleNamespace(connect=Mock())
            def setApplicationName(self, _name):
                pass
            def setStyleSheet(self, _source):
                pass
            def setFont(self, _font):
                pass
            def exec(self):
                fakes.order.append("exec")
                self.aboutToQuit.connect.call_args.args[0]()
                return 0

        def window(**kwargs):
            fakes.order.append("window")
            value = SimpleNamespace(show=Mock(), kwargs=kwargs)
            fakes.windows.append(value)
            if kwargs.get("store_runtime_factory") is not None:
                value.bundle = kwargs["store_runtime_factory"](fakes.host)
            return value

        self.modules = {
            "PyQt6": module("PyQt6", __path__=[]),
            "PyQt6.QtCore": module("PyQt6.QtCore", Qt=SimpleNamespace(ApplicationAttribute=SimpleNamespace(AA_ShareOpenGLContexts=object())),
                                   QTimer=timer_factory,
                                   pyqtSignal=Mock(return_value=SimpleNamespace(connect=Mock(), emit=Mock()))),
            "PyQt6.QtWidgets": module("PyQt6.QtWidgets", QApplication=Application,
                                  QDialog=type("QDialog", (), {}),
                                  QHBoxLayout=type("QHBoxLayout", (), {}),
                                  QVBoxLayout=type("QVBoxLayout", (), {}),
                                  QLabel=type("QLabel", (), {}),
                                  QLineEdit=type("QLineEdit", (), {})),
            "config": module("config", config=object()),
            "database": module("database", __path__=[], db_manager=object()),
            "database.inbox_service": module("database.inbox_service",
                message_inbox_service=SimpleNamespace(recover_stale_processing=self.recover)),
            "utils.logger_loguru": module("utils.logger_loguru", get_logger=Mock(return_value=self.logger)),
            "core.di_container": module("core.di_container", configure_standard_services=self.configure),
            "core.application_instance": module("core.application_instance", ensure_single_instance=self.instance),
            "core.comfort_metrics": module("core.comfort_metrics", start_periodic_collector=Mock(return_value=False)),
            "core.knowledge_pool_watch": module("core.knowledge_pool_watch", start_pool_watch=Mock(return_value=False)),
            "core.reception_watchdog": module("core.reception_watchdog", start_watchdog=Mock(return_value=False)),
            "ui.main_ui": module("ui.main_ui", MainWindow=window),
            "ui.theme": module("ui.theme", preferred_font=Mock(return_value=object())),
            "ui.membership_login": module("ui.membership_login", ensure_membership_login=Mock(return_value=False)),
            "ui.reception_store_dual_factory": module("ui.reception_store_dual_factory",
                create_dual_store_reception_bundle=self.create),
        }

    def assert_not_armed(self, case):
        self.bundle.runtime.enable.assert_not_called()
        self.bundle.source.start.assert_not_called()
        self.bundle.controller.set_enabled.assert_not_called()
        self.bundle.fleet_factory.assert_not_called()


class IntegratedEntrypointTests(unittest.TestCase):

    def test_single_shop_start_stops_launch_timer_and_uses_existing_store_admission(self):
        for opened in (True, False):
            with self.subTest(opened=opened):
                host = SimpleNamespace(_disposed=False, _fleet_start_timer=Mock(),
                    registry=Mock(), fleet=Mock(), status=Mock(), current_session_id="")
                host.registry.get.return_value = {"identity_verified": True,
                                                  "shop_id": "shop", "user_id": "operator"}
                host.open_session = Mock(side_effect=lambda sid: setattr(
                    host, "current_session_id", sid if opened else ""))
                with patch.dict(sys.modules, {"PyQt6.QtCore": module("PyQt6.QtCore",
                        QTimer=SimpleNamespace(singleShot=lambda _, callback: callback()))}):
                    integrated._schedule_single_shop_start(host, "requested")
                host._fleet_start_timer.stop.assert_called_once_with()
                host.open_session.assert_called_once_with("requested")
                host.fleet.start_on_launch.assert_not_called()
                if opened:
                    host.fleet.set_enabled.assert_called_once_with("requested", True)
                else:
                    host.fleet.set_enabled.assert_not_called()

    def test_single_shop_start_rejects_missing_binding_without_opening_any_shop(self):
        host = SimpleNamespace(_disposed=False, _fleet_start_timer=Mock(),
            registry=Mock(), fleet=Mock(), status=Mock(), open_session=Mock())
        host.registry.get.return_value = None
        with patch.dict(sys.modules, {"PyQt6.QtCore": module("PyQt6.QtCore",
                QTimer=SimpleNamespace(singleShot=lambda _, callback: callback()))}):
            integrated._schedule_single_shop_start(host, "requested")
        host._fleet_start_timer.stop.assert_called_once_with()
        host.open_session.assert_not_called()
        host.fleet.set_enabled.assert_not_called()

    def test_library_import_does_not_import_qt_ui_or_initialize_database(self):
        imported = []
        original = builtins.__import__
        def guard(name, *args, **kwargs):
            imported.append(name)
            if name.startswith(("PyQt6", "ui.", "database", "config", "core.di_container")):
                raise AssertionError("app library eagerly imported runtime services")
            return original(name, *args, **kwargs)
        with patch("builtins.__import__", side_effect=guard):
            library = load_app_library()
        self.assertFalse(library._services_initialized)
        self.assertTrue(callable(library.main))
        self.assertFalse(any(name.startswith("PyQt6") for name in imported))

    def test_default_library_main_prepares_runtime_before_qt_and_uses_binary_fleet_factory(self):
        fakes = BootstrapFakes()
        library = load_app_library()
        imported, original = [], builtins.__import__
        def track(name, *args, **kwargs):
            if name.startswith(("PyQt6", "ui.main_ui")):
                imported.append((name, tuple(fakes.order)))
            return original(name, *args, **kwargs)
        with patch.dict(sys.modules, fakes.modules), patch.object(integrated, "prepare_runtime", fakes.prepare), \
                patch.object(integrated.os, "chdir"), patch("builtins.__import__", side_effect=track):
            with self.assertRaises(SystemExit) as stopped:
                library.main()
            library._initialize_services()
        self.assertEqual(stopped.exception.code, 0)
        self.assertEqual(fakes.order[:4], ["instance", "prepare", "services", "recover"])
        self.assertTrue(imported)
        self.assertTrue(all("prepare" in order for _name, order in imported))
        self.assertLess(fakes.order.index("prepare"), fakes.order.index("qapp"))
        self.assertEqual(len(fakes.apps), 1)
        self.assertEqual(len(fakes.windows), 1)
        self.assertIs(fakes.apps[0].main_window, fakes.windows[0])
        fakes.windows[0]._shutdown_timer.start.assert_called_once_with(2000)
        fakes.windows[0]._shutdown_timer.setObjectName.assert_called_once_with("graceful_shutdown_watcher")
        fakes.logger.info.assert_any_call("shutdown_qt_about_to_quit")
        self.assertIs(fakes.windows[0].bundle, fakes.bundle)
        fakes.create.assert_called_once_with(fakes.host, fakes.config,
            node_executable="SYNTHETIC_NODE", preload_transport=False)
        fakes.instance.assert_called_once_with()
        fakes.configure.assert_called_once()
        fakes.recover.assert_called_once_with()
        fakes.assert_not_armed(self)

    @unittest.skipUnless(os.name == "nt", "Windows workbench startup flags")
    def test_integrated_startup_preserves_loopback_and_appends_background_flags(self):
        fakes = BootstrapFakes()
        library = load_app_library()
        environment_key = "QTWEBENGINE_CHROMIUM_FLAGS"
        protected = "--remote-allow-origins=http://127.0.0.1:32123 --disable-logging"
        original = protected + " --disable-renderer-backgrounding"
        with patch.dict(os.environ, {environment_key: original}), patch.dict(sys.modules, fakes.modules), \
                patch.object(integrated, "prepare_runtime", fakes.prepare), patch.object(integrated.os, "chdir"):
            with self.assertRaises(SystemExit) as stopped:
                library.main()
        self.assertEqual(stopped.exception.code, 0)
        applied = fakes.apps[0].chromium_flags
        self.assertTrue(applied.startswith(original))
        for flag in ("--disable-background-timer-throttling", "--disable-backgrounding-occluded-windows",
                     "--disable-renderer-backgrounding"):
            self.assertEqual(applied.split().count(flag), 1)

    def test_executed_app_main_passes_its_own_function_without_recursive_app_import(self):
        fakes = BootstrapFakes()
        imports, original = [], builtins.__import__
        def track(name, *args, **kwargs):
            imports.append(name)
            return original(name, *args, **kwargs)
        with patch.dict(sys.modules, fakes.modules), patch.object(integrated, "prepare_runtime", fakes.prepare), \
                patch.object(integrated.os, "chdir"), patch("builtins.__import__", side_effect=track):
            with self.assertRaises(SystemExit) as stopped:
                runpy.run_path(str(APP_PATH), run_name="__main__")
        self.assertEqual(stopped.exception.code, 0)
        self.assertNotIn("app", imports)
        self.assertEqual(len(fakes.apps), 1)
        self.assertEqual(len(fakes.windows), 1)
        fakes.instance.assert_called_once_with()
        fakes.configure.assert_called_once()
        fakes.recover.assert_called_once_with()
        fakes.assert_not_armed(self)

    def test_integrated_script_route_imports_app_after_prepare_and_creates_services_once(self):
        fakes = BootstrapFakes()
        library = load_app_library()
        with patch.dict(sys.modules, {**fakes.modules, "app": library}), \
                patch.object(integrated, "prepare_runtime", fakes.prepare), patch.object(integrated.os, "chdir"):
            with self.assertRaises(SystemExit) as stopped:
                integrated.main()
        self.assertEqual(stopped.exception.code, 0)
        self.assertEqual(fakes.order[:4], ["instance", "prepare", "services", "recover"])
        fakes.instance.assert_called_once_with()
        fakes.configure.assert_called_once()
        self.assertEqual(len(fakes.apps), 1)
        fakes.assert_not_armed(self)

    def test_explicit_library_factory_preserves_injection_without_repreparing_or_switching_source(self):
        fakes = BootstrapFakes()
        library = load_app_library()
        custom = Mock(return_value=object())
        with patch.dict(sys.modules, fakes.modules), patch.object(integrated, "prepare_runtime", fakes.prepare):
            with self.assertRaises(SystemExit) as stopped:
                library.main(store_runtime_factory=custom)
        self.assertEqual(stopped.exception.code, 0)
        self.assertIs(fakes.windows[0].kwargs["store_runtime_factory"], custom)
        custom.assert_called_once_with(fakes.host)
        fakes.prepare.assert_not_called()
        fakes.create.assert_not_called()
        fakes.instance.assert_not_called()
        fakes.configure.assert_called_once()

    def test_duplicate_default_entry_does_not_prepare_qt_ui_or_services(self):
        fakes = BootstrapFakes()
        fakes.instance.side_effect = lambda: False
        library = load_app_library()
        with patch.dict(sys.modules, fakes.modules), patch.object(integrated, "prepare_runtime", fakes.prepare), \
                patch.object(integrated.os, "chdir"):
            self.assertEqual(library.main(), 3)
        fakes.prepare.assert_not_called()
        fakes.configure.assert_not_called()
        fakes.create.assert_not_called()
        self.assertEqual(fakes.apps, [])

    def test_runtime_preparation_failure_does_not_initialize_original_services_or_qt(self):
        fakes = BootstrapFakes()
        library = load_app_library()
        with patch.dict(sys.modules, fakes.modules), \
                patch.object(integrated, "prepare_runtime", side_effect=RuntimeError("synthetic runtime unavailable")), \
                patch.object(integrated.os, "chdir"):
            with self.assertRaisesRegex(RuntimeError, "synthetic runtime unavailable"):
                library.main()
        fakes.configure.assert_not_called()
        self.assertEqual(fakes.apps, [])
        fakes.create.assert_not_called()

    def test_frozen_entry_uses_executable_directory_and_the_same_injected_bootstrap(self):
        fakes = BootstrapFakes()
        library = load_app_library()
        executable = str(integrated.PROJECT_ROOT / "synthetic-install" / "CustomerAgent.exe")
        application = Mock(return_value=0)
        with patch.dict(sys.modules, fakes.modules), patch.object(sys, "frozen", True, create=True), \
                patch.object(sys, "executable", executable), patch.object(integrated, "prepare_runtime", fakes.prepare), \
                patch.object(integrated.os, "chdir") as chdir:
            self.assertEqual(integrated.main(application_main=application), 0)
            self.assertEqual(library.get_project_root(), Path(executable).resolve().parent)
        chdir.assert_called_once_with(Path(executable).resolve().parent)
        fakes.instance.assert_called_once_with()
        self.assertTrue(callable(application.call_args.kwargs["store_runtime_factory"]))

    def test_frozen_runtime_prepares_bundled_node_when_path_has_no_node(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            driver = root / "playwright" / "driver" / ("node.exe" if os.name == "nt" else "node")
            driver.parent.mkdir(parents=True)
            driver.touch()
            with patch.object(sys, "frozen", True, create=True), patch.object(integrated, "PROJECT_ROOT", root), \
                    patch.object(integrated.shutil, "which", return_value=None), \
                    patch("scripts.run_native_reception.configure_environment"), \
                    patch("core.reception_binary_resources.prepare_binary_worker_command") as prepare, \
                    patch("core.reception_debugging.configure_owned_debugging", return_value="synthetic"):
                self.assertEqual(integrated.prepare_runtime(), (str(driver.resolve()), "synthetic"))
            prepare.assert_called_once_with(str(driver.resolve()))

    def test_release_files_do_not_copy_local_config(self):
        from scripts.build_exe import create_distribution_files

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            output = root / "package"
            output.mkdir()
            (root / "config.json").write_text('{"api_key":"synthetic-private-config"}', encoding="utf-8")
            cwd = Path.cwd()
            try:
                os.chdir(root)
                create_distribution_files(output)
                self.assertFalse((output / "config.json").exists())
            finally:
                os.chdir(cwd)

    def test_builder_uses_project_python_instead_of_relocated_console_launcher(self):
        from scripts import build_exe

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "scripts").mkdir()
            (root / "scripts" / "agent_customer.spec").touch()
            launcher = root / ".venv" / "Scripts"
            launcher.mkdir(parents=True)
            (launcher / "python.exe").touch()
            (launcher / "pyinstaller.exe").touch()
            output = root / "dist" / "AgentCustomer"
            output.mkdir(parents=True)
            (output / "AgentCustomer.exe").touch()
            cwd = Path.cwd()
            try:
                os.chdir(root)
                with patch.object(build_exe.platform, "system", return_value="Windows"), \
                        patch.object(build_exe, "run_command") as run:
                    build_exe.build_executable()
                self.assertEqual(run.call_args.args[0][:3],
                                 [str(Path(".venv/Scripts/python.exe")), "-m", "PyInstaller"])
            finally:
                os.chdir(cwd)

    def test_installer_copies_and_removes_only_files_collected_by_pyinstaller(self):
        from scripts.build_exe import create_installer_script

        with tempfile.TemporaryDirectory() as folder:
            dist = Path(folder).resolve()
            app = dist / "AgentCustomer"
            (app / "_internal" / "runtime").mkdir(parents=True)
            (app / "AgentCustomer.exe").touch()
            (app / "_internal" / "node.exe").touch()
            (app / "_internal" / "runtime" / "reception.sqlite3").touch()
            (app / "config.json").touch()
            manifest = dist / "COLLECT-00.toc"
            manifest.write_text(repr(([
                ("AgentCustomer.exe", "build-executable", "EXECUTABLE"),
                ("node.exe", "bundled-node", "BINARY"),
            ],)), encoding="utf-8")

            build_script = create_installer_script(dist, manifest).read_text(encoding="utf-8-sig")

        self.assertIn(f'    File "{app / "AgentCustomer.exe"}"', build_script)
        self.assertIn(r'SetOutPath "$INSTDIR\_internal"', build_script)
        self.assertIn(r'Delete "$INSTDIR\_internal\node.exe"', build_script)
        self.assertIn("RequestExecutionLevel user", build_script)
        for unexpected in ("File /r", "RMDir /r", "config.json", "reception.sqlite3"):
            self.assertNotIn(unexpected, build_script)

    def test_invalid_application_injection_is_rejected_before_process_or_runtime_mutation(self):
        with patch.object(integrated, "prepare_runtime") as prepare, patch.object(integrated.os, "chdir") as chdir:
            with self.assertRaisesRegex(ValueError, "^integrated_application_main_required$"):
                integrated.main(application_main=object())
        prepare.assert_not_called()
        chdir.assert_not_called()


if __name__ == "__main__":
    unittest.main()
