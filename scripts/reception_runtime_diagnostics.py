"""Privacy bounded JSONL diagnostics; importing installs nothing.

Use ``RuntimeDiagnostics(path).install(python=False)`` and close in finally.
Bind Qt application/renderer signals explicitly. Call lifecycle('event_loop_exit',
exit_code=code) after app.exec(); a missing exit event is not an exception proof.

Qt message/context/exception values are never formatted or forwarded. The Qt
handler only records severity; it does not quit, abort, restart or suppress Qt's
native fatal termination. Previous hooks and signal connections are restored on
close. Python hooks are OFF by default: explicitly replacing sys.excepthook can
change PyQt's default uncaught-callback termination behavior. The optional
python=True mode is for separate development diagnosis, not normal reception.

Optional faulthandler output is a separate local file, containing Python stack
filenames/functions/lines, never locals. It is not the sanitized JSONL stream.
An already enabled faulthandler is left untouched. No atexit/process monkeypatch,
stderr filter, platform, model, credential, profile, network or sending access.
"""
from __future__ import annotations

import faulthandler
import json
import math
from pathlib import Path
import re
import sys
import threading
import time


_EXCEPTIONS = {cls: cls.__name__ for cls in (
    RuntimeError, ValueError, TypeError, AssertionError, KeyError, IndexError,
    AttributeError, OSError, FileNotFoundError, PermissionError, TimeoutError,
    MemoryError, SystemError, ImportError, ModuleNotFoundError, ZeroDivisionError,
    NotImplementedError, RecursionError, KeyboardInterrupt, SystemExit,
)}
_QT_SEVERITIES = {1: "warning", 2: "critical", 3: "fatal"}
_RENDER_STATUSES = {0: "normal", 1: "abnormal", 2: "crashed", 3: "killed"}
_PHASES = {"startup", "event_loop_start", "about_to_quit", "event_loop_exit",
           "application_destroyed", "shutdown", "diagnostics_closed"}
_SAFE_PART = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]{0,79}$")


def _integer(value, low=-2147483648, high=4294967295):
    return value if type(value) is int and low <= value <= high else None


def _enum_integer(value):
    if type(value) is int:
        return value
    try:
        result = value.value
    except Exception:
        return None
    return result if type(result) is int else None


class RuntimeDiagnostics:
    """One explicit hook lifecycle. All writes are flushed, thread serialized.

    path and/or stream receive sanitized JSONL; absent both, use stderr. Caller
    owns a supplied stream. Logging failures never escape into Qt callbacks and
    are exposed as write_failed. Install/close Qt hooks on the UI/main thread.
    """

    def __init__(self, path=None, *, project_root=None, stream=None, clock=time.monotonic):
        self.project_root = Path(project_root or Path(__file__).resolve().parents[1]).resolve()
        self._clock, self._started = clock, clock()
        self._lock = threading.RLock()
        self._sequence = 0
        self._closed = self._installed = self.write_failed = False
        self._file = None
        self._sinks = []
        if path is not None:
            destination = Path(path)
            destination.parent.mkdir(parents=True, exist_ok=True)
            self._file = destination.open("a", encoding="utf-8", newline="\n", buffering=1)
            self._sinks.append(self._file)
        if stream is not None:
            self._sinks.append(stream)
        if not self._sinks:
            self._sinks.append(sys.stderr)
        self._qt_install = self._previous_qt = None
        self._previous_python = self._previous_thread = None
        self._python_installed = self._thread_installed = False
        self._qt_callback = self._on_qt_message
        self._python_callback = self._on_python_exception
        self._thread_callback = self._on_thread_exception
        self._connections = []
        self._fault_stream = None
        self._fault_owned = False

    def _emit(self, event, **fields):
        with self._lock:
            if self._closed:
                return
            self._sequence = min(self._sequence + 1, 2147483647)
            try:
                elapsed = self._clock() - self._started
                elapsed_ms = int(max(0, min(elapsed, 1e9)) * 1000) if math.isfinite(elapsed) else 0
            except Exception:
                elapsed_ms = 0
            line = json.dumps({"schema_version": 1, "event": event, "sequence": self._sequence,
                "elapsed_ms": elapsed_ms, **fields}, ensure_ascii=True, separators=(",", ":")) + "\n"
            for sink in self._sinks:
                try:
                    sink.write(line)
                    sink.flush()
                except Exception:
                    self.write_failed = True

    def lifecycle(self, phase, *, exit_code=None):
        self._emit("lifecycle", phase=phase if isinstance(phase, str) and phase in _PHASES else "other",
                   exit_code=_integer(exit_code))

    def _on_qt_message(self, message_type, _context, _message):
        severity = _QT_SEVERITIES.get(_enum_integer(message_type))
        if severity:
            self._emit("qt_message", severity=severity)

    def renderer_terminated(self, status, exit_code):
        self._emit("renderer_terminated", status=_RENDER_STATUSES.get(_enum_integer(status), "unknown"),
                   exit_code=_integer(exit_code))

    def _project_frames(self, traceback):
        frames, visited = [], 0
        while traceback is not None and visited < 128:
            visited += 1
            try:
                file = Path(traceback.tb_frame.f_code.co_filename).resolve().relative_to(self.project_root)
                parts = (*file.parts[:-1], file.stem)
                if (file.suffix == ".py" and len(parts) <= 8 and all(_SAFE_PART.fullmatch(part)
                        and not re.search(r"\d{7,}|[a-fA-F0-9]{24,}", part) for part in parts)):
                    line = _integer(traceback.tb_lineno, 1, 10000000)
                    if line is not None:
                        frames.append({"file": file.as_posix(), "line": line})
            except (AttributeError, OSError, TypeError, ValueError):
                pass
            traceback = traceback.tb_next
        return frames[-20:]

    def python_exception(self, exception_type, traceback, *, origin="manual"):
        # No exception instance, str(), repr(), source line, function name or locals.
        self._emit("python_uncaught", exception_type=_EXCEPTIONS.get(exception_type, "OtherException"),
            origin=origin if origin in ("main_thread", "python_thread", "manual") else "manual",
            frames=self._project_frames(traceback))

    def _on_python_exception(self, exception_type, _value, traceback):
        self.python_exception(exception_type, traceback, origin="main_thread")

    def _on_thread_exception(self, args):
        self.python_exception(args.exc_type, args.exc_traceback, origin="python_thread")

    def install(self, *, qt=True, python=False, fault_path=None, qt_installer=None):
        if self._closed:
            raise RuntimeError("diagnostics_closed")
        if self._installed:
            return self
        self._installed = True
        if qt:
            if qt_installer is None:
                from PyQt6.QtCore import qInstallMessageHandler
                qt_installer = qInstallMessageHandler
            self._qt_install = qt_installer
            self._previous_qt = qt_installer(self._qt_callback)
        if python:
            self._previous_python, self._previous_thread = sys.excepthook, threading.excepthook
            sys.excepthook, threading.excepthook = self._python_callback, self._thread_callback
            self._python_installed = self._thread_installed = True
        self._emit("hooks_installed", qt=bool(qt), python=bool(python))
        if fault_path is not None:
            self._enable_fault_handler(fault_path)
        return self

    def _enable_fault_handler(self, path):
        if faulthandler.is_enabled():
            self._emit("fault_handler", status="already_enabled")
            return
        stream = None
        try:
            destination = Path(path)
            destination.parent.mkdir(parents=True, exist_ok=True)
            stream = destination.open("a", encoding="utf-8", buffering=1)
            faulthandler.enable(file=stream, all_threads=True)
            self._fault_stream, self._fault_owned = stream, True
            self._emit("fault_handler", status="enabled")
        except Exception:
            if stream is not None:
                stream.close()
            self._emit("fault_handler", status="unavailable")

    def _connect(self, signal, callback):
        if self._closed:
            return False
        try:
            signal.connect(callback)
            self._connections.append((signal, callback))
            return True
        except (AttributeError, RuntimeError, TypeError):
            return False

    def bind_application(self, application):
        connected = self._connect(getattr(application, "aboutToQuit", None),
                                  lambda: self.lifecycle("about_to_quit"))
        self._connect(getattr(application, "destroyed", None), lambda *_: self.lifecycle("application_destroyed"))
        return connected

    def bind_renderer(self, page_or_view):
        return self._connect(getattr(page_or_view, "renderProcessTerminated", None), self.renderer_terminated)

    def close(self):
        if self._closed:
            return
        for signal, callback in reversed(self._connections):
            try:
                signal.disconnect(callback)
            except (AttributeError, RuntimeError, TypeError):
                pass
        self._connections.clear()
        if self._qt_install is not None:
            # Qt has no get-current-handler API. Do not leave a later owner's
            # handler replaced when our scope closes.
            current = self._qt_install(self._previous_qt)
            if current is not self._qt_callback:
                self._qt_install(current)
        if self._python_installed and sys.excepthook is self._python_callback:
            sys.excepthook = self._previous_python
        if self._thread_installed and threading.excepthook is self._thread_callback:
            threading.excepthook = self._previous_thread
        if self._fault_owned:
            faulthandler.disable()
            self._fault_owned = False
            self._fault_stream.close()
            self._fault_stream = None
        self.lifecycle("diagnostics_closed")
        self._closed = True
        if self._file is not None:
            self._file.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


ReceptionRuntimeDiagnostics = RuntimeDiagnostics
