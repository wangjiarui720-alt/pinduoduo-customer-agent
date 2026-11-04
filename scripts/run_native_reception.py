"""Open the production native reception window for the operator's QR login.

Run with the project's Python environment. The platform webpage owns login and
reception. No legacy monitor or automatic reply service is started. Diagnostics
contain route classifications only; a chat URL is never authentication proof.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _session_reference(value):
    try:
        return uuid.UUID(value).hex
    except (ValueError, AttributeError, TypeError) as exc:
        raise argparse.ArgumentTypeError("会话标识必须是有效 UUID") from exc


def build_parser():
    parser = argparse.ArgumentParser(description="打开平台真实客户接待页，供人工扫码登录")
    parser.add_argument("--platform", choices=("pinduoduo", "douyin"),
                        help="打开该平台最近使用的店铺；没有店铺时创建独立登录目录")
    parser.add_argument("--diagnostics", action="store_true", help="保存无客户内容、无完整网址的接待状态 JSON")
    parser.add_argument("--session-id", type=_session_reference, help="精确打开已有会话；不存在或与指定平台不匹配时拒绝启动")
    parser.add_argument("--verify-session-reuse", action="store_true", help="开发验收：就绪后切换到已有同平台店铺再返回，不操作平台网页")
    parser.add_argument("--verify-secondary-platform", choices=("pinduoduo", "douyin"),
                        help="开发验收时改用该平台的已有店铺作为 B；须配合 --verify-session-reuse")
    return parser


def verification_result_path(primary_platform=None, secondary_platform=None):
    cross_platform = secondary_platform is not None and secondary_platform != primary_platform
    filename = "live-cross-platform-reuse.json" if cross_platform else "live-session-reuse.json"
    return PROJECT_ROOT / "temp" / "onedesk-rea" / filename


def configure_environment(environ=None, *, windows=None):
    environ = os.environ if environ is None else environ
    windows = os.name == "nt" if windows is None else windows
    flags = environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
    additions = ["--disable-logging", "--log-level=3"]
    if windows:
        additions.insert(0, "--disable-gpu")
    for flag in additions:
        if flag not in flags.split():
            flags = (flags + " " + flag).strip()
    environ["QTWEBENGINE_CHROMIUM_FLAGS"] = flags
    # Browser console messages can include customer data or login URLs.
    rules = environ.get("QT_LOGGING_RULES", "")
    environ["QT_LOGGING_RULES"] = (rules + "\njs=false").strip()


def choose_session(registry, platform=None, *, session_id=None, create_if_missing=True):
    """Reuse a production session; no saved identity is treated as live login."""
    if session_id is not None:
        session = registry.get(session_id)
        if session is None:
            raise ValueError("requested_session_not_found")
        if platform is not None and session["platform"] != platform:
            raise ValueError("requested_session_platform_mismatch")
        return session
    sessions = registry.list_sessions(platform=platform)
    return sessions[0] if sessions else registry.create(platform or "pinduoduo") if create_if_missing else None


def safe_snapshot(ui):
    """Read only route/load metadata, excluding DOM, title, URL and identities."""
    from core.reception_routes import reception_page_kind

    session_id = ui.current_session_id
    browser = ui.browsers.get(session_id)
    session = getattr(browser, "session", {}) if browser is not None else {}
    route = "other"
    if browser is not None:
        try:
            route = reception_page_kind(session, browser.view.url().toString())
        except (AttributeError, RuntimeError, TypeError, ValueError):
            pass
    load_state = ui.page_states.get(session_id, ("not_opened", ""))[0]
    if load_state not in {"not_opened", "loading", "ready", "error"}:
        load_state = "unknown"
    platform = session.get("platform", "")
    # Custom platform keys are opaque local IDs, never customer identities.
    if not isinstance(platform, str) or not (platform in {"pinduoduo", "douyin"} or re.fullmatch(r"web_[0-9a-f]{32}", platform)):
        platform = "other"
    return {"platform": platform, "page_state": load_state, "route": route,
            "authentication": "unverified", "chat_ready": "unverified", "open_pages": len(ui.browsers)}


class StatusReporter:
    def __init__(self, ui, path=None, output=None):
        self.ui, self.path = ui, Path(path) if path is not None else None
        self.output = output if output is not None else sys.stdout
        self.last = None

    def poll(self, host_state="running"):
        snapshot = {"host_state": host_state, **safe_snapshot(self.ui)}
        if snapshot == self.last:
            return
        self.last = snapshot
        print(json.dumps({"event": "reception_status", **snapshot}, ensure_ascii=False), file=self.output, flush=True)
        if self.path is not None:
            temporary = self.path.with_name(f"{self.path.name}.{uuid.uuid4().hex}.tmp")
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                payload = {"schema_version": 1, "updated_at": datetime.now(timezone.utc).isoformat(), **snapshot}
                temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(temporary, self.path)
            except OSError:
                print('{"event":"diagnostics_unavailable","state":"error"}', file=self.output, flush=True)
            finally:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass


class SessionReuseVerifier:
    """Bounded host-stack switching only; never inspect DOM or authenticate."""

    def __init__(self, ui, primary_id, path, *, secondary_platform=None, clock=time.monotonic, output=None):
        if secondary_platform not in {None, "pinduoduo", "douyin"}:
            raise ValueError("secondary_platform_not_supported")
        self.ui, self.primary_id, self.path = ui, primary_id, Path(path)
        self.primary_platform = None
        self.secondary_platform = secondary_platform
        self.observed_secondary_platform = None
        self.clock, self.output = clock, output if output is not None else sys.stdout
        self.started = clock()
        self.phase = "waiting_primary"
        self.done = False
        self.stable_since = None
        self.stable_url = None
        self.primary_browser = self.primary_page = self.primary_profile = None
        self.primary_url = ""
        self.load_starts = self.baseline_load_starts = 0
        self.secondary_id = ""
        self.secondary_started = None
        self.result = None
        self._internal_selection = False
        self._operator_selection_changed = False
        pages = getattr(ui, "pages", None)
        if pages is not None:
            pages.currentChanged.connect(self._selection_changed)
        self._save({"status": "waiting", "reason": "waiting_primary_chat_route", "authentication": "unverified"})

    def _save(self, result):
        def classify(platform):
            return platform if platform in {"pinduoduo", "douyin"} else "other" if platform else "unknown"

        result = {"primary_platform": classify(self.primary_platform),
                  "secondary_platform": classify(self.observed_secondary_platform or self.secondary_platform or self.primary_platform),
                  "cross_platform": self.secondary_platform is not None and self.primary_platform is not None and self.secondary_platform != self.primary_platform,
                  **result}
        self.result = result
        temporary = self.path.with_name(f"{self.path.name}.{uuid.uuid4().hex}.tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temporary, self.path)
        except OSError:
            print('{"event":"reuse_verification_output_unavailable","state":"error"}', file=self.output, flush=True)
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
        print(json.dumps({"event": "session_reuse_verification", **result}, ensure_ascii=False), file=self.output, flush=True)

    def _route(self, browser):
        from core.reception_routes import reception_page_kind
        return reception_page_kind(browser.session, browser.view.url().toString()) if browser is not None else "other"

    def _load_started(self):
        self.load_starts += 1
        if self.phase == "waiting_primary":
            self.stable_since = None

    def _selection_changed(self, *_):
        if self.done or self._internal_selection:
            return
        # The queued initial opening of A is expected. Any subsequent external
        # stack change invalidates the automated check, even if the user returns
        # to B before the next polling tick.
        if self.phase != "waiting_primary" or self.ui.current_session_id != self.primary_id:
            self._operator_selection_changed = True

    def _select(self, session_id):
        self._internal_selection = True
        try:
            self.ui.open_session(session_id)
        finally:
            self._internal_selection = False

    def _end(self, status, reason, **evidence):
        self.done = True
        self.phase = "finished"
        self._save({"status": status, "reason": reason, "authentication": "unverified", **evidence})

    def _restore_primary(self):
        if self.ui.current_session_id != self.primary_id:
            self._select(self.primary_id)

    def _complete_switch(self, secondary_load):
        secondary = self.ui.browsers.get(self.secondary_id)
        self.observed_secondary_platform = secondary.session.get("platform") if secondary is not None else None
        secondary_selected = self.ui.current_session_id == self.secondary_id
        secondary_route = self._route(secondary)
        different_paths = False
        if secondary is not None:
            different_paths = Path(self.primary_profile.persistentStoragePath()).resolve() != Path(secondary.profile.persistentStoragePath()).resolve()
        self._restore_primary()
        current = self.ui.browsers.get(self.primary_id)
        checks = {
            "same_browser": current is self.primary_browser,
            "same_page": current is not None and current.view.page() is self.primary_page,
            "same_profile": current is not None and current.profile is self.primary_profile,
            "primary_no_reload": self.load_starts == self.baseline_load_starts,
            "primary_url_unchanged": current is not None and current.view.url().toString() == self.primary_url,
            "distinct_profile_dirs": different_paths,
            "secondary_selected": secondary_selected,
            "secondary_platform_matches": secondary is not None and secondary.session.get("platform") == (self.secondary_platform or self.primary_platform),
            "returned_to_primary": self.ui.current_session_id == self.primary_id,
        }
        passed = all(checks.values()) and secondary_load == "ready"
        self._end("passed" if passed else "failed", "reuse_checks_passed" if passed else "reuse_checks_failed",
                  checks=checks, primary_route=self._route(current), secondary_route=secondary_route, secondary_load=secondary_load)

    def poll(self):
        if self.done:
            return
        try:
            now = self.clock()
            if self._operator_selection_changed:
                self._restore_primary()
                self._end("skipped", "operator_selection_changed", returned_to_primary=self.ui.current_session_id == self.primary_id)
                return
            if self.phase == "waiting_primary":
                if not self.primary_id:
                    self._end("skipped", "no_existing_primary_session")
                    return
                browser = self.ui.browsers.get(self.primary_id)
                if browser is not None:
                    self.primary_platform = browser.session.get("platform")
                if browser is not None and self.primary_browser is not browser:
                    self.primary_browser = browser
                    self.stable_since = None
                    browser.view.loadStarted.connect(self._load_started)
                state = self.ui.page_states.get(self.primary_id, ("not_opened", ""))[0]
                if now - self.started >= 90:
                    self._end("skipped", "primary_chat_route_not_ready_within_limit")
                    return
                if browser is None or self.ui.current_session_id != self.primary_id or state != "ready" or self._route(browser) != "chat_url":
                    self.stable_since = None
                    return
                url = browser.view.url().toString()
                if self.stable_since is None or self.stable_url != url:
                    self.stable_since, self.stable_url = now, url
                    return
                if now - self.stable_since < 2:
                    return
                target_platform = self.secondary_platform or browser.session["platform"]
                others = [s for s in self.ui.registry.list_sessions(platform=target_platform)
                          if s["session_id"] != self.primary_id]
                if not others:
                    reason = "no_existing_same_platform_secondary_session" if target_platform == browser.session["platform"] else "no_existing_requested_platform_secondary_session"
                    self._end("skipped", reason)
                    return
                self.primary_browser = browser
                self.primary_page, self.primary_profile = browser.view.page(), browser.profile
                self.primary_url = url
                self.baseline_load_starts = self.load_starts
                self.secondary_id = others[0]["session_id"]
                self.secondary_started, self.phase = now, "waiting_secondary"
                self._select(self.secondary_id)
            elif self.phase == "waiting_secondary":
                state = self.ui.page_states.get(self.secondary_id, ("not_opened", ""))[0]
                if now - self.secondary_started >= 10:
                    self._complete_switch("timeout")
                elif self.ui.current_session_id != self.secondary_id or self.secondary_id not in self.ui.browsers:
                    self._complete_switch("not_opened")
                elif state in {"ready", "error"}:
                    self._complete_switch(state)
        except Exception:
            try:
                if self.phase == "waiting_secondary":
                    self._restore_primary()
            except Exception:
                pass
            self._end("failed", "host_switch_check_unavailable", returned_to_primary=self.ui.current_session_id == self.primary_id)

    def cancel(self):
        if self.done:
            return
        try:
            if self.phase == "waiting_secondary":
                self._restore_primary()
        except Exception:
            pass
        self._end("skipped", "verification_interrupted", returned_to_primary=self.ui.current_session_id == self.primary_id)


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.verify_secondary_platform and not args.verify_session_reuse:
        parser.error("--verify-secondary-platform 须配合 --verify-session-reuse")
    configure_environment()
    # Import Qt only after setting Chromium's environment, then establish the
    # shared context before any WebEngine object is constructed.
    from PyQt6.QtCore import Qt, QTimer, QCoreApplication, QEvent, qInstallMessageHandler
    from PyQt6.QtGui import QFont
    from PyQt6.QtWidgets import QApplication

    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    qInstallMessageHandler(lambda *_: None)  # Never echo unsanitized platform/Qt console messages.
    app = QApplication([str(Path(__file__).resolve())])
    app.setApplicationName("多多智能客服 · 平台接待")
    app.setFont(QFont("Microsoft YaHei" if os.name == "nt" else "sans-serif", 9))
    ui = None
    reporter = None
    timer = None
    verifier = None
    verification_timer = None
    try:
        from core.embedded_sessions import DEFAULT_PATH
        from ui.native_reception import NativeReceptionUI

        # Default construction owns the shared production-profile QLockFile and
        # loads the production PlatformCatalog/EmbeddedSessionRegistry together.
        ui = NativeReceptionUI(import_legacy=False)
        if ui._host_lock_failed:
            print('{"event":"host_already_running","state":"blocked"}', flush=True)
            return 3
        if ui._registry_error or ui._catalog_error:
            print('{"event":"production_registry_unavailable","state":"error"}', flush=True)
            return 2
        try:
            session = choose_session(ui.registry, args.platform, session_id=args.session_id,
                                     create_if_missing=not args.verify_session_reuse)
        except ValueError:
            print('{"event":"requested_session_unavailable","state":"error"}', flush=True)
            return 2
        # Select the requested platform explicitly instead of showEvent's MRU.
        ui._restored = True
        ui.setWindowTitle("多多智能客服 · 平台真实接待")
        available = app.primaryScreen().availableGeometry()
        ui.resize(min(1500, max(600, available.width() - 40)),
                  min(900, max(400, available.height() - 60)))
        ui.show()
        if session is not None:
            QTimer.singleShot(0, lambda: ui.open_session(session["session_id"]))
        if args.verify_session_reuse:
            verifier = SessionReuseVerifier(ui, session["session_id"] if session else "",
                verification_result_path(session["platform"] if session else None, args.verify_secondary_platform),
                secondary_platform=args.verify_secondary_platform)
            verification_timer = QTimer(app)
            verification_timer.setInterval(250)
            verification_timer.timeout.connect(verifier.poll)
            verification_timer.start()
        reporter = StatusReporter(ui, DEFAULT_PATH.parent / "native_reception_status.json" if args.diagnostics else None)
        timer = QTimer(app)
        timer.setInterval(1000)
        timer.timeout.connect(reporter.poll)
        timer.start()
        reporter.poll()
        return app.exec()
    except Exception:
        # Exceptions can contain redirect URLs, tokens or platform DOM text.
        print('{"event":"reception_startup_failed","state":"error"}', flush=True)
        return 2
    finally:
        if verification_timer is not None:
            verification_timer.stop()
        if verifier is not None:
            verifier.cancel()
        if timer is not None:
            timer.stop()
        if reporter is not None:
            reporter.poll("stopped")
        if ui is not None:
            ui.dispose()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()


if __name__ == "__main__":
    raise SystemExit(main())
