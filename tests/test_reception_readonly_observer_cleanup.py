"""Execute the real main.finally AST with fakes; no main/Qt/profile startup."""
import ast
import copy
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


SOURCE = Path(__file__).resolve().parents[1] / "scripts/run_reception_readonly_diagnostics.py"


def actual_cleanup():
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    main = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "main")
    final = next(node.finalbody for node in main.body if isinstance(node, ast.Try) and node.finalbody)
    function = ast.parse("""def cleanup(ui, observer, timer, diagnostics, app, result, owned_lock, save, QCoreApplication, QEvent, observer_disposed=False):
    pass
""").body[0]
    helpers = [copy.deepcopy(node) for node in main.body if isinstance(node, ast.FunctionDef)
               and node.name in {"cleanup_failure", "dispose_observer_once"}]
    function.body = helpers + copy.deepcopy(final)
    namespace = {}
    exec(compile(ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[])),
                 "<actual-readonly-main-finally>", "exec"), namespace)
    return namespace["cleanup"]


class ReadonlyObserverCleanupTests(unittest.TestCase):
    def run_cleanup(self, failures=(), *, ui_present=True, observer_present=True, dispose_result=True,
                    initial_failures=(), observer_disposed=False):
        calls, saved = [], []

        def action(name, returned=None):
            def invoke(*args):
                calls.append(name)
                if name in failures:
                    raise RuntimeError("PRIVATE_EXCEPTION_CUSTOMER_URL_TOKEN")
                return returned
            return Mock(side_effect=invoke)

        timer = SimpleNamespace(stop=action("timer"))
        observer = SimpleNamespace(dispose=action("observer")) if observer_present else None
        ui = SimpleNamespace(dispose=action("ui", dispose_result), _host_lock=None) if ui_present else None
        diagnostics = SimpleNamespace(close=action("diagnostics"))
        app = SimpleNamespace(processEvents=action("process_events"))
        result = {"host_lock_released": False, "status": "sample_complete",
                  "cleanup_status": "pending", "cleanup_failures": list(initial_failures)}

        def save():
            calls.append("save")
            if "save" in failures:
                raise RuntimeError("PRIVATE_SAVE_PATH")
            saved.append(copy.deepcopy(result))

        actual_cleanup()(ui, observer, timer, diagnostics, app, result, True, save,
            SimpleNamespace(sendPostedEvents=action("posted_events")),
            SimpleNamespace(Type=SimpleNamespace(DeferredDelete=1)),observer_disposed=observer_disposed)
        return SimpleNamespace(calls=calls, saved=saved, result=result, timer=timer,
                               observer=observer, ui=ui, diagnostics=diagnostics)

    def test_success_restores_hooks_releases_host_and_saves_fixed_cleanup_metadata(self):
        state = self.run_cleanup()
        self.assertEqual(state.calls, ["timer", "observer", "ui", "posted_events", "process_events", "diagnostics", "save"])
        self.assertTrue(state.result["host_lock_released"])
        self.assertEqual(state.result["cleanup_status"], "complete")
        self.assertEqual(state.result["cleanup_failures"], [])
        self.assertEqual(state.saved[-1], state.result)
        self.assertEqual(state.result["status"], "sample_complete")

    def test_each_failure_cannot_skip_any_later_cleanup_or_echo_exception_values(self):
        codes = {"timer": "TIMER_STOP_FAILED", "observer": "OBSERVER_DISPOSE_FAILED",
            "ui": "UI_DISPOSE_FAILED", "posted_events": "POSTED_EVENTS_FAILED",
            "process_events": "PROCESS_EVENTS_FAILED", "diagnostics": "DIAGNOSTICS_CLOSE_FAILED",
            "save": "FINAL_SAVE_FAILED"}
        for failure, code in codes.items():
            with self.subTest(failure=failure):
                state = self.run_cleanup((failure,))
                self.assertEqual(state.calls, ["timer", "observer", "ui", "posted_events", "process_events", "diagnostics", "save"])
                self.assertEqual(state.result["cleanup_status"], "partial")
                self.assertEqual(state.result["cleanup_failures"], [code])
                state.diagnostics.close.assert_called_once()
                state.ui.dispose.assert_called_once()
                self.assertEqual(state.result["host_lock_released"], failure != "ui")
                if failure != "save":
                    self.assertEqual(state.saved[-1], state.result)
                self.assertNotIn("PRIVATE", json.dumps(state.result) + json.dumps(state.saved))

    def test_multiple_failures_early_startup_and_retained_lock_remain_honest(self):
        state = self.run_cleanup(("timer", "observer", "posted_events", "diagnostics"))
        self.assertEqual(state.result["cleanup_failures"], ["TIMER_STOP_FAILED", "OBSERVER_DISPOSE_FAILED",
            "POSTED_EVENTS_FAILED", "DIAGNOSTICS_CLOSE_FAILED"])
        self.assertTrue(state.result["host_lock_released"])
        self.assertEqual(state.saved[-1], state.result)
        absent = self.run_cleanup(ui_present=False, observer_present=False)
        self.assertFalse(absent.result["host_lock_released"])
        self.assertEqual(absent.result["cleanup_status"], "complete")
        held = self.run_cleanup(dispose_result=False)
        self.assertFalse(held.result["host_lock_released"])
        self.assertEqual(held.result["status"], "sample_complete")
        self.assertEqual(held.calls[-2:], ["diagnostics", "save"])

    def test_pre_quit_observer_failure_is_preserved_and_finally_never_retries_it(self):
        state=self.run_cleanup(initial_failures=("OBSERVER_DISPOSE_FAILED",),observer_disposed=True)
        state.observer.dispose.assert_not_called()
        self.assertEqual(state.result["cleanup_status"],"partial")
        self.assertEqual(state.result["cleanup_failures"],["OBSERVER_DISPOSE_FAILED"])
        self.assertEqual(state.calls,["timer","ui","posted_events","process_events","diagnostics","save"])
        self.assertEqual(state.saved[-1],state.result)


class ReadonlyReadinessMetadataTests(unittest.TestCase):
    def context(self):
        from tests.test_reception_readonly_completion import ReadonlyCompletionTests
        return ReadonlyCompletionTests().context()

    def test_actual_poll_reports_fixed_ready_and_chat_route_without_raw_values(self):
        ctx, functions = self.context()
        functions["poll"]()
        self.assertEqual((ctx.result["last_page_state"], ctx.result["last_route"]), ("ready", "chat_url"))
        self.assertEqual(len(ctx.queue), 1)
        self.assertNotIn("https://", json.dumps(ctx.result))
        self.assertNotIn("PRIVATE", json.dumps(ctx.result))

    def test_blocked_poll_saves_loading_login_error_and_unknown_classifications(self):
        ctx, functions = self.context()
        ctx.browser.session["entry_url"] = "https://im.jinritemai.com/pc_seller_v2/main/workbench"
        ctx.browser.session["login_url"] = ctx.browser.session["entry_url"]
        ctx.route = ctx.browser.session["entry_url"]
        ctx.ui.page_states[ctx.args.session_id] = ("loading", "PRIVATE_ERROR_BODY")
        functions["poll"]()
        self.assertEqual((ctx.result["last_page_state"], ctx.result["last_route"]), ("loading", "login_url"))
        self.assertEqual(len(ctx.saved), 1)
        # An entry address alone does not prove it is a configured login URL.
        ctx.browser.session.pop("login_url")
        functions["poll"]()
        self.assertEqual((ctx.result["last_page_state"], ctx.result["last_route"]), ("loading", "other"))
        for page_state, expected in (("error", "error"), ("PRIVATE_STATE", "unknown"), (True, "unknown")):
            ctx.ui.page_states[ctx.args.session_id] = (page_state, "PRIVATE_ERROR_BODY")
            ctx.route = "https://example.invalid/PRIVATE_URL"
            functions["poll"]()
            self.assertEqual((ctx.result["last_page_state"], ctx.result["last_route"]), (expected, "other"))
        ctx.ui.page_states.clear()
        functions["poll"]()
        self.assertEqual(ctx.result["last_page_state"], "not_opened")
        self.assertEqual(ctx.queue, [])
        self.assertNotIn("PRIVATE", json.dumps(ctx.saved))

    def test_unowned_poll_does_not_read_url_and_url_failure_keeps_only_fixed_unknown(self):
        ctx, functions = self.context()
        ctx.browser.view.url = Mock(side_effect=RuntimeError("PRIVATE_URL_EXCEPTION"))
        ctx.record["identity_verified"] = False
        functions["poll"]()
        ctx.browser.view.url.assert_not_called()
        self.assertEqual(ctx.result["status"], "owned_page_or_binding_changed")
        ctx, functions = self.context()
        ctx.browser.view.url = Mock(side_effect=RuntimeError("PRIVATE_URL_EXCEPTION"))
        functions["poll"]()
        self.assertEqual((ctx.result["last_page_state"], ctx.result["last_route"]), ("unknown", "other"))
        self.assertEqual(ctx.queue, [])
        self.assertNotIn("PRIVATE", json.dumps(ctx.saved))


class ReadonlyDeferredStartupTests(unittest.TestCase):
    def main_ast(self):
        tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
        return next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "main")

    def test_defer_is_opt_in_and_requires_observer_before_any_startup(self):
        main = self.main_ast()
        defaults = dict(zip((arg.arg for arg in main.args.kwonlyargs), main.args.kw_defaults))
        self.assertIs(defaults["defer_initial_load"].value, False)
        self.assertIs(defaults["sample_while_loading"].value, False)
        function = copy.deepcopy(main)
        function.name = "validate_only"
        function.body = []
        for node in main.body:
            if not isinstance(node, ast.If):
                break
            function.body.append(copy.deepcopy(node))
        function.body.append(ast.Return(value=ast.Constant(value=True)))
        namespace = {}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[])), "<actual-readonly-startup-guards>", "exec"), namespace)
        guard = namespace["validate_only"]
        self.assertTrue(guard())
        self.assertTrue(guard(defer_initial_load=True, observer_factory=lambda *_: None))
        for value in (True, 1, "true", None):
            with self.assertRaisesRegex(ValueError, "^deferred_navigation_requires_observer$"):
                guard(defer_initial_load=value)

    def test_actual_readonly_browser_default_open_unchanged_and_deferred_only_blank_until_release(self):
        calls = []
        platform_tree = ast.parse((SOURCE.parents[1] / "ui/platform_browser.py").read_text(encoding="utf-8"))
        platform_class = next(node for node in platform_tree.body if isinstance(node, ast.ClassDef) and node.name == "PlatformBrowser")
        platform_open = next(node for node in platform_class.body if isinstance(node, ast.FunctionDef) and node.name == "open")
        base_namespace = {"QUrl": lambda value: value}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[copy.deepcopy(platform_open)], type_ignores=[])),
            "<actual-platform-browser-open>", "exec"), base_namespace)
        class BaseBrowser:
            def __init__(self, session, parent):
                self.address = ""
                self._initial_url = session["entry_url"]
                def load(url):
                    self.address = url
                    calls.append(("load", url))
                self.view = SimpleNamespace(url=lambda: SimpleNamespace(isEmpty=lambda: not self.address), load=load)
        # Reuse the production guard, rather than a stub that only records the
        # super call and would miss its actual no-op on an existing blank URL.
        BaseBrowser.open = base_namespace["open"]
        node = next(node for node in self.main_ast().body if isinstance(node, ast.ClassDef) and node.name == "ReadOnlyBrowser")
        for deferred in (False, True):
            calls.clear()
            namespace = {"PlatformBrowser": BaseBrowser, "defer_initial_load": deferred, "normal_initial_login": False,
                         "QUrl": lambda value: value, "diagnostics": SimpleNamespace(bind_renderer=Mock())}
            exec(compile(ast.fix_missing_locations(ast.Module(body=[copy.deepcopy(node)], type_ignores=[])),
                "<actual-readonly-browser-class>", "exec"), namespace)
            browser = namespace["ReadOnlyBrowser"]({"entry_url": "SYNTHETIC_TARGET"})
            browser.open()
            if deferred:
                self.assertEqual(calls, [("load", "about:blank")])
                browser.open()
                self.assertEqual(calls, [("load", "about:blank")])
                BaseBrowser.open(browser)
                self.assertEqual(calls, [("load", "about:blank")])
                browser.release_initial_open()
                self.assertEqual(calls, [("load", "about:blank"), ("load", "SYNTHETIC_TARGET")])
                self.assertEqual(browser.address, "SYNTHETIC_TARGET")
                self.assertTrue(browser._initial_open_released)
                browser.release_initial_open()
                browser.release_initial_open()
                browser.open()
                self.assertEqual(calls, [("load", "about:blank"), ("load", "SYNTHETIC_TARGET")])
            else:
                self.assertEqual(calls, [("load", "SYNTHETIC_TARGET")])
                browser.open()
                browser.release_initial_open()
                self.assertEqual(calls, [("load", "SYNTHETIC_TARGET")])

    def test_actual_finish_save_oserror_in_any_phase_does_not_escape_callback_or_skip_quit(self):
        main = self.main_ast()
        functions = [copy.deepcopy(node) for node in main.body if isinstance(node, ast.FunctionDef)
                     and node.name in {"save", "finish", "cleanup_failure", "dispose_observer_once"}]
        factory = ast.parse("""def factory(result, OUTPUT, os, timer, app):
    pass
""").body[0]
        factory.body = ast.parse("observer=None\nobserver_disposed=False\nfinishing=False\npending=None").body + functions + ast.parse("return finish").body
        namespace = {"json": json}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[factory], type_ignores=[])),
            "<actual-readonly-save-and-finish>", "exec"), namespace)
        for failure in ("mkdir", "write", "replace"):
            with self.subTest(failure=failure):
                parent, temporary, output = Mock(), Mock(), Mock()
                output.parent, output.with_suffix.return_value = parent, temporary
                replace = Mock()
                action = {"mkdir": parent.mkdir, "write": temporary.write_text, "replace": replace}[failure]
                action.side_effect = OSError("PRIVATE_PATH_CUSTOMER_BODY")
                result, timer, app = {"write_failed": False}, Mock(), Mock()
                finish = namespace["factory"](result, output, SimpleNamespace(replace=replace), timer, app)
                finish("sample_complete")
                self.assertTrue(result["write_failed"])
                self.assertEqual(result["status"], "sample_complete")
                app.quit.assert_called_once()
                self.assertNotIn("PRIVATE", json.dumps(result))


if __name__ == "__main__":
    unittest.main()
