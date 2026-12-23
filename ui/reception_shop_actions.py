"""Bind the single-shop deletion lifecycle to the actual native host."""
import logging
from pathlib import Path
import time

from PyQt6.QtCore import QTimer

from core.reception_shop_lifecycle import ReceptionShopLifecycle

_LOG = logging.getLogger(__name__)


class NativeShopActions:
    def __init__(self, host, *, workspace_root=None, forget_login=None, clock=time.monotonic):
        self.host, self.clock = host, clock
        self._held, self._ready, self._deadlines = {}, {}, {}
        self._delete_tokens = {}
        # Record confirmed cleanup or intentional shared-account retention;
        # an unknown commit must not be repeated while later cleanup is pending.
        self._forget_states = {}
        if forget_login is None:
            from core.reception_shop_accounts import forget_pdd_login
            forget_login = forget_pdd_login
        self._forget_login = forget_login
        root = Path(workspace_root or Path(__file__).resolve().parents[1]).resolve()
        self.lifecycle = ReceptionShopLifecycle(host.registry, pause_shop=self._pause,
            shutdown_state=self._shutdown, close_browser=self._close_browser,
            clear_local_state=self._clear, workspace_root=root,
            archive_root=root / "runtime" / "shop_archive")

    def _pause(self, sid):
        host = self.host
        record = host.registry.get(sid)
        recheck_only = sid in self._held
        if sid not in self._held:
            self._held[sid] = record
            host._deleting_sessions.add(sid)
            if host.fleet is not None:
                host.fleet.pause([sid])
            if host.store_runtime is not None or host.auto_controller is not None:
                host._set_auto_enabled(sid, False)
            host.registry.set_reply_policy(sid, auto_reply_enabled=False)
            host._identity_epochs[sid] = host._identity_epochs.get(sid, 0) + 1
            # Diagnosis trace (failure-silent by design): landing here proves
            # the epoch bump came from the shop pause/delete path, not the page
            # state path.
            try:
                from pathlib import Path
                import time as _time
                path = Path(__file__).resolve().parents[1] / "temp" / "_pause_trace.log"
                with path.open("a", encoding="utf-8", errors="replace") as fh:
                    fh.write("%s sid=%s epoch=%s\n" % (_time.strftime("%H:%M:%S"), sid,
                                                       host._identity_epochs.get(sid)))
            except Exception:
                pass
            host._identity_pending.pop(sid, None)
            if getattr(host, "shop_labels", None) is not None:
                host.shop_labels.cancel(sid)
            getattr(host, "_label_authorizations", {}).pop(sid, None)
            if host.cache_observer is not None:
                host.cache_observer.invalidate(sid)
        ready = {"login": host.shop_login is None or host.shop_login.cancel(sid) is True,
                 "controller": True, "source": True, "backend": True}
        if host.auto_controller is not None:
            ready["controller"] = host.auto_controller.release_session(sid) is True
        for worker in tuple(host.workers):
            if getattr(worker, "session", {}).get("session_id") == sid:
                worker.request_stop()
                if worker.isRunning():
                    ready["controller"] = False
        if host.store_source is not None:
            release = getattr(host.store_source, "release_session", None)
            ready["source"] = callable(release) and release(sid) is True
        if recheck_only and ready.get("source") is True and host.store_source is not None:
            # A re-check after the page acknowledged the stop re-proves the
            # session identity (no new epoch bump happened): lift the
            # receive-ambiguity mark the deliberate pause bumped earlier.
            lift = getattr(host.store_source, "lift_receive_unverified", None)
            if callable(lift):
                try:
                    lift(sid, "REPAUSE_AFTER_STOP_ACK")
                except Exception:
                    pass
        if record and record.get("platform") == "pinduoduo" and host.fleet is not None:
            ready["backend"] = host.fleet.pdd.release_session(sid) is True
        self._ready[sid] = ready

    def _shutdown(self, sid):
        host = self.host
        state = (host.auto_controller.shutdown_state(sid) if host.auto_controller is not None
                 else {"enabled": False, "pending": False, "in_flight": False, "unverified_dispatch": False})
        result = dict(state)
        ready = self._ready.get(sid, {})
        result["pending"] = state.get("pending") is not False or ready.get("login") is not True
        result["in_flight"] = state.get("in_flight") is not False or ready.get("controller") is not True
        result["source_stopped"] = ready.get("source") is True and ready.get("backend") is True
        result["stop_unverified"] = False
        if host.store_runtime is not None:
            runtime = host.store_runtime.metadata(sid)
            result["enabled"] = result.get("enabled") is not False or runtime.get("enabled") is not False
            result["in_flight"] = result["in_flight"] or bool(runtime.get("in_flight") or runtime.get("focus_pending"))
        if host.fleet is not None:
            fleet = host.fleet.store_metadata(sid)
            result["enabled"] = (result.get("enabled") is not False
                or fleet.get("enabled") is True or fleet.get("requested") is True)
            result["stop_unverified"] = (fleet.get("stop_unverified") is True
                or fleet.get("phase") == "STOP_UNVERIFIED")
            result["unverified_dispatch"] = result.get("unverified_dispatch") is not False or fleet.get("unverified_dispatch") is True
            if (self._held.get(sid) or {}).get("platform") == "pinduoduo":
                pdd = host.fleet.pdd.metadata(sid)
                result["unverified_dispatch"] |= pdd.get("unverified_dispatch") is True
                result["stop_unverified"] |= pdd.get("stop_unverified") is True
        return result
    def _close_browser(self, sid):
        host = self.host
        browser = host.browsers.get(sid)
        if browser is None:
            return True
        profile = getattr(browser, "profile", None)
        browser.dispose()
        if not (getattr(browser, "_disposed", False) is True or getattr(browser, "disposed", False) is True):
            return False
        if profile is not None:
            from PyQt6 import sip
            if not sip.isdeleted(profile):
                return False
        if host.current_session_id == sid:
            host.current_session_id = ""
            host.pages.setCurrentWidget(host.empty)
            host.source_text.clear()
            host.draft_text.clear()
            host.refresh_button.setEnabled(False)
            host.login_button.setEnabled(False)
            host.workbench_button.setEnabled(False)
            host.delete_shop_button.setEnabled(False)
            host._restore_auto_controls()
            host._restore_page_zoom()
        host.pages.removeWidget(browser)
        host.browsers.pop(sid, None)
        browser.deleteLater()
        return True

    def _clear(self, sid):
        host = self.host
        if self._forget_states.get(sid) == "UNKNOWN":
            return False
        record = self._held.get(sid) or {}
        ref = record.get("legacy_account")
        if not isinstance(ref, dict) and host.shop_login is not None:
            synced_reference = getattr(host.shop_login, "synced_reference", None)
            if callable(synced_reference):
                ref = synced_reference(sid)
        if record.get("platform") == "pinduoduo" and isinstance(ref, dict):
            # Another profile may still use the same official account. Its
            # credential is not owned exclusively by the deleted profile.
            keys = ("channel_name", "shop_id", "user_id")
            shared = any(
                (isinstance(row.get("legacy_account"), dict)
                 and all(row["legacy_account"].get(key) == ref.get(key) for key in keys))
                or (ref.get("channel_name") == "pinduoduo" and row.get("platform") == "pinduoduo"
                    and type(ref.get("shop_id")) is str and type(ref.get("user_id")) is str
                    and row.get("identity_verified") is True and row.get("shop_id") == ref.get("shop_id")
                    and row.get("user_id") == ref.get("user_id"))
                for row in host.registry.list_sessions())
            state = self._forget_states.get(sid)
            if state not in {"FORGOTTEN", "RETAINED"}:
                # A different login may already have committed the same
                # original-DB account before its registry binding is visible.
                # Missing controller or an uncertain check must retain it.
                check = getattr(host.shop_login, "account_cleanup_must_retain", None)
                try:
                    local_safe = callable(check) and check(sid, ref) is False
                except Exception:
                    local_safe = False
                shared = shared or not local_safe
                if shared:
                    self._forget_states[sid] = "RETAINED"
                else:
                    # Set this before invoking the callback: an exception or
                    # reentrant cleanup cannot be interpreted as no commit.
                    self._forget_states[sid] = "UNKNOWN"
                    try:
                        if self._forget_login(ref) is not True:
                            return False
                    except Exception:
                        return False
                    self._forget_states[sid] = "FORGOTTEN"
        if host.fleet is not None and host.fleet.forget_session(sid) is not True:
            return False
        for mapping in (host.page_states, host.draft_states, host.auto_states, host.auto_outcomes,
                        host.auto_candidates, getattr(host, "_auto_candidate_bindings", {}),
                        host.account_states, host._identity_pending):
            mapping.pop(sid, None)
        host._deleting_sessions.discard(sid)
        self._held.pop(sid, None)
        self._ready.pop(sid, None)
        self._forget_states.pop(sid, None)
        host.refresh_sessions()
        return True

    def deletion_in_progress(self, sid):
        return sid in self._delete_tokens

    def _release_in_progress(self, sid):
        """Drop stale UI-only deletion markers after a terminal failed attempt.

        ``_capture_delete_scope`` refuses any shop in ``host._deleting_sessions``.
        On a failed delete the old code only dropped the retry token, leaving
        that marker (and ``_held``) set forever, so the shop could never be
        deleted again in the same session. The lifecycle owns its own cleanup
        ledger; these are only click guards and must be released on failure.
        """
        host = self.host
        self._delete_tokens.pop(sid, None)
        self._deadlines.pop(sid, None)
        deleting = getattr(host, "_deleting_sessions", None)
        if isinstance(deleting, set):
            deleting.discard(sid)
        getattr(self, "_held", {}).pop(sid, None)
        getattr(self, "_ready", {}).pop(sid, None)
        # Keep _forget_states: UNKNOWN means a cleanup result is still pending
        # and must never be repeated implicitly.
        refresh = getattr(host, "refresh_sessions", None)
        if callable(refresh):
            try:
                refresh()
            except Exception:
                pass

    def _log_delete_failure(self, sid, result, error=None):
        try:
            state = (self._shutdown(sid) if not getattr(self.host, "_disposed", False)
                     else None)
        except Exception as exc:
            state = {"_error": type(exc).__name__}
        _LOG.warning(
            "shop_delete_failed sid=%s status=%s reason=%s ready=%s shutdown=%s error=%s",
            sid, (result or {}).get("status"), (result or {}).get("reason"),
            getattr(self, "_ready", {}).get(sid), state, repr(error) if error else "",
        )

    def delete(self, sid):
        if self.host._disposed:
            return None
        # Repeated clicks must not create competing timers or extend the deadline.
        if sid in self._delete_tokens:
            self.host.status.setText("正在停止该店接待并释放登录页面…")
            return ReceptionShopLifecycle._result("BLOCKED", "DELETE_IN_PROGRESS", retryable=True)
        token = object()
        self._delete_tokens[sid] = token
        self._deadlines[sid] = self.clock() + 10.0
        return self._delete_attempt(sid, token)

    def _delete_attempt(self, sid, token, *, from_timer=False):
        if self._delete_tokens.get(sid) is not token:
            return None
        if self.host._disposed:
            self._delete_tokens.pop(sid, None)
            self._deadlines.pop(sid, None)
            return None
        try:
            result = self.lifecycle.delete(sid)
        except Exception as error:
            if self._delete_tokens.get(sid) is token:
                self._log_delete_failure(sid, None, error)
                self._release_in_progress(sid)
                if from_timer and not self.host._disposed and sid not in self._delete_tokens:
                    self.host.status.setText("删除结果待核验；请先检查店铺列表和接待状态")
            if from_timer:
                return None
            raise
        if self._delete_tokens.get(sid) is not token:
            return result
        if self.host._disposed:
            self._delete_tokens.pop(sid, None)
            self._deadlines.pop(sid, None)
            return result
        if (type(result) is not dict or type(result.get('status')) is not str
                or result['status'] not in {'BLOCKED', 'DELETED', 'DELETED_LOCAL_CLEANUP_PENDING',
                                            'NOT_FOUND', 'RECOVERY_REQUIRED'}
                or type(result.get('deleted')) is not bool or type(result.get('retryable')) is not bool):
            self._log_delete_failure(sid, None)
            self._release_in_progress(sid)
            if not self.host._disposed and sid not in self._delete_tokens:
                self.host.status.setText("删除结果待核验；请先检查店铺列表和接待状态")
            return None
        if result["deleted"] and result["status"] == "DELETED":
            self._delete_tokens.pop(sid, None)
            self._deadlines.pop(sid, None)
            for name in ("auto_states", "auto_outcomes"):
                cache = getattr(self.host, name, None)
                if isinstance(cache, dict):
                    cache.pop(sid, None)
            self.host.status.setText("店铺已删除，可点击 + 重新添加")
        elif getattr(self, "_forget_states", {}).get(sid) == "UNKNOWN":
            self._log_delete_failure(sid, result)
            self._release_in_progress(sid)
            self.host.status.setText("账号清理结果待核验；已停止自动清理，请检查后再操作")
        elif result["retryable"] and self.clock() < self._deadlines[sid]:
            self.host.status.setText("正在停止该店接待并释放登录页面…")
            try:
                QTimer.singleShot(150, lambda: self._delete_attempt(sid, token, from_timer=True))
            except Exception as error:
                if self._delete_tokens.get(sid) is token:
                    self._log_delete_failure(sid, result, error)
                    self._release_in_progress(sid)
                self.host.status.setText("店铺尚未完成删除：无法安排重试，请稍候再试")
        else:
            self._log_delete_failure(sid, result)
            self._release_in_progress(sid)
            self.host.status.setText("店铺尚未完成删除：接待、登录核验或发送结果仍待确认；请先核对平台状态后再操作")
        return result
