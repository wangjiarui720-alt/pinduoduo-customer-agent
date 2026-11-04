"""No Qt app, WebEngine, account or profile is started by these tests."""
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from scripts import reception_runtime_diagnostics as module
from scripts.reception_runtime_diagnostics import RuntimeDiagnostics


class HandlerSlot:
    def __init__(self, current=None):
        self.current = current

    def __call__(self, callback):
        old, self.current = self.current, callback
        return old


class Signal:
    def __init__(self):
        self.callbacks = []

    def connect(self, callback):
        self.callbacks.append(callback)

    def disconnect(self, callback):
        self.callbacks.remove(callback)

    def emit(self, *args):
        for callback in tuple(self.callbacks):
            callback(*args)


class FlushStream(io.StringIO):
    flush_count = 0

    def flush(self):
        self.flush_count += 1
        super().flush()


class RuntimeDiagnosticsTests(unittest.TestCase):
    @staticmethod
    def rows(stream):
        return [json.loads(line) for line in stream.getvalue().splitlines()]

    def test_qt_fixed_severity_never_formats_context_or_message_and_flushes(self):
        class Private:
            def __str__(self):
                raise AssertionError("must not stringify PRIVATE_MESSAGE")

        stream, previous = FlushStream(), Mock()
        slot = HandlerSlot(previous)
        diagnostic = RuntimeDiagnostics(stream=stream).install(qt_installer=slot)
        for number in (0, 1, 2, 3, 4, 99):
            slot.current(SimpleNamespace(value=number), Private(), Private())
        rows = self.rows(stream)
        self.assertEqual([row["severity"] for row in rows if row["event"] == "qt_message"],
                         ["warning", "critical", "fatal"])
        self.assertEqual(stream.flush_count, len(rows))
        self.assertNotIn("PRIVATE", stream.getvalue())
        previous.assert_not_called()  # Original raw content is never forwarded.
        diagnostic.close()
        self.assertIs(slot.current, previous)
        self.assertFalse(stream.closed)

    def test_python_exception_has_only_allowlisted_class_and_project_filename_line(self):
        class PrivateError(RuntimeError):
            def __str__(self):
                raise AssertionError("do not stringify")

        stream = io.StringIO()
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder) / "project"
            project.mkdir()
            diagnostic = RuntimeDiagnostics(stream=stream, project_root=project)
            for filename, exception_type in ((project / "ui/probe.py", ValueError),
                                              (Path(folder) / "PRIVATE_OUTSIDE.py", PrivateError)):
                try:
                    exec(compile("secret='PRIVATE_CUSTOMER_BODY'\nraise raised('PRIVATE_TOKEN')", str(filename), "exec"),
                         {"raised": exception_type})
                except BaseException as error:
                    diagnostic.python_exception(type(error), error.__traceback__)
            diagnostic.close()
        events = [row for row in self.rows(stream) if row["event"] == "python_uncaught"]
        self.assertEqual(events[0]["exception_type"], "ValueError")
        self.assertEqual(events[0]["frames"], [{"file": "ui/probe.py", "line": 2}])
        self.assertEqual(events[1]["exception_type"], "OtherException")
        self.assertEqual(events[1]["frames"], [])
        self.assertNotIn("PRIVATE", stream.getvalue())
        self.assertNotIn(folder, stream.getvalue())

    def test_python_hooks_are_off_by_default_and_close_restores_only_owned_hooks(self):
        old_python, old_thread = Mock(), Mock()
        with patch.object(sys, "excepthook", old_python), patch.object(threading, "excepthook", old_thread):
            diagnostic = RuntimeDiagnostics(stream=io.StringIO()).install(qt=False)
            self.assertIs(sys.excepthook, old_python)
            self.assertIs(threading.excepthook, old_thread)
            diagnostic.close()
            self.assertIs(sys.excepthook, old_python)

    def test_explicit_development_python_hooks_record_without_private_values_then_restore(self):
        stream, old_python, old_thread = io.StringIO(), Mock(), Mock()
        with patch.object(sys, "excepthook", old_python), patch.object(threading, "excepthook", old_thread):
            diagnostic = RuntimeDiagnostics(stream=stream).install(qt=False, python=True)
            sys.excepthook(ValueError, "PRIVATE_EXCEPTION_BODY", None)
            threading.excepthook(SimpleNamespace(exc_type=RuntimeError, exc_traceback=None,
                                                thread=SimpleNamespace(name="PRIVATE_CUSTOMER")))
            diagnostic.close()
            self.assertIs(sys.excepthook, old_python)
            self.assertIs(threading.excepthook, old_thread)
        events = [row for row in self.rows(stream) if row["event"] == "python_uncaught"]
        self.assertEqual([row["origin"] for row in events], ["main_thread", "python_thread"])
        self.assertNotIn("PRIVATE", stream.getvalue())
        old_python.assert_not_called()
        old_thread.assert_not_called()

    def test_later_hook_owner_is_not_overwritten_by_close_and_close_is_idempotent(self):
        stream, slot, foreign = io.StringIO(), HandlerSlot(Mock()), Mock()
        old_python, old_thread = Mock(), Mock()
        with patch.object(sys, "excepthook", old_python), patch.object(threading, "excepthook", old_thread):
            diagnostic = RuntimeDiagnostics(stream=stream).install(qt_installer=slot, python=True)
            slot.current = foreign
            sys.excepthook = threading.excepthook = foreign
            diagnostic.close()
            self.assertIs(slot.current, foreign)
            self.assertIs(sys.excepthook, foreign)
            self.assertIs(threading.excepthook, foreign)
            before = stream.getvalue()
            diagnostic.close()
            diagnostic.lifecycle("startup")
            self.assertEqual(stream.getvalue(), before)

    def test_renderer_and_application_signals_are_bounded_and_disconnected(self):
        stream = io.StringIO()
        diagnostic = RuntimeDiagnostics(stream=stream)
        app = SimpleNamespace(aboutToQuit=Signal(), destroyed=Signal())
        page = SimpleNamespace(renderProcessTerminated=Signal())
        self.assertTrue(diagnostic.bind_application(app))
        self.assertTrue(diagnostic.bind_renderer(page))
        self.assertFalse(diagnostic.bind_renderer(object()))
        for number in (0, 1, 2, 3, 99):
            page.renderProcessTerminated.emit(SimpleNamespace(value=number), -1073741819)
        page.renderProcessTerminated.emit("PRIVATE_STATUS", True)
        app.aboutToQuit.emit()
        app.destroyed.emit("PRIVATE_QOBJECT")
        rows = self.rows(stream)
        renderer = [row for row in rows if row["event"] == "renderer_terminated"]
        self.assertEqual([row["status"] for row in renderer], ["normal", "abnormal", "crashed", "killed", "unknown", "unknown"])
        self.assertEqual(renderer[0]["exit_code"], -1073741819)
        self.assertIsNone(renderer[-1]["exit_code"])
        self.assertEqual([row["phase"] for row in rows if row["event"] == "lifecycle"],
                         ["about_to_quit", "application_destroyed"])
        diagnostic.close()
        before = stream.getvalue()
        app.aboutToQuit.emit()
        page.renderProcessTerminated.emit(2, 1)
        self.assertEqual(stream.getvalue(), before)
        self.assertNotIn("PRIVATE", before)

    def test_lifecycle_and_exit_fields_allow_only_fixed_enum_and_bounded_integer(self):
        stream = io.StringIO()
        diagnostic = RuntimeDiagnostics(stream=stream)
        diagnostic.lifecycle("startup")
        diagnostic.lifecycle("event_loop_exit", exit_code=1)
        diagnostic.lifecycle("PRIVATE_URL?token=secret", exit_code=True)
        diagnostic.lifecycle("event_loop_exit", exit_code=10**30)
        rows = self.rows(stream)
        self.assertEqual([row["phase"] for row in rows], ["startup", "event_loop_exit", "other", "event_loop_exit"])
        self.assertEqual([row["exit_code"] for row in rows], [None, 1, None, None])
        self.assertNotIn("PRIVATE", stream.getvalue())
        diagnostic.close()

    def test_jsonl_is_immediately_readable_and_supplied_stream_is_not_closed(self):
        stream = io.StringIO()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "runtime.jsonl"
            diagnostic = RuntimeDiagnostics(path, stream=stream)
            diagnostic.lifecycle("startup")
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["phase"], "startup")
            diagnostic.close()
            self.assertEqual(len(path.read_text(encoding="utf-8").splitlines()), 2)
            self.assertTrue(diagnostic._file.closed)
        self.assertFalse(stream.closed)

    def test_logging_failure_does_not_raise_inside_qt_handler(self):
        sink = SimpleNamespace(write=Mock(side_effect=OSError("PRIVATE_DISK_PATH")), flush=Mock())
        diagnostic = RuntimeDiagnostics(stream=sink)
        diagnostic._on_qt_message(2, "PRIVATE_CONTEXT", "PRIVATE_CUSTOMER")
        self.assertTrue(diagnostic.write_failed)
        diagnostic.close()

    def test_fault_handler_is_opt_in_and_does_not_take_over_existing_handler(self):
        stream = io.StringIO()
        with tempfile.TemporaryDirectory() as folder, patch.object(module.faulthandler, "is_enabled", return_value=False), \
                patch.object(module.faulthandler, "enable") as enable, patch.object(module.faulthandler, "disable") as disable:
            diagnostic = RuntimeDiagnostics(stream=stream).install(qt=False, fault_path=Path(folder) / "stack.log")
            fault_stream = enable.call_args.kwargs["file"]
            self.assertFalse(fault_stream.closed)
            self.assertTrue(enable.call_args.kwargs["all_threads"])
            diagnostic.close()
            disable.assert_called_once()
            self.assertTrue(fault_stream.closed)
        with tempfile.TemporaryDirectory() as folder, patch.object(module.faulthandler, "is_enabled", return_value=True), \
                patch.object(module.faulthandler, "enable") as enable, patch.object(module.faulthandler, "disable") as disable:
            path = Path(folder) / "not-created.log"
            diagnostic = RuntimeDiagnostics(stream=io.StringIO()).install(qt=False, fault_path=path)
            diagnostic.close()
            self.assertFalse(path.exists())
            enable.assert_not_called()
            disable.assert_not_called()

    def test_optional_real_fault_stack_in_isolated_python_contains_no_local_values(self):
        code = """
import faulthandler,io,sys
from scripts.reception_runtime_diagnostics import RuntimeDiagnostics
faulthandler.disable()
d=RuntimeDiagnostics(stream=io.StringIO()).install(qt=False,python=False,fault_path=sys.argv[1])
private_value='PRIVATE_CUSTOMER_LOCAL_VALUE'
faulthandler.dump_traceback(file=d._fault_stream,all_threads=False)
d.close()
assert not faulthandler.is_enabled()
"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "stack.log"
            result = subprocess.run([sys.executable, "-X", "utf8", "-c", code, str(path)],
                cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=10, check=True)
            stack = path.read_text(encoding="utf-8")
        self.assertIn("File", stack)
        self.assertNotIn("PRIVATE_CUSTOMER_LOCAL_VALUE", stack)
        self.assertNotIn("PRIVATE", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
