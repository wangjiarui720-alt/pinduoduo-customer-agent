"""Run the real QA main with fake Qt/UI/diagnostics; never opens a profile."""
from contextlib import ExitStack, redirect_stdout
import io
from types import ModuleType, SimpleNamespace
import sys
import unittest
from unittest.mock import Mock, patch

from scripts import run_reception_auto_reply_test as qa


class QaRuntimeLifecycleTests(unittest.TestCase):
    def run_main(self, *, failure=None, blocked=False):
        diagnostic = Mock()
        diagnostic.install.return_value = diagnostic
        diagnostic_factory = Mock(return_value=diagnostic)
        app = Mock()
        app.exec.return_value = 0
        app.primaryScreen.return_value.availableGeometry.return_value = SimpleNamespace(width=lambda: 1200, height=lambda: 900)
        timer, monitor, ui = Mock(), Mock(), Mock()
        ui._host_lock_failed = blocked
        ui._registry_error = ui._catalog_error = False
        ui.auto_controller = object()
        ui.registry, ui.browsers = object(), {}
        browser = SimpleNamespace(view=object())
        ui.open_session.side_effect = lambda sid: ui.browsers.setdefault(sid, browser)
        native_ui_factory = Mock(return_value=ui)
        posted_events = Mock()
        if failure == "bind_application":
            diagnostic.bind_application.side_effect = RuntimeError("synthetic-bind")
        elif failure == "event_loop":
            app.exec.side_effect = RuntimeError("synthetic-loop")
        elif failure == "timer_stop":
            timer.stop.side_effect = RuntimeError("synthetic-stop")
        elif failure == "ui_dispose":
            ui.dispose.side_effect = RuntimeError("synthetic-dispose")
        elif failure == "monitor_cancel":
            monitor.cancel.side_effect = RuntimeError("synthetic-cancel")
        elif failure == "posted_events":
            posted_events.side_effect = RuntimeError("synthetic-posted")
        elif failure == "process_events":
            app.processEvents.side_effect = RuntimeError("synthetic-events")

        class Application:
            setAttribute = Mock()

            def __new__(cls, *_):
                if failure == "app_constructor":
                    raise RuntimeError("synthetic-app")
                return app

        class Timer:
            def __new__(cls, *_):
                return timer

            @staticmethod
            def singleShot(_, callback):
                callback()  # Only the fake ui.open_session, never a browser.

        definitions = {
            "PyQt6.QtCore": {"Qt": SimpleNamespace(ApplicationAttribute=SimpleNamespace(AA_ShareOpenGLContexts=1)),
                "QTimer": Timer, "QCoreApplication": SimpleNamespace(sendPostedEvents=posted_events),
                "QEvent": SimpleNamespace(Type=SimpleNamespace(DeferredDelete=1))},
            "PyQt6.QtGui": {"QFont": Mock()},
            "PyQt6.QtWidgets": {"QApplication": Application},
            "scripts.reception_runtime_diagnostics": {"RuntimeDiagnostics": diagnostic_factory},
            "ui.native_reception": {"NativeReceptionUI": native_ui_factory},
        }
        modules = {}
        for name, attributes in definitions.items():
            module = ModuleType(name)
            module.__dict__.update(attributes)
            modules[name] = module
        sid, permit = "12345678123442348234123456789abc", "87654321876543218765432187654321"
        output, raised, exit_code = io.StringIO(), None, None
        with ExitStack() as stack:
            stack.enter_context(patch.dict(sys.modules, modules))
            stack.enter_context(patch.object(qa, "permit_available", return_value=True))
            stack.enter_context(patch.object(qa, "read_candidate", return_value="Synthetic reviewed candidate"))
            stack.enter_context(patch.object(qa, "configure_environment"))
            stack.enter_context(patch.object(qa, "OneShotEngine"))
            stack.enter_context(patch.object(qa, "make_controller_factory", return_value=Mock()))
            stack.enter_context(patch.object(qa, "choose_existing_douyin", return_value={"session_id": sid}))
            stack.enter_context(patch.object(qa, "add_qa_review"))
            stack.enter_context(patch.object(qa, "OneShotAcceptance", return_value=monitor))
            stack.enter_context(redirect_stdout(output))
            try:
                exit_code = qa.main(["--session-id", sid, "--candidate-file", "synthetic.txt",
                    "--permit-id", permit, "--send-protocol", "native_sdk_v1"])
            except RuntimeError as error:
                raised = type(error)  # Never store or print exception values.
        return SimpleNamespace(diagnostic=diagnostic, factory=diagnostic_factory, app=app, timer=timer,
            monitor=monitor, ui=ui, native_ui_factory=native_ui_factory, posted_events=posted_events,
            browser=browser, exit_code=exit_code, raised=raised, output=output.getvalue())

    def test_normal_main_installs_default_safe_hooks_binds_app_renderer_and_closes(self):
        result = self.run_main()
        self.assertEqual(result.exit_code, 0)
        self.assertIsNone(result.raised)
        self.assertFalse(result.diagnostic.install.call_args.kwargs["python"])
        self.assertTrue(result.diagnostic.install.call_args.kwargs["qt"])
        result.diagnostic.bind_application.assert_called_once_with(result.app)
        result.diagnostic.bind_renderer.assert_called_once_with(result.browser.view)
        self.assertEqual([call.args[0] for call in result.diagnostic.lifecycle.call_args_list],
                         ["startup", "event_loop_start", "event_loop_exit", "shutdown"])
        result.diagnostic.lifecycle.assert_any_call("event_loop_exit", exit_code=0)
        result.diagnostic.close.assert_called_once()
        result.ui.dispose.assert_called_once()
        result.monitor.cancel.assert_called_once()

    def test_application_constructor_failure_records_exception_and_always_restores_diagnostics(self):
        result = self.run_main(failure="app_constructor")
        self.assertEqual(result.exit_code, 2)
        self.assertIsNone(result.raised)
        result.diagnostic.python_exception.assert_called_once()
        result.diagnostic.bind_application.assert_not_called()
        result.native_ui_factory.assert_not_called()
        result.posted_events.assert_not_called()
        result.diagnostic.close.assert_called_once()

    def test_application_binding_failure_also_runs_finally_and_closes(self):
        result = self.run_main(failure="bind_application")
        self.assertEqual(result.exit_code, 2)
        result.diagnostic.python_exception.assert_called_once()
        result.native_ui_factory.assert_not_called()
        result.diagnostic.close.assert_called_once()

    def test_event_loop_python_failure_is_recorded_without_faking_a_normal_exit_event(self):
        result = self.run_main(failure="event_loop")
        self.assertEqual(result.exit_code, 2)
        result.diagnostic.python_exception.assert_called_once()
        self.assertNotIn("event_loop_exit", [call.args[0] for call in result.diagnostic.lifecycle.call_args_list])
        result.diagnostic.close.assert_called_once()

    def test_blocked_host_early_return_still_closes_and_never_enters_event_loop(self):
        result = self.run_main(blocked=True)
        self.assertEqual(result.exit_code, 3)
        result.app.exec.assert_not_called()
        result.diagnostic.bind_renderer.assert_not_called()
        result.monitor.cancel.assert_not_called()
        result.diagnostic.close.assert_called_once()

    def test_each_cleanup_failure_cannot_bypass_diagnostics_close(self):
        for failure in ("timer_stop", "ui_dispose", "monitor_cancel", "posted_events", "process_events"):
            with self.subTest(failure=failure):
                result = self.run_main(failure=failure)
                self.assertIs(result.raised, RuntimeError)
                result.diagnostic.lifecycle.assert_any_call("event_loop_exit", exit_code=0)
                result.diagnostic.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
