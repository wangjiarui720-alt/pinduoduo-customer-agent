"""Startup ordering and original factory handoff; no Qt, profile or service."""
import ast
import copy
from pathlib import Path
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import Mock, patch

from scripts import run_integrated_reception as entry


def module(name, **members):
    result = ModuleType(name)
    result.__dict__.update(members)
    return result


class IntegratedReceptionEntryTests(unittest.TestCase):
    def test_configuration_and_resource_checks_finish_before_app_import(self):
        order = []
        environment = {}
        config = object()
        node = str(Path(sys.executable).resolve())  # A path only, never executed.
        resource_check = Mock(side_effect=lambda value: order.append("resources"))
        configure = Mock(side_effect=lambda: order.append("environment"))
        debugging = Mock(side_effect=lambda port, env: order.append("debugging") or config)
        reservation = Mock()
        reservation.__enter__ = Mock(return_value=reservation)
        reservation.__exit__ = Mock(return_value=False)
        reservation.bind.side_effect = lambda endpoint: order.append("loopback")
        reservation.getsockname.return_value = ("127.0.0.1", 23456)
        modules = {
            "scripts.run_native_reception": module("scripts.run_native_reception", configure_environment=configure),
            "core.reception_debugging": module("core.reception_debugging", configure_owned_debugging=debugging),
            "core.reception_binary_resources": module("core.reception_binary_resources", prepare_binary_worker_command=resource_check),
        }
        with patch.dict(sys.modules, modules), patch.object(entry.shutil, "which", return_value=node), \
                patch.object(entry.socket, "socket", return_value=reservation), patch.object(entry.os, "environ", environment):
            self.assertEqual(entry.prepare_runtime(), (node, config))
        self.assertEqual(order, ["resources", "environment", "loopback", "debugging"])
        reservation.bind.assert_called_once_with(("127.0.0.1", 0))
        debugging.assert_called_once_with(23456, environment)
        resource_check.assert_called_once_with(node)

    def test_embedded_node_fallback_and_existing_source_and_packaged_preferences(self):
        resource_check = Mock()
        modules = {
            "scripts.run_native_reception": module("scripts.run_native_reception", configure_environment=Mock()),
            "core.reception_debugging": module("core.reception_debugging", configure_owned_debugging=Mock()),
            "core.reception_binary_resources": module("core.reception_binary_resources", prepare_binary_worker_command=resource_check),
        }
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            driver = root / "playwright" / "driver" / ("node.exe" if entry.os.name == "nt" else "node")
            driver.parent.mkdir(parents=True)
            driver.touch()
            on_path = str(Path(sys.executable).resolve())
            for packaged, discovered, expected in (
                (False, None, str(driver.resolve())),
                (False, on_path, on_path),
                (True, on_path, str(driver.resolve())),
            ):
                with self.subTest(packaged=packaged, discovered=bool(discovered)), \
                        patch.dict(sys.modules, modules), patch.object(entry, "PROJECT_ROOT", root), \
                        patch("sysconfig.get_path", return_value=folder), \
                        patch.object(entry.sys, "frozen", packaged, create=True), \
                        patch.object(entry.shutil, "which", return_value=discovered), \
                        patch.object(entry.socket, "socket") as listener:
                    listener.return_value.__enter__.return_value.getsockname.return_value = ("127.0.0.1", 23456)
                    self.assertEqual(entry.prepare_runtime()[0], expected)
                    resource_check.assert_called_once_with(expected)
                resource_check.reset_mock()

    def test_missing_runtime_never_configures_or_opens_workbench(self):
        configure, resource_check, debugging = Mock(), Mock(), Mock()
        modules = {
            "scripts.run_native_reception": module("scripts.run_native_reception", configure_environment=configure),
            "core.reception_debugging": module("core.reception_debugging", configure_owned_debugging=debugging),
            "core.reception_binary_resources": module("core.reception_binary_resources", prepare_binary_worker_command=resource_check),
        }
        with tempfile.TemporaryDirectory() as empty, patch("sysconfig.get_path", return_value=empty), \
                patch.dict(sys.modules, modules), patch.object(entry.shutil, "which", return_value=None), \
                patch.object(entry.socket, "socket") as socket:
            with self.assertRaisesRegex(RuntimeError, "^integrated_reception_node_unavailable$"):
                entry.prepare_runtime()
        configure.assert_not_called()
        resource_check.assert_not_called()
        debugging.assert_not_called()
        socket.assert_not_called()

    def test_qt_unsupported_ephemeral_port_is_reselected_with_a_bound(self):
        configure, resource_check, debugging = Mock(), Mock(), Mock(return_value=object())
        modules = {
            "scripts.run_native_reception": module("scripts.run_native_reception", configure_environment=configure),
            "core.reception_debugging": module("core.reception_debugging", configure_owned_debugging=debugging),
            "core.reception_binary_resources": module("core.reception_binary_resources", prepare_binary_worker_command=resource_check),
        }
        reservation = Mock()
        reservation.__enter__ = Mock(return_value=reservation)
        reservation.__exit__ = Mock(return_value=False)
        reservation.getsockname.side_effect = [("127.0.0.1", 65535), ("127.0.0.1", 23456)]
        with patch.dict(sys.modules, modules), patch.object(entry.shutil, "which", return_value=sys.executable), \
                patch.object(entry.socket, "socket", return_value=reservation) as sockets:
            entry.prepare_runtime()
        self.assertEqual(sockets.call_count, 2)
        debugging.assert_called_once_with(23456, entry.os.environ)
        debugging.reset_mock()
        reservation.getsockname.side_effect = None
        reservation.getsockname.return_value = ("127.0.0.1", 65535)
        with patch.dict(sys.modules, modules), patch.object(entry.shutil, "which", return_value=sys.executable), \
                patch.object(entry.socket, "socket", return_value=reservation) as sockets:
            with self.assertRaisesRegex(RuntimeError, "^integrated_reception_port_unavailable$"):
                entry.prepare_runtime()
        self.assertEqual(sockets.call_count, 3)
        debugging.assert_not_called()

    def test_original_app_receives_exact_factory_without_auto_enable(self):
        config, host, bundle = object(), object(), object()
        create = Mock(return_value=bundle)
        app = module("app", main=Mock(return_value=0))
        instance = Mock(return_value=True)
        factory_module = module("ui.reception_store_dual_factory", create_dual_store_reception_bundle=create)
        with patch.dict(sys.modules, {"app": app, "ui.reception_store_dual_factory": factory_module,
                "core.application_instance": module("core.application_instance", ensure_single_instance=instance)}), \
                patch.object(entry, "prepare_runtime", return_value=("NODE_PATH", config)), \
                patch.object(entry.os, "chdir") as chdir:
            self.assertEqual(entry.main(), 0)
        chdir.assert_called_once_with(entry.PROJECT_ROOT)
        instance.assert_called_once_with()
        create.assert_not_called()
        factory = app.main.call_args.kwargs["store_runtime_factory"]
        self.assertIs(factory(host), bundle)
        create.assert_called_once_with(host, config, node_executable="NODE_PATH", preload_transport=False)

    def test_duplicate_application_never_constructs_bundle(self):
        create = Mock()
        app = module("app", main=Mock())
        instance = Mock(return_value=False)
        factory_module = module("ui.reception_store_dual_factory", create_dual_store_reception_bundle=create)
        imports = []
        original_import = __import__
        def track_import(name, *args, **kwargs):
            imports.append(name)
            return original_import(name, *args, **kwargs)
        with patch.dict(sys.modules, {"app": app, "ui.reception_store_dual_factory": factory_module,
                "core.application_instance": module("core.application_instance", ensure_single_instance=instance)}), \
                patch("builtins.__import__", side_effect=track_import), \
                patch.object(entry, "prepare_runtime") as prepare, \
                patch.object(entry.os, "chdir"):
            self.assertEqual(entry.main(), 3)
        self.assertNotIn("app", imports)
        self.assertNotIn("ui.reception_store_dual_factory", imports)
        prepare.assert_not_called()
        app.main.assert_not_called()
        create.assert_not_called()

    def test_app_main_preserves_default_and_forwards_explicit_factory(self):
        tree = ast.parse((entry.PROJECT_ROOT / "app.py").read_text("utf-8"))
        main = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "main")
        assignment = next(node for node in main.body if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "window" for target in node.targets))
        fn = ast.parse("def construct(*, store_runtime_factory=None):\n    pass\n").body[0]
        fn.body = [copy.deepcopy(assignment), ast.Return(value=ast.Name(id="window", ctx=ast.Load()))]
        window = Mock(return_value=object())
        scope = {"MainWindow": window}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[fn], type_ignores=[])), "<actual-app-window-construction>", "exec"), scope)
        scope["construct"]()
        window.assert_called_once_with()
        window.reset_mock()
        factory = Mock()
        scope["construct"](store_runtime_factory=factory)
        window.assert_called_once_with(store_runtime_factory=factory)
        factory.assert_not_called()


if __name__ == "__main__":
    unittest.main()
