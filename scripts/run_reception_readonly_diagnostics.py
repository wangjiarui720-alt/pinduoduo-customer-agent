"""Bounded runtime diagnosis on an owned page; no controller, models or sends.

The existing native reader runs read-only. The renderer removes customer text,
identifiers and URLs before the callback crosses into Python. The saved account
binding is only compared in memory. This entry never imports the QA permit code.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_native_reception import _session_reference, choose_session, configure_environment

OUTPUT = ROOT / "temp/onedesk-rea/readonly-runtime-observation.json"
RUNTIME_LOG = OUTPUT.with_name("readonly-runtime-lifecycle.jsonl")
FAULT_LOG = OUTPUT.with_name("readonly-runtime-python-stacks.log")
READER_CODES = frozenset({
    "READ_ONLY_NATIVE_ADAPTER", "PAGE_ROUTE_MISMATCH", "ACCOUNT_PAGE_ROUTE_MISMATCH",
    "CURRENT_OPERATOR_UNVERIFIED", "CURRENT_SHOP_ID_UNVERIFIED", "ACCOUNT_IDENTITY_UNVERIFIED",
    "ACCOUNT_LOGIN_EXPIRED", "ACCOUNT_LOGIN_STATE_UNVERIFIED", "ACCOUNT_NETWORK_ERROR",
    "ACCOUNT_NETWORK_STATE_UNVERIFIED", "NATIVE_MESSAGE_LIST_UNAVAILABLE",
    "NATIVE_MESSAGE_MODELS_UNAVAILABLE", "SELECTED_CONVERSATION_ID_AMBIGUOUS",
    "NATIVE_MESSAGE_DIRECTION_UNVERIFIED", "RENDERED_MESSAGE_MODEL_MISMATCH",
    "NATIVE_MESSAGE_ID_OR_CONTEXT_UNVERIFIED", "CURRENT_CUSTOMER_ID_AMBIGUOUS",
    "COMPOSER_UNAVAILABLE", "MANUAL_INPUT_PRESENT",
    "NATIVE_MST_READ_FAILED", "NATIVE_RENDER_PENDING", "NATIVE_TAIL_NOT_RENDERED",
    "NATIVE_FIBER_CURRENT_UNVERIFIED", "NATIVE_FIBER_CURRENT_BUDGET_EXHAUSTED", "NATIVE_FIBER_CURRENT_CHANGED",
})
BOOLEAN_FIELDS = (
    "account_identity_verified", "binding_matches", "shop_identity_present", "operator_identity_present",
    "customer_identity_present", "conversation_identity_present", "document_epoch_present",
    "at_latest", "composer_empty", "render_pending", "rendered_tail_matches_model",
)
COUNT_FIELDS = ("message_list_count", "message_count", "model_count", "rendered_message_count")


def metadata_script(shop_id, operator_id, *, platform="douyin"):
    from core.reception_dom import build_snapshot_script
    reader = build_snapshot_script(platform)
    binding = json.dumps([shop_id, operator_id], ensure_ascii=True)
    allowed = json.dumps(sorted(READER_CODES))
    return """(function(){
        'use strict';
        const r=READER, binding=BINDING, allow=new Set(ALLOWED);
        if(!r || typeof r!=='object')return {raw_kind:'unavailable'};
        const identity=r.identity||{}, b=r.baseline||{}, p=r.position_proof||{};
        const boolean=v=>typeof v==='boolean'?v:null;
        const present=v=>typeof v==='string'&&v.trim().length>0;
        const number=v=>Number.isInteger(v)&&v>=0&&v<=10000?v:null;
        const codes=[].concat(r.diagnostics||[],r.account_diagnostics||[],r.eligibility_diagnostics||[]);
        return {raw_kind:'metadata',
            account_identity_verified:r.account_identity_verified===true,
            binding_matches:identity.shop_id===binding[0]&&identity.operator_id===binding[1],
            shop_identity_present:present(identity.shop_id),operator_identity_present:present(identity.operator_id),
            customer_identity_present:present(identity.customer_id),conversation_identity_present:present(identity.conversation_id),
            document_epoch_present:present(b.document_epoch),at_latest:r.at_latest===true,
            composer_empty:r.composer_empty===true,render_pending:boolean(r.render_pending),
            rendered_tail_matches_model:boolean(p.rendered_tail_matches_model),
            message_list_count:COUNT_MESSAGE_LIST,
            message_count:Array.isArray(r.messages)?r.messages.length:null,
            model_count:number(p.model_count),rendered_message_count:number(p.rendered_message_count),
            codes:[...new Set(codes.map(c=>typeof c==='string'&&allow.has(c)?c:'OTHER_READER_GUARD'))]};
    })()""".replace("COUNT_MESSAGE_LIST", "document.querySelectorAll('.messageList').length"
                   if platform == "douyin" else "null", 1).replace("READER", reader, 1).replace("BINDING", binding, 1).replace("ALLOWED", allowed, 1)


def sanitize_sample(raw):
    raw = raw if isinstance(raw, dict) else {}
    codes = raw.get("codes") if isinstance(raw.get("codes"), list) else []
    result = {"raw_kind": "metadata" if raw.get("raw_kind") == "metadata" else "unavailable"}
    result.update({key: raw.get(key) if type(raw.get(key)) is bool else None for key in BOOLEAN_FIELDS})
    result.update({key: raw.get(key) if type(raw.get(key)) is int and 0 <= raw[key] <= 10000 else None
                   for key in COUNT_FIELDS})
    result["codes"] = sorted({code if isinstance(code, str) and code in READER_CODES
                              else "OTHER_READER_GUARD" for code in codes[:100]})
    return result


def callback_status(*, now, started, duration, requested_at, request_generation,
                    current_generation, page_ready, official_route):
    if now - started >= duration:
        return "duration_complete"
    if now - requested_at >= 5:
        return "sample_timeout"
    if request_generation != current_generation:
        return "stale_document"
    if page_ready is not True or official_route is not True:
        return "page_not_ready"
    return "current"


def completion_status(sample, complete_when):
    """Optional owned-frame stop condition; failures stop without leaking data."""
    if complete_when is None:
        return None
    try:
        return "sample_complete" if complete_when(sample) is True else None
    except Exception:
        return "completion_check_failed"


def sample_page_ready(page_state, sample_while_loading=False):
    """Metadata sampling permission only; never sets host/business readiness."""
    return page_state == "ready" or (sample_while_loading is True and page_state == "loading")


def main(argv=None, *, complete_when=None, observer_factory=None, defer_initial_load=False,
         sample_while_loading=False, normal_initial_login=False):
    if complete_when is not None and not callable(complete_when):
        raise ValueError("complete_when_must_be_callable")
    if observer_factory is not None and not callable(observer_factory):
        raise ValueError("observer_factory_must_be_callable")
    if type(defer_initial_load) is not bool or (defer_initial_load and observer_factory is None):
        raise ValueError("deferred_navigation_requires_observer")
    if type(sample_while_loading) is not bool:
        raise ValueError("sample_while_loading_must_be_bool")
    if type(normal_initial_login) is not bool:
        raise ValueError("normal_initial_login_must_be_bool")
    parser = argparse.ArgumentParser(description="平台接待限时只读运行诊断，不生成或发送回复")
    parser.add_argument("--session-id", type=_session_reference, required=True)
    parser.add_argument("--platform", choices=("douyin", "pinduoduo"), default="douyin")
    parser.add_argument("--seconds", type=int, default=90)
    parser.add_argument("--narrow-layout", action="store_true",
                        help="以 880 × 600 打开诊断页，并记录窗口实际尺寸")
    args = parser.parse_args(argv)
    window_size = (880, 600) if args.narrow_layout else (1400, 850)
    if not 10 <= args.seconds <= 300:
        parser.error("seconds must be between 10 and 300")
    os.chdir(ROOT)
    configure_environment()
    from PyQt6.QtCore import Qt, QTimer, QCoreApplication, QEvent, QUrl
    from PyQt6.QtGui import QFont
    from PyQt6.QtWidgets import QApplication, QAbstractButton, QLabel
    from scripts.reception_runtime_diagnostics import RuntimeDiagnostics
    from core.reception_routes import reception_page_kind
    from ui.native_reception import NativeReceptionUI
    from ui.platform_browser import PlatformBrowser

    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    diagnostics = RuntimeDiagnostics(RUNTIME_LOG, project_root=ROOT).install(
        qt=True, python=False, fault_path=FAULT_LOG)
    app = None

    class ReadOnlyBrowser(PlatformBrowser):
        def __init__(self, session, parent=None):
            super().__init__(session, parent)
            if not normal_initial_login:
                self._initial_url = session["entry_url"]
            self._initial_open_released = False
            diagnostics.bind_renderer(self.view)

        def open(self):
            if not defer_initial_load:
                super().open()
            elif self.view.url().isEmpty():
                self.view.load(QUrl("about:blank"))

        def release_initial_open(self):
            if defer_initial_load and not self._initial_open_released:
                self._initial_open_released = True
                self.view.load(QUrl(self._initial_url))

    ui = None
    timer = None
    observer = None
    observer_disposed = False
    finishing = False
    started = time.monotonic()
    pending = None
    sequence = 0
    document_generation = 0
    expected = None
    held_browser = held_page = None
    owned_lock = False
    result = {"schema_version": 1, "readonly": True, "values_redacted": True,
              "status": "starting", "samples": [], "host_lock_released": False,
              "auto_controller_present": False, "identity_probe_enabled": False,
              "sample_while_loading": sample_while_loading,
              "normal_initial_login": normal_initial_login,
              "initial_route_kind": "not_opened",
              "write_failed": False,
              "sample_timeouts": 0, "exit_code": None,
              "last_page_state": "not_opened", "last_route": "other",
              "cleanup_status": "pending", "cleanup_failures": []}

    def save():
        try:
            OUTPUT.parent.mkdir(parents=True, exist_ok=True)
            temporary = OUTPUT.with_suffix(".tmp")
            temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temporary, OUTPUT)
        except OSError:
            # A diagnostic write must not terminate a Qt callback. Preserve a
            # fixed flag; the next normal save/final cleanup can record it.
            result["write_failed"] = True

    def cleanup_failure(code):
        result["cleanup_status"] = "partial"
        if code not in result["cleanup_failures"]:
            result["cleanup_failures"].append(code)

    def dispose_observer_once():
        nonlocal observer_disposed
        if observer is None or observer_disposed:
            return
        # Set before calling: the observer may process Qt events while awaiting
        # its renderer cleanup callback. Reentry must never unsubscribe twice.
        observer_disposed = True
        try:
            observer.dispose()
        except Exception:
            cleanup_failure("OBSERVER_DISPOSE_FAILED")

    def finish(status):
        nonlocal pending, finishing
        if finishing:
            return
        finishing = True
        pending = None
        result["status"] = status
        if timer is not None:
            try:
                timer.stop()
            except Exception:
                cleanup_failure("TIMER_STOP_FAILED")
        # NativeReceptionUI disposes its page on QApplication.aboutToQuit.
        # Await the owned observer's bounded cleanup BEFORE emitting that signal.
        dispose_observer_once()
        save()
        try:
            app.quit()
        except Exception:
            cleanup_failure("APP_QUIT_FAILED")

    def owned():
        if ui is None or ui._disposed or ui.current_session_id != args.session_id:
            return False
        try:
            record = ui.registry.get(args.session_id)
            return (isinstance(record, dict) and record.get("identity_verified") is True
                    and (record.get("shop_id"), record.get("user_id")) == expected
                    and ui.browsers.get(args.session_id) is held_browser
                    and held_browser.view.page() is held_page)
        except (AttributeError, RuntimeError, ValueError, OSError):
            return False

    def document_changed():
        nonlocal pending, document_generation
        document_generation += 1
        pending = None

    def received(token, raw):
        nonlocal pending
        if pending is None or token != pending[0] or result["status"] != "observing":
            return
        request = pending
        pending = None
        if not owned():
            finish("owned_page_or_binding_changed")
            return
        status = callback_status(now=time.monotonic(), started=started, duration=args.seconds,
            requested_at=request[1], request_generation=request[2], current_generation=document_generation,
            page_ready=sample_page_ready(ui.page_states.get(args.session_id, ("", ""))[0], sample_while_loading),
            official_route=reception_page_kind(held_browser.session, held_browser.view.url().toString()) == "chat_url")
        if status == "duration_complete":
            finish(status)
            return
        if status == "sample_timeout":
            result["sample_timeouts"] += 1
            save()
            return
        if status != "current":
            return
        sample = sanitize_sample(raw)
        sample["elapsed_seconds"] = round(time.monotonic() - started, 2)
        if args.narrow_layout and sample["account_identity_verified"] is True and sample["binding_matches"] is True:
            sample["layout"] = {
                "window_width": ui.width(),
                "window_height": ui.height(),
                "shop_sidebar_width": ui.shops_panel.width() if ui.shops_panel.isVisible() else 0,
                "page_width": held_browser.view.width(),
                "zoom_factor": held_browser.page_zoom_factor(),
            }
        result["samples"].append(sample)
        save()
        if sample["account_identity_verified"] is True and sample["binding_matches"] is not True:
            finish("verified_account_binding_mismatch")
            return
        if sample["account_identity_verified"] is True and sample["binding_matches"] is True:
            completed = completion_status(sample, complete_when)
            if completed is not None:
                finish(completed)

    def poll():
        nonlocal pending, sequence
        if finishing or result["status"] != "observing":
            return
        if time.monotonic() - started >= args.seconds:
            finish("duration_complete")
            return
        if not owned():
            finish("owned_page_or_binding_changed")
            return
        previous_readiness = (result.get("last_page_state"), result.get("last_route"))
        try:
            page_state = ui.page_states.get(args.session_id, ("not_opened", ""))[0]
            result["last_page_state"] = (page_state if type(page_state) is str and page_state in
                {"not_opened", "loading", "ready", "error"} else "unknown")
            route = reception_page_kind(held_browser.session, held_browser.view.url().toString())
            result["last_route"] = "login_url" if route == "login" else "chat_url" if route == "chat_url" else "other"
        except Exception:
            result["last_page_state"], result["last_route"] = "unknown", "other"
        readiness_changed = previous_readiness != (result["last_page_state"], result["last_route"])
        if pending is not None:
            if time.monotonic() - pending[1] >= 5:
                pending = None
                result["sample_timeouts"] += 1
                save()
            elif readiness_changed:
                save()
            return
        if not sample_page_ready(result["last_page_state"], sample_while_loading) or result["last_route"] != "chat_url":
            if readiness_changed:
                save()
            return
        sequence += 1
        token = sequence
        pending = (token, time.monotonic(), document_generation)
        held_page.runJavaScript(script, lambda raw: received(token, raw))

    try:
        app = QApplication([str(Path(__file__).resolve())])
        app.setFont(QFont("Microsoft YaHei", 9))
        diagnostics.bind_application(app)
        diagnostics.lifecycle("startup")
        timer = QTimer(app)
        ui = NativeReceptionUI(import_legacy=False, enable_auto_reply=False,
            enable_identity_probe=False, browser_factory=ReadOnlyBrowser)
        owned_lock = ui._host_lock is not None and not ui._host_lock_failed
        if ui._host_lock_failed:
            result["status"] = "host_already_running"
            return 3
        if ui._registry_error or ui._catalog_error:
            result["status"] = "registry_unavailable"
            return 2
        session = choose_session(ui.registry, args.platform, session_id=args.session_id, create_if_missing=False)
        expected = (session.get("shop_id"), session.get("user_id"))
        if session.get("identity_verified") is not True or any(not isinstance(v, str) or not v.strip() for v in expected):
            result["status"] = "verified_binding_required"
            return 2
        script = metadata_script(*expected, platform=args.platform)
        ui._restored = True
        ui.setWindowTitle("多多智能客服 · 只读运行诊断 · 不发送")
        ui.resize(*window_size)
        ui.open_session(args.session_id)
        held_browser = ui.browsers.get(args.session_id)
        if held_browser is None:
            result["status"] = "owned_page_unavailable"
            return 2
        held_page = held_browser.view.page()
        initial_kind = reception_page_kind(held_browser.session, held_browser._initial_url)
        result["initial_route_kind"] = ("login_url" if initial_kind == "login" else
                                        "chat_url" if initial_kind == "chat_url" else "other")
        held_browser.view.loadStarted.connect(document_changed)
        if observer_factory is not None:
            observer = observer_factory(ui, args.session_id, held_browser, held_page, expected)
            if not callable(getattr(observer, "dispose", None)):
                raise ValueError("owned_observer_dispose_required")
        for button in ui.findChildren(QAbstractButton):
            button.setEnabled(False)
        for control in (ui.shop_list, ui.platform_filter, ui.search, ui.source_text):
            control.setEnabled(False)
        label = QLabel(f"限时只读运行诊断（{args.seconds}秒）：记录页面结构状态和运行故障，无需发消息；到时自动关闭。", ui)
        label.setWordWrap(True)
        ui.layout().insertWidget(0, label)
        result["auto_controller_present"] = ui.auto_controller is not None
        result["identity_probe_enabled"] = ui._identity_probe_enabled is True
        result["status"] = "observing"
        save()
        timer.setInterval(1000)
        timer.timeout.connect(poll)
        timer.start()
        ui.show()
        result["window_size"] = {"requested": list(window_size), "actual": [ui.width(), ui.height()]}
        diagnostics.lifecycle("event_loop_start")
        exit_code = app.exec()
        result["exit_code"] = exit_code
        diagnostics.lifecycle("event_loop_exit", exit_code=exit_code)
        if result["status"] == "observing":
            result["status"] = "window_closed_before_duration"
        return exit_code
    finally:
        pending = None
        finishing = True
        # Preserve failures already recorded before quit (including a failed
        # observer awaiter); finally is a fallback, never a retry of that call.
        result["cleanup_status"] = "partial" if result["cleanup_failures"] else "complete"

        def cleanup_step(code, action):
            try:
                action()
            except Exception:
                cleanup_failure(code)

        def dispose_ui():
            result["host_lock_released"] = bool(ui.dispose()) and owned_lock and ui._host_lock is None

        if timer is not None:
            cleanup_step("TIMER_STOP_FAILED", lambda: timer.stop())
        dispose_observer_once()
        if ui is not None:
            cleanup_step("UI_DISPOSE_FAILED", dispose_ui)
        if app is not None:
            cleanup_step("POSTED_EVENTS_FAILED", lambda: QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete))
            cleanup_step("PROCESS_EVENTS_FAILED", lambda: app.processEvents())
        # Close hooks before the last write so a close failure can itself be
        # recorded. A failed final write is retained in memory, never retried.
        cleanup_step("DIAGNOSTICS_CLOSE_FAILED", lambda: diagnostics.close())
        cleanup_step("FINAL_SAVE_FAILED", save)


if __name__ == "__main__":
    raise SystemExit(main())
