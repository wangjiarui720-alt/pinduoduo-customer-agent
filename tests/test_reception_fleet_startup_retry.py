"""Unacknowledged cache race only; fake owned page/core, no sockets or sends."""
import copy
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock

from tests.test_reception_fleet_reconnect import Harness
from tests import test_reception_store_dual_source as dual


def cache_blocked(**changes):
    return dict(status="BLOCKED", account_verified=True, document_matches=True,
        source_verified=False, active=False, loaded_id_exclusion_verified=False,
        loaded_id_count=0, event=None, diagnostics=["CDP_JOIN_CACHE_NOT_READY"], **changes)


class StartupCacheSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dual.StoreDualSourceTests.setUpClass()

    def fixture(self):
        fixture = dual.StoreDualSourceTests("test_default_off_and_shared_capability_do_not_arm_or_start_a_decoder")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        f = fixture.f
        f.ready()
        self.assertTrue(f.source.start(f.sid, f.token))
        return f

    def test_exact_start_cache_refusal_has_current_run_proof_but_no_baseline_or_delivery(self):
        f = self.fixture()
        before = f.source.metadata(f.sid)["startup_retry"]
        self.assertFalse(before["cache_rejected_before_baseline"])
        f.respond("start", **cache_blocked())
        blocked = f.source.metadata(f.sid)["startup_retry"]
        self.assertEqual(blocked["run_key"], before["run_key"])
        self.assertEqual(blocked["generation"], before["generation"])
        self.assertTrue(blocked["cache_rejected_before_baseline"])
        self.assertEqual(f.baselines + f.events, [])
        self.assertEqual(f.decoder.all_work, [])
        # Reentrant runtime shutdown is the same cleanup, not a fresh cause.
        f.source.stop(f.sid, f.token)
        f.respond("stop")
        f.source.tick()
        f.respond("preflight")
        self.assertTrue(f.source.metadata(f.sid)["startup_retry"]["cache_rejected_before_baseline"])
        self.assertEqual(f.source.metadata(f.sid)["reason"], "PREFLIGHT_READY")

    def test_wrong_or_ambiguous_start_result_never_grants_retry(self):
        cases = [dict(status="ERROR"), dict(account_verified=False), dict(document_matches=False),
            dict(document_epoch="999"), dict(active=True), dict(loaded_id_exclusion_verified=True),
            dict(loaded_id_count=1), dict(event={}), dict(diagnostics=[]),
            dict(diagnostics=["CDP_JOIN_SCOPE_CHANGED"]),
            dict(diagnostics=["CDP_JOIN_CACHE_NOT_READY", "CDP_JOIN_SCOPE_CHANGED"]),
            dict(schema_version=2), dict(action="preflight")]
        for changed in cases:
            with self.subTest(changed=changed):
                f = self.fixture()
                value = cache_blocked()
                value.update(changed)
                call = next(c for c in reversed(f.page.calls) if c[0] == "start")
                raw = f.raw(call)
                raw.update(value)
                call[2](raw)
                self.assertFalse(f.source.metadata(f.sid)["startup_retry"]["cache_rejected_before_baseline"])
                self.assertEqual(f.baselines + f.events, [])

    def test_queued_work_acknowledgement_changed_scope_or_deadline_never_grants_retry(self):
        for condition in ("queue", "pending", "joined", "acknowledged", "cut", "identity", "deadline"):
            with self.subTest(condition=condition):
                f = self.fixture()
                ctx = f.source._contexts[f.sid]
                pending = None
                if condition == "queue":
                    ctx.queue.append(object())
                elif condition == "pending":
                    # No real decoder item: keep the proof predicate exercised
                    # while avoiding fake work in the unrelated release path.
                    pending = NS(context=ctx)
                    f.source._binary_pending["fixture"] = pending
                    original = f.source._release
                    f.source._release = lambda item: f.source._binary_pending.pop("fixture", None) if item is pending else original(item)
                elif condition == "joined":
                    ctx.joined.add("fixture")
                elif condition == "acknowledged":
                    ctx.run.acknowledged = True
                elif condition == "cut":
                    ctx.run.cut = 0
                elif condition == "identity":
                    f.host._identity_epochs[f.sid] += 1
                else:
                    f.now += 9
                f.respond("start", **cache_blocked())
                self.assertFalse(f.source.metadata(f.sid)["startup_retry"]["cache_rejected_before_baseline"])
                self.assertEqual(f.baselines + f.events, [])

    def test_new_run_and_new_context_cannot_reuse_cached_start_refusal(self):
        f = self.fixture()
        f.respond("start", **cache_blocked())
        old = copy.deepcopy(f.source.metadata(f.sid)["startup_retry"])
        f.respond("stop")
        f.source.tick()
        f.respond("preflight")
        self.assertTrue(f.source.start(f.sid, object()))
        current = f.source.metadata(f.sid)["startup_retry"]
        self.assertNotEqual(old["run_key"], current["run_key"])
        self.assertFalse(current["cache_rejected_before_baseline"])
        # A successfully acknowledged run must not gain a startup exception
        # when its later poll has the very same diagnostic text.
        f.respond("start")
        f.source.tick()
        f.respond("poll", **cache_blocked())
        self.assertFalse(f.source.metadata(f.sid)["startup_retry"]["cache_rejected_before_baseline"])
        f.respond("stop")
        self.assertTrue(f.attach())
        self.assertIsNone(f.source.metadata(f.sid)["startup_retry"])

    def test_cleanup_failure_or_later_unrelated_failure_revokes_proof(self):
        for condition in ("cleanup", "preflight", "ownership"):
            with self.subTest(condition=condition):
                f = self.fixture()
                f.respond("start", **cache_blocked())
                if condition == "cleanup":
                    f.respond("stop", status="BLOCKED")
                elif condition == "preflight":
                    f.respond("stop")
                    f.source.tick()
                    f.respond("preflight", **cache_blocked())
                else:
                    f.source._retire(f.sid, f.source._contexts[f.sid], "SCOPE_CHANGED")
                self.assertFalse(f.source.metadata(f.sid)["startup_retry"]["cache_rejected_before_baseline"])

    def test_synchronous_start_refusal_never_reports_started(self):
        fixture = dual.StoreDualSourceTests("test_default_off_and_shared_capability_do_not_arm_or_start_a_decoder")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        f = fixture.f
        f.ready()
        original = f.page.runJavaScript
        def synchronous(code, callback):
            original(code, callback)
            if f.page.calls[-1][0] == "start":
                f.respond("start", **cache_blocked())
        f.page.runJavaScript = synchronous
        self.assertFalse(f.source.start(f.sid, f.token))
        self.assertTrue(f.source.metadata(f.sid)["startup_retry"]["cache_rejected_before_baseline"])
        self.assertEqual(f.baselines + f.events, [])


class FailedStartupPageTests(unittest.TestCase):
    def fixture(self):
        h = Harness()
        h.c.timeout = 300.0
        record = h.registry.get("a")
        record.update(ai_enabled=True, auto_reply_enabled=True)
        browser = h.host.browsers["a"]
        browser.current_route_kind = "chat_url"
        browser.session = dict(record)
        browser._disposed = False
        browser.reload = Mock()
        page = NS(profile=lambda: browser.profile)
        browser.view.page = lambda: page
        h.host.page_states = {"a": ("error", "load failed")}
        h.host.account_states["a"] = "unverified"
        h.source["a"].update(phase="OFF", subscription_attempted=False)
        h.adapter.ready["a"] = False
        return h, browser

    def test_timed_out_background_workbench_can_retry_once_without_admitting_unverified_page(self):
        h, browser = self.fixture()
        inspect = h.adapter.inspect
        h.adapter.inspect = lambda sid: {**inspect(sid), "route": browser.current_route_kind,
            "page_state": h.host.page_states[sid][0], "account_state": h.host.account_states[sid]}
        h.start()
        browser.reload.assert_called_once_with()
        h.now = 301.0
        self.assertEqual(h.c.tick()["stores"]["a"]["recovery_reason"], "STARTUP_WAIT_RETRY")
        h.now = 601.0
        h.c.tick()
        self.assertEqual(browser.reload.call_count, 2)
        self.assertEqual(h.adapter.runs, {})
        h.now = 1250.0
        h.c.tick()
        h.now = 1290.0
        h.c.tick()
        self.assertEqual(browser.reload.call_count, 2)
        self.assertEqual(h.adapter.runs, {})

    def test_workbench_continuation_requires_background_page_and_confirmed_cleanup(self):
        h, browser = self.fixture()
        inspect = h.adapter.inspect
        h.adapter.inspect = lambda sid: {**inspect(sid), "route": browser.current_route_kind,
            "page_state": h.host.page_states[sid][0], "account_state": h.host.account_states[sid]}
        h.start()
        h.now = 301.0
        h.c.tick()
        h.now = 601.0
        h.host.current_session_id = "a"
        h.c.tick()
        browser.reload.assert_called_once_with()
        h.host.current_session_id = ""
        h.source["a"]["receive_result_unverified"] = True
        h.c.tick()
        browser.reload.assert_called_once_with()
        h.source["a"]["receive_result_unverified"] = False
        h.c.tick()
        self.assertEqual(browser.reload.call_count, 2)
        h.host.page_states["a"] = ("ready", "")
        h.host.account_states["a"] = "verified"
        h.adapter.ready["a"] = True
        self.assertTrue(h.c.tick()["stores"]["a"]["ready"])
        self.assertEqual(h.adapter.runs, {"a": 1})

    def test_owned_background_load_failure_retries_before_admission_timeout(self):
        h, browser = self.fixture()
        state = h.start()["stores"]["a"]
        browser.reload.assert_called_once_with()
        self.assertEqual(state["phase"], "PREPARING")
        self.assertEqual(h.adapter.runs, {})
        h.now = 30.0
        h.c.tick()
        browser.reload.assert_called_once_with()
        h.host.page_states["a"] = ("ready", "")
        h.host.account_states["a"] = "verified"
        h.adapter.ready["a"] = True
        self.assertTrue(h.c.tick()["stores"]["a"]["ready"])
        self.assertEqual(h.adapter.runs, {"a": 1})

    def test_background_login_load_failure_retries_once_then_requires_fresh_identity(self):
        h, browser = self.fixture()
        browser.current_route_kind = "login"
        browser.login_page_load_failed = Mock(return_value=True)
        self.assertEqual(h.start()["stores"]["a"]["phase"], "PREPARING")
        browser.reload.assert_called_once_with()
        self.assertEqual(h.adapter.runs, {})

        h.now = 30.0
        h.c.tick()
        browser.reload.assert_called_once_with()
        h.host.page_states["a"] = ("ready", "")
        browser.current_route_kind = "chat_url"
        browser.login_page_load_failed.return_value = False
        h.c.tick()
        self.assertEqual(h.adapter.runs, {})
        h.host.account_states["a"] = "verified"
        h.adapter.ready["a"] = True
        self.assertTrue(h.c.tick()["stores"]["a"]["ready"])
        self.assertEqual(h.adapter.runs, {"a": 1})

    def expired_background_login(self):
        h, browser = self.fixture()
        login_url = "https://fxg.jinritemai.com/login/common"
        h.registry.get("a")["login_url"] = browser.session["login_url"] = login_url
        browser.current_route_kind = "login"
        browser.login_page_load_failed = Mock(return_value=True)
        browser.view.page().url = lambda: NS(toString=lambda: login_url)
        inspect = h.adapter.inspect

        def inspect_page(sid):
            return {**inspect(sid), "route": browser.current_route_kind,
                    "page_state": h.host.page_states[sid][0],
                    "account_state": h.host.account_states[sid]}

        h.adapter.inspect = inspect_page
        h.start()
        browser.reload.assert_called_once_with()
        h.now = h.c.timeout + 1.0
        state = h.c.tick()["stores"]["a"]
        self.assertEqual(state["recovery_reason"], "STARTUP_WAIT_RETRY")
        return h, browser

    def test_timed_out_login_load_reenters_admission_after_reload_cooldown(self):
        h, browser = self.expired_background_login()
        h.now = 550.0
        h.c.tick()
        browser.reload.assert_called_once_with()
        self.assertEqual(h.adapter.runs, {})

        h.now = 601.0
        h.c.tick()
        self.assertEqual(browser.reload.call_count, 2)
        self.assertEqual(h.adapter.prepares, ["a"])
        self.assertEqual(h.adapter.runs, {})

        h.host.page_states["a"] = ("ready", "")
        browser.login_page_load_failed.return_value = False
        h.now = 950.0
        waiting = h.c.tick()["stores"]["a"]
        self.assertEqual(waiting["reason"], "LOGIN_REQUIRED")
        self.assertTrue(waiting["desired"])
        self.assertEqual(browser.reload.call_count, 2)

        browser.current_route_kind = "chat_url"
        h.c.tick()
        self.assertEqual(h.adapter.runs, {})
        h.host.account_states["a"] = "verified"
        h.adapter.ready["a"] = True
        self.assertTrue(h.c.tick()["stores"]["a"]["ready"])
        self.assertEqual(h.adapter.runs, {"a": 1})

    def test_timed_out_login_that_becomes_usable_waits_without_refreshing_the_operator(self):
        h, browser = self.expired_background_login()
        h.host.current_session_id = "a"
        h.host.page_states["a"] = ("ready", "平台登录页")
        browser.login_page_load_failed.return_value = False
        h.now = h.c.timeout + 32.0
        h.c.tick()
        state = h.c.tick()["stores"]["a"]
        self.assertEqual(state["phase"], "BLOCKED")
        self.assertEqual(state["reason"], "LOGIN_REQUIRED")
        self.assertTrue(state["requested"])
        browser.reload.assert_called_once_with()
        self.assertEqual(h.adapter.runs, {})

        browser.current_route_kind = "chat_url"
        h.c.tick()
        self.assertEqual(h.adapter.runs, {})
        h.host.account_states["a"] = "verified"
        h.adapter.ready["a"] = True
        self.assertTrue(h.c.tick()["stores"]["a"]["ready"])
        self.assertEqual(h.adapter.runs, {"a": 1})

    def test_timed_out_login_load_preserves_foreground_and_missing_proof(self):
        for issue in ("selected", "popup", "loaded_qr", "missing_failure",
                      "changed_binding", "active_dispatch"):
            with self.subTest(issue=issue):
                h, browser = self.expired_background_login()
                if issue == "selected":
                    h.host.current_session_id = "a"
                elif issue == "popup":
                    browser._popup_pages = {object(): object()}
                elif issue == "loaded_qr":
                    h.host.page_states["a"] = ("ready", "")
                elif issue == "missing_failure":
                    browser.login_page_load_failed.return_value = False
                elif issue == "changed_binding":
                    h.registry.get("a")["user_id"] = "other-operator"
                else:
                    h.confirming["a"] = True
                h.now = 601.0
                h.c.tick()
                browser.reload.assert_called_once_with()
                self.assertEqual(h.adapter.runs, {})

    def test_login_with_operator_access_or_lost_failure_proof_does_not_reload(self):
        for issue in ("selected", "popup", "loading", "ready", "replaced"):
            with self.subTest(issue=issue):
                h, browser = self.fixture()
                browser.current_route_kind = "login"
                browser.login_page_load_failed = Mock(return_value=True)
                if issue == "selected":
                    h.host.current_session_id = "a"
                elif issue == "popup":
                    browser._popup_pages = {object(): object()}
                elif issue == "replaced":
                    browser.login_page_load_failed.side_effect = [True, False]
                else:
                    h.host.page_states["a"] = (issue, "")
                h.start()
                browser.reload.assert_not_called()
                self.assertEqual(h.adapter.runs, {})

    def test_failed_reload_recovers_after_unused_source_scope_changes(self):
        for changed in ({}, {"subscription_attempted": True}, {"subscription_acknowledged": True},
                        {"cleanup_confirmed": False}, {"receive_result_unverified": True},
                        {"reason": "SESSION_RELEASED"}):
            with self.subTest(changed=changed):
                h, browser = self.fixture()
                h.source["a"].update(phase="UNAVAILABLE", reason="SCOPE_CHANGED", ready=False,
                                     subscription_attempted=False, subscription_acknowledged=False)
                h.source["a"].update(changed)
                h.start()
                self.assertEqual(h.adapter.runs, {})
                self.assertEqual(browser.reload.call_count, 0 if changed else 1)
                if not changed:
                    h.now = 30.0
                    h.c.tick()
                    browser.reload.assert_called_once_with()
                    h.host.page_states["a"] = ("ready", "")
                    h.host.account_states["a"] = "verified"
                    h.adapter.ready["a"] = True
                    self.assertTrue(h.c.tick()["stores"]["a"]["ready"])
                    self.assertEqual(h.adapter.runs, {"a": 1})

    def merchant_fixture(self):
        h, browser = self.fixture()
        entry = "https://im.jinritemai.com/pc_seller_v2/main/workspace"
        h.registry.get("a")["entry_url"] = entry
        browser.session["entry_url"] = entry
        browser.view.url = lambda: NS(toString=lambda: "https://fxg.jinritemai.com/ffa/mshop/homepage/index")
        browser.current_route_kind = "merchant"
        browser.return_to_entry = Mock(return_value=True)
        h.host.page_states["a"] = ("ready", "")
        return h, browser

    def test_merchant_redirect_retries_known_chat_entry_once_then_waits_for_identity(self):
        h, browser = self.merchant_fixture()
        self.assertEqual(h.start()["stores"]["a"]["phase"], "PREPARING")
        h.now = 14.0
        h.c.tick()
        browser.return_to_entry.assert_not_called()
        h.now = 15.0
        self.assertEqual(h.c.tick()["stores"]["a"]["phase"], "PREPARING")
        browser.return_to_entry.assert_called_once_with()
        self.assertEqual(h.adapter.runs, {})
        h.now = 45.0
        h.c.tick()
        browser.return_to_entry.assert_called_once_with()
        browser.reload.assert_not_called()

        browser.current_route_kind = "chat_url"
        h.host.account_states["a"] = "verified"
        h.adapter.ready["a"] = True
        self.assertTrue(h.c.tick()["stores"]["a"]["ready"])
        self.assertEqual(h.adapter.runs, {"a": 1})

    def test_loading_merchant_wait_does_not_hold_admission_on_page_resources(self):
        h, browser = self.merchant_fixture()
        browser.advance_loading_workbench = Mock(return_value=True)
        h.host.page_states["a"] = ("loading", "")
        h.start()
        h.now = 14.0
        h.c.tick()
        browser.advance_loading_workbench.assert_not_called()
        h.now = 15.0
        self.assertEqual(h.c.tick()["stores"]["a"]["phase"], "PREPARING")
        browser.advance_loading_workbench.assert_called_once_with()
        browser.return_to_entry.assert_not_called()
        self.assertEqual(h.adapter.runs, {})
        h.now = 45.0
        h.c.tick()
        browser.advance_loading_workbench.assert_called_once_with()

    def test_merchant_retry_requires_background_owner_and_canonical_entry(self):
        for condition in ("selected", "cleanup", "foreign_url", "wrong_entry"):
            with self.subTest(condition=condition):
                h, browser = self.merchant_fixture()
                if condition == "selected":
                    h.host.current_session_id = "a"
                elif condition == "cleanup":
                    h.source["a"]["cleanup_confirmed"] = False
                elif condition == "foreign_url":
                    browser.view.url = lambda: NS(toString=lambda: "https://example.invalid")
                else:
                    browser.session["entry_url"] = "https://example.invalid"
                h.start()
                h.now = 20.0
                h.c.tick()
                browser.return_to_entry.assert_not_called()
                self.assertEqual(h.adapter.runs, {})

    def test_selecting_the_merchant_page_restarts_the_background_wait(self):
        h, browser = self.merchant_fixture()
        h.start()
        h.now = 5.0
        h.host.current_session_id = "a"
        h.c.tick()
        h.now = 25.0
        h.host.current_session_id = None
        h.c.tick()
        browser.return_to_entry.assert_not_called()
        h.now = 40.0
        h.c.tick()
        browser.return_to_entry.assert_called_once_with()

    def test_ambiguous_or_operator_owned_page_never_reloads(self):
        for issue in ("selected", "cleaning", "pending", "wrong_profile", "different_binding", "login"):
            with self.subTest(issue=issue):
                h, browser = self.fixture()
                if issue == "selected":
                    h.host.current_session_id = "a"
                elif issue == "cleaning":
                    h.source["a"]["cleanup_confirmed"] = False
                elif issue == "pending":
                    h.shutdown["a"] = {"pending": True}
                elif issue == "wrong_profile":
                    page = NS(profile=object)
                    browser.view.page = lambda: page
                elif issue == "different_binding":
                    browser.session["shop_id"] = "other"
                else:
                    browser.current_route_kind = "login"
                h.start()
                browser.reload.assert_not_called()
                self.assertEqual(h.adapter.runs, {})


class FleetStartupRetryTests(unittest.TestCase):
    def harness(self):
        h = Harness()
        def starting(sid, enabled):
            if enabled:
                h.source[sid]["startup_retry"] = {"schema_version": 1, "generation": 7,
                    "run_key": format(h.adapter.runs[sid], "032x"), "cache_rejected_before_baseline": False}
                h.adapter.states[sid].update(ready=False, phase="STARTING", reason="BASELINE_PENDING")
        h.adapter.enable_hook = starting
        h.start()
        self.assertEqual(h.c._intents["a"]["startup_run"], (7, "0" * 31 + "1"))
        self.blocked(h)
        return h

    @staticmethod
    def blocked(h):
        h.adapter.states["a"].update(enabled=False, ready=False, phase="PAUSED", reason="SOURCE_NOT_READY")
        h.source["a"]["startup_retry"]["cache_rejected_before_baseline"] = True

    def test_recovering_poll_timeout_reloads_only_clean_background_douyin(self):
        from ui.reception_fleet import ReceptionFleetCoordinator

        for variant in ("safe", "selected", "cleanup_pending", "unverified", "other_platform", "other_failure"):
            with self.subTest(variant=variant):
                sid, token, intent = "a", object(), {"recovering": True}
                source = {
                    "cleanup_done": True, "cleanup_confirmed": variant != "cleanup_pending",
                    "receive_result_unverified": variant == "unverified",
                    "last_source_failure": {
                        "action": "poll",
                        "check": "native_source_callback_timeout" if variant != "other_failure" else "other",
                    },
                }
                host = NS(current_session_id=sid if variant == "selected" else None,
                          registry={sid: {"platform": "pinduoduo" if variant == "other_platform" else "douyin"}})
                controller = NS(host=host, _pending={sid: token}, _pending_current=Mock(return_value=True),
                                _stop_pending=Mock(), _source_metadata=Mock(return_value=source),
                                _recheck_intent=Mock(return_value=True), _maybe_reload_stuck_startup=Mock(),
                                _retry_later=Mock())
                ReceptionFleetCoordinator._expire_pending_admission(controller, sid, token, intent)
                self.assertEqual(controller._maybe_reload_stuck_startup.call_count, int(variant == "safe"))
                controller._retry_later.assert_called_once_with(sid, intent)

    def test_current_unacknowledged_start_retries_with_cleanup_and_new_baseline(self):
        h = self.harness()
        waiting = h.c.tick()["stores"]["a"]
        self.assertTrue(waiting["desired"])
        self.assertTrue(waiting["reconnecting"])
        self.assertEqual(h.adapter.runs["a"], 1)
        h.finish_retry()
        self.assertEqual(h.adapter.runs["a"], 2)
        self.assertEqual(h.c._intents["a"]["startup_run"], (7, "0" * 31 + "2"))
        self.assertTrue(h.c._intents["a"]["recovering"])
        h.adapter.states["a"].update(ready=True, phase="RUNNING", reason="BACKEND_READY")
        state = h.c.tick()["stores"]["a"]
        self.assertTrue(state["ready"])
        self.assertFalse(state["reconnecting"])

    def test_missing_stale_different_run_or_generation_never_retries(self):
        for condition in ("missing", "old_report_only", "run", "generation", "not_rejected", "schema", "bool_generation", "missing_admission"):
            with self.subTest(condition=condition):
                h = self.harness()
                proof = h.source["a"]["startup_retry"]
                if condition in {"missing", "old_report_only"}:
                    h.source["a"].pop("startup_retry")
                    if condition == "old_report_only":
                        h.source["a"]["source_run_retirement"] = {"first_retire": {
                            "response_status": "BLOCKED", "first_diagnostic": "CDP_JOIN_CACHE_NOT_READY"}}
                elif condition == "run":
                    proof["run_key"] = "f" * 32
                elif condition == "generation":
                    proof["generation"] += 1
                elif condition == "not_rejected":
                    proof["cache_rejected_before_baseline"] = False
                elif condition == "schema":
                    proof["schema_version"] = 2
                elif condition == "bool_generation":
                    proof["generation"] = True
                else:
                    h.c._intents["a"]["startup_run"] = None
                h.finish_retry()
                # 2026-11-15 强制接管语义：proof 无效的原 intent 被
                # RECOVERY_CAUSE_REJECTED 拒绝（校验不放宽），随后 restore
                # 扫描重新走完整预检准入——新 intent 从零预检，不沿用旧
                # run 续命（与 test_reception_fleet_reconnect 同款改写）。
                self.assertEqual(h.adapter.runs["a"], 2)
                self.assertTrue(h.c.desired("a"))
                self.assertEqual(h.c._intents["a"]["attempts"], 0)

    def test_original_cleanup_identity_pending_and_delivery_protections_still_apply(self):
        for condition in ("unknown", "inflight", "pending", "cleanup_wait", "cleanup_failed", "binary_failed", "identity", "pause"):
            with self.subTest(condition=condition):
                h = self.harness()
                if condition == "unknown":
                    h.unknown["a"] = True
                elif condition in {"inflight", "pending"}:
                    h.shutdown["a"] = {"in_flight" if condition == "inflight" else "pending": True}
                elif condition == "cleanup_wait":
                    h.source["a"].update(cleanup_done=False, cleanup_confirmed=False)
                elif condition == "cleanup_failed":
                    h.source["a"]["cleanup_confirmed"] = False
                elif condition == "binary_failed":
                    h.source["a"]["binary_cleanup_confirmed"] = False
                elif condition == "identity":
                    h.host.account_states["a"] = "expired"
                else:
                    h.c.pause(["a"])
                h.finish_retry()
                if condition in {"cleanup_failed", "binary_failed"}:
                    # 2026-11-15 强制接管语义：清理未确认的恢复 proof 被
                    # RECOVERY_CLEANUP_UNCONFIRMED 拒绝（防护保持），随后
                    # restore 扫描重新走全量预检准入——不沿用旧 proof 续命
                    # （与 test_reception_fleet_reconnect 同款改写）。
                    self.assertEqual(h.adapter.runs["a"], 2)
                    self.assertTrue(h.c.desired("a"))
                else:
                    self.assertEqual(h.adapter.runs["a"], 1)

    def test_proof_revocation_during_backoff_or_after_new_attempt_is_not_general_retry(self):
        for stage in ("backoff", "new_attempt"):
            with self.subTest(stage=stage):
                h = self.harness()
                h.c.tick()
                if stage == "new_attempt":
                    h.finish_retry()
                    self.blocked(h)
                attempts = h.adapter.runs["a"]
                h.source["a"]["startup_retry"]["cache_rejected_before_baseline"] = False
                h.now += 10
                h.c.tick()
                self.assertFalse(h.c.desired("a"))
                self.assertEqual(h.adapter.runs["a"], attempts)
                # 2026-11-15 强制接管语义：proof 撤销不算一般重试（当前
                # intent 被 RECOVERY_CAUSE_REJECTED 拒绝、attempt 不推进），
                # 但 restore 扫描随后重新全量预检准入——新 intent 从零开始。
                h.c.tick()
                self.assertTrue(h.c.desired("a"))
                self.assertEqual(h.adapter.runs["a"], attempts + 1)

    def test_second_exact_cache_race_uses_new_admission_proof(self):
        h = self.harness()
        first = h.c._intents["a"]["startup_run"]
        h.finish_retry()
        self.assertNotEqual(h.c._intents["a"]["startup_run"], first)
        self.blocked(h)
        h.finish_retry()
        self.assertEqual(h.adapter.runs["a"], 3)
        self.assertTrue(h.c.desired("a"))
        self.assertTrue(h.c._intents["a"]["recovering"])

    def test_synchronous_admission_failure_cannot_use_unadmitted_proof(self):
        h = Harness()
        def rejected(sid, enabled):
            if enabled:
                h.source[sid]["startup_retry"] = {"schema_version": 1, "generation": 7,
                    "run_key": "1" * 32, "cache_rejected_before_baseline": True}
                h.adapter.states[sid].update(enabled=False, ready=False, phase="PAUSED", reason="SOURCE_NOT_READY")
        h.adapter.enable_hook = rejected
        h.start()
        h.now += 60
        h.c.tick()
        # 2026-11-15 强制接管语义：同步准入失败即拒绝（未准入 proof 从未被
        # 用于恢复——desired 保持 False），restore 扫描随后重准入仍被同一
        # enable 钩子拒绝，runs 记两次全量尝试。
        self.assertFalse(h.c.desired("a"))
        self.assertEqual(h.adapter.runs["a"], 2)


class RuntimeStallReloadTests(unittest.TestCase):
    """运行时停顿自愈：RUNNING 店页面崩溃/收包停顿有界时长后页内 reload。"""

    def _running(self):
        h = Harness()
        browser = h.host.browsers["a"]
        browser.reload = Mock()
        h.c._targets.add("a")
        h.c.fleet.metadata = lambda session_ids=None: {
            "phase": "RUNNING", "total": 1, "ready": 1, "requested": 1,
            "stores": {"a": {"platform": "douyin", "enabled": True, "requested": True,
                              "ready": True, "phase": "RUNNING", "dispatch_pending": False,
                              "stop_unverified": False, "can_send": False}}}
        return h, browser

    def test_renderer_error_reloads_after_bounded_duration(self):
        h, browser = self._running()
        h.host.page_states = {"a": ("error", "renderer dead")}
        h.c._tick_runtime_stalls()  # now=0，未达 120s
        browser.reload.assert_not_called()
        h.now = 200.0
        h.c._tick_runtime_stalls()
        browser.reload.assert_called_once_with()

    def test_renderer_error_reloads_even_when_disabled(self):
        # page=error 是页面级故障：enabled=False（PAUSED）也应 reload 自愈，
        # 否则 page=error 把店打到 PAUSED 后 reload 被跳过、永久卡死无法自愈。
        h, browser = self._running()
        h.c.fleet.metadata = lambda session_ids=None: {
            "phase": "PARTIAL", "total": 1, "ready": 0, "requested": 1,
            "stores": {"a": {"platform": "douyin", "enabled": False, "requested": False,
                              "ready": False, "phase": "PAUSED", "dispatch_pending": False,
                              "stop_unverified": False, "can_send": False}}}
        h.host.page_states = {"a": ("error", "renderer dead")}
        h.c._tick_runtime_stalls()  # now=0，未达 120s
        browser.reload.assert_not_called()
        h.now = 200.0
        h.c._tick_runtime_stalls()
        browser.reload.assert_called_once_with()

    def test_receive_unverified_stall_reloads(self):
        h, browser = self._running()
        h.source["a"]["receive_result_unverified"] = True
        h.c._tick_runtime_stalls()  # now=0，first=0，未达 60s
        browser.reload.assert_not_called()
        h.now = 70.0
        h.c._tick_runtime_stalls()  # 70s >= 60s，重载
        browser.reload.assert_called_once_with()

    def test_native_callback_timeout_stall_reloads(self):
        h, browser = self._running()
        h.source["a"]["poll_callback_timed_out"] = True
        h.source["a"]["last_source_failure"] = {"action": "poll",
            "check": "native_source_callback_timeout", "diagnostics": []}
        h.c._tick_runtime_stalls()  # now=0，first=0，未达 120s
        browser.reload.assert_not_called()
        h.now = 200.0
        h.c._tick_runtime_stalls()
        browser.reload.assert_called_once_with()

    def test_focus_read_stall_reloads_even_with_dispatch_pending(self):
        h, browser = self._running()
        # 聚焦 READ 阶段停顿无发送副作用，即便 dispatch_pending=True 也应重载。
        h.c.fleet.metadata = lambda session_ids=None: {
            "phase": "RUNNING", "total": 1, "ready": 1, "requested": 1,
            "stores": {"a": {"platform": "douyin", "enabled": True, "requested": True,
                              "ready": True, "phase": "RUNNING", "dispatch_pending": True,
                              "stop_unverified": False, "can_send": False}}}
        h.host.store_focus = NS(metadata=lambda sid: {"phase": "READ",
            "last_read_result": "PENDING", "last_failure": {"reason": "DEADLINE_EXPIRED"}})
        h.c._tick_runtime_stalls()  # now=0，first=0，未达 120s
        browser.reload.assert_not_called()
        h.now = 200.0
        h.c._tick_runtime_stalls()
        browser.reload.assert_called_once_with()

    def test_focus_read_stall_reloads_at_short_threshold(self):
        # 聚焦读取停顿用更短阈值（30s），保证 180 秒窗口内能重载恢复。
        h, browser = self._running()
        h.host.store_focus = NS(metadata=lambda sid: {"phase": "READ",
            "last_read_result": "PENDING", "last_failure": {"reason": "DEADLINE_EXPIRED"}})
        h.c._tick_runtime_stalls()  # now=0, first=0
        h.now = 25.0
        h.c._tick_runtime_stalls()  # 25s < 30s 阈值，不重载
        browser.reload.assert_not_called()
        h.now = 40.0
        h.c._tick_runtime_stalls()  # 40s >= 30s 阈值，重载
        browser.reload.assert_called_once_with()

    def test_focus_recovered_does_not_reload(self):
        h, browser = self._running()
        h.host.store_focus = NS(metadata=lambda sid: {"phase": "IDLE",
            "last_read_result": "NORMALIZED", "last_failure": None})
        for h.now in (0.0, 200.0, 720.0):
            h.c._tick_runtime_stalls()
        browser.reload.assert_not_called()

    def test_recovered_listener_keeps_last_failure_without_reloading(self):
        for action in ("preflight", "start", "poll"):
            with self.subTest(action=action):
                h, browser = self._running()
                h.source["a"].update(phase="ACTIVE", last_source_failure={
                    "action": action, "check": "native_source_callback_timeout", "diagnostics": []})
                for h.now in (0.0, 120.0, 720.0):
                    h.c._tick_runtime_stalls()
                browser.reload.assert_not_called()

    def test_verified_poll_ends_stall_before_next_timeout(self):
        h, browser = self._running()
        h.source["a"].update(poll_callback_timed_out=True, last_source_failure={
            "action": "poll", "check": "native_source_callback_timeout", "diagnostics": []})
        h.c._tick_runtime_stalls()
        h.now = 119.0
        del h.source["a"]["poll_callback_timed_out"]
        h.c._tick_runtime_stalls()
        h.now = 120.0
        h.source["a"]["poll_callback_timed_out"] = True
        h.c._tick_runtime_stalls()
        browser.reload.assert_not_called()
        h.now = 240.0
        h.c._tick_runtime_stalls()
        browser.reload.assert_called_once_with()

    def test_healthy_shop_never_reloads(self):
        h, browser = self._running()
        h.now = 1000.0
        h.c._tick_runtime_stalls()
        browser.reload.assert_not_called()

    def test_reload_respects_cooldown(self):
        h, browser = self._running()
        h.host.page_states = {"a": ("error", "renderer dead")}
        h.c._tick_runtime_stalls()  # now=0，first=0，未达 120s
        h.now = 200.0
        h.c._tick_runtime_stalls()
        browser.reload.assert_called_once_with()
        h.now = 400.0
        h.c._tick_runtime_stalls()  # 600s 冷却内不重复
        browser.reload.assert_called_once_with()

    def _soft_paused(self):
        # 软暂停店：fleet 相位仍 RUNNING（防抖期内 entry 不更新、ready 缓存仍 True），
        # 但源已 retire（source 的即时 ready=False）。
        h, browser = self._running()
        h.source["a"]["ready"] = False
        return h, browser

    def test_source_not_ready_but_page_ready_reloads_before_debounce(self):
        # 软暂停店（fleet RUNNING、源 ready=False）且页面仍 ready：源订阅失败/已 retire，
        # 应在 60s（<120s 防抖）内 reload 恢复，避免 SOURCE_OR_PAGE_NOT_READY 暂停。
        h, browser = self._soft_paused()
        h.host.page_states = {"a": ("ready", "")}
        h.c._tick_runtime_stalls()  # now=0，first=0，未达 60s
        browser.reload.assert_not_called()
        h.now = 70.0
        h.c._tick_runtime_stalls()  # 70s >= 60s 阈值，重载
        browser.reload.assert_called_once_with()

    def test_soft_paused_verified_pdd_poll_failure_reloads_without_bypassing_guards(self):
        for guard in (None, "dispatch_pending", "stop_unverified", "explicit_pause", "account_mismatch",
                      "in_flight", "unverified_dispatch", "missing_shutdown_proof", "other_source_failure"):
            with self.subTest(guard=guard):
                h, browser = self._running()
                store = {"platform": "pinduoduo", "enabled": False, "ready": False, "phase": "PAUSED",
                         "reason": "RECEIVE_RESULT_UNVERIFIED", "dispatch_pending": False, "stop_unverified": False}
                h.c.fleet.metadata = lambda session_ids=None: {"stores": {"a": store}}
                h.host.page_states = {"a": ("ready", "")}
                h.host.account_states = {"a": "mismatch" if guard == "account_mismatch" else "verified"}
                shutdown = {key: key == guard for key in ("enabled", "pending", "in_flight", "unverified_dispatch")}
                h.host.auto_controller.shutdown_state = Mock(
                    return_value={} if guard == "missing_shutdown_proof" else shutdown)
                h.source["a"].update(receive_result_unverified=True,
                                     receive_unverified_cause="RECEIVE_MARK_FAILED_REQUEST",
                                     last_source_failure={"action": "start" if guard == "other_source_failure" else "poll",
                                                          "check": "native_source_callback_timeout"})
                if guard == "explicit_pause":
                    h.c._explicit_pause.add("a")
                elif guard in store:
                    store[guard] = True
                for h.now in (0.0, 70.0):
                    h.c._tick_runtime_stalls()
                self.assertEqual(browser.reload.call_count, int(guard is None))

    def test_starting_shop_page_not_ready_does_not_reload(self):
        # 源未就绪但页面也没 ready（正在加载/尚未进入接待页）：不误判为停顿重载。
        h, browser = self._soft_paused()
        h.host.page_states = {"a": ("loading", "")}
        for h.now in (0.0, 70.0, 200.0):
            h.c._tick_runtime_stalls()
        browser.reload.assert_not_called()

    def test_starting_phase_shop_does_not_reload_on_source_not_ready(self):
        # fleet 相位 STARTING（仍在准入启动、非防抖期软暂停）：源 ready=False 不重载。
        h, browser = self._soft_paused()
        h.c.fleet.metadata = lambda session_ids=None: {
            "phase": "STARTING", "total": 1, "ready": 0, "requested": 1,
            "stores": {"a": {"platform": "douyin", "enabled": True, "requested": True,
                              "ready": False, "phase": "STARTING", "dispatch_pending": False,
                              "stop_unverified": False, "can_send": False}}}
        h.host.page_states = {"a": ("ready", "")}
        for h.now in (0.0, 70.0, 200.0):
            h.c._tick_runtime_stalls()
        browser.reload.assert_not_called()


if __name__ == "__main__":
    unittest.main()
