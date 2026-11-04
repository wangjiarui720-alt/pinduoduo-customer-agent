"""Actual MainWindow constructor prefix/native creation AST; no Qt/app/profile."""
import ast
import copy
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import Mock, patch


PATH = Path(__file__).resolve().parents[1] / "ui/main_ui.py"


def actual_nodes():
    tree = ast.parse(PATH.read_text("utf-8"))
    cls = next(x for x in tree.body if isinstance(x, ast.ClassDef) and x.name == "MainWindow")
    return {n.name: n for n in cls.body if isinstance(n, ast.FunctionDef)}


class MainFactoryInjectionTests(unittest.TestCase):
    def construct(self, **kwargs):
        nodes = actual_nodes()
        init = copy.deepcopy(nodes["__init__"])
        end = next(i for i, node in enumerate(init.body) if isinstance(node, ast.Expr)
                   and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Attribute)
                   and node.value.func.attr == "setTitleBar")
        init.body = init.body[:end]  # Real validation/base-init/storage; no widgets.
        base_init = Mock()
        self.last_base_init = base_init
        class Base:
            def __init__(self):
                base_init()
        cls = ast.ClassDef(name="MainWindow", bases=[ast.Name(id="Base", ctx=ast.Load())],
                           keywords=[], body=[init], decorator_list=[])
        env = {"Base": Base}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[])), "<actual-main-init-prefix>", "exec"), env)
        return env["MainWindow"](**kwargs), base_init

    def native_creation(self, window):
        nodes = actual_nodes()
        lazy = nodes["_load_views"]
        imp = next(x for x in lazy.body if isinstance(x, ast.ImportFrom) and x.module == "ui.reception_store_factory")
        assign = next(x for x in lazy.body if isinstance(x, ast.Assign) and any(
            isinstance(t, ast.Attribute) and t.attr == "native_reception_view" for t in x.targets))
        fn = ast.parse("def create(self):\n    pass\n").body[0]
        fn.body = [copy.deepcopy(imp), copy.deepcopy(assign)]
        default = Mock(name="default_store_factory")
        module = ModuleType("ui.reception_store_factory")
        module.create_store_reception_bundle = default
        native = Mock(return_value=object())
        env = {"NativeReceptionUI": native}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[fn], type_ignores=[])), "<actual-main-native-creation>", "exec"), env)
        with patch.dict(sys.modules, {"ui.reception_store_factory": module}):
            env["create"](window)
        return native, default

    def test_default_constructor_keeps_original_factory_without_calling_it(self):
        window, base = self.construct()
        base.assert_called_once()
        self.assertIsNone(window._store_runtime_factory)
        native, default = self.native_creation(window)
        native.assert_called_once_with(window, enable_cache_observer=True, import_legacy=False,
                                       store_runtime_factory=default)
        default.assert_not_called()

    def test_custom_factory_is_forwarded_by_identity_without_execution_or_default_replacement(self):
        custom = Mock(name="explicit_cdp_factory")
        window, _ = self.construct(store_runtime_factory=custom)
        native, default = self.native_creation(window)
        self.assertIs(window._store_runtime_factory, custom)
        native.assert_called_once_with(window, enable_cache_observer=True, import_legacy=False,
                                       store_runtime_factory=custom)
        custom.assert_not_called()
        default.assert_not_called()

    def test_falsey_callable_factory_is_preserved(self):
        class Factory:
            def __bool__(self):
                return False
            def __call__(self, host):
                raise AssertionError("constructor must not execute factory")
        custom = Factory()
        window, _ = self.construct(store_runtime_factory=custom)
        native, default = self.native_creation(window)
        self.assertIs(native.call_args.kwargs["store_runtime_factory"], custom)
        default.assert_not_called()

    def test_invalid_factory_is_rejected_before_base_widget_initialization(self):
        for value in (False, 0, "factory", [], {}):
            with self.subTest(value=type(value).__name__):
                with self.assertRaisesRegex(ValueError, "^store_runtime_factory_must_be_callable$"):
                    self.construct(store_runtime_factory=value)
                self.last_base_init.assert_not_called()

    def test_constructor_option_is_keyword_only_and_default_none(self):
        init = actual_nodes()["__init__"]
        self.assertEqual([a.arg for a in init.args.args], ["self"])
        self.assertEqual([a.arg for a in init.args.kwonlyargs], ["store_runtime_factory"])
        self.assertEqual(ast.literal_eval(init.args.kw_defaults[0]), None)


if __name__ == "__main__":
    unittest.main()
