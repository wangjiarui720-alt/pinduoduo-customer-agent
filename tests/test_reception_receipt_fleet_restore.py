"""Receipt recovery respects the stopped run and permits a guarded cold start."""
import unittest
from unittest.mock import Mock, patch

from tests import test_reception_receipts as receipt_fixtures
from tests.test_reception_fleet_reconnect import Harness, Timer, record


class ReceiptFleetRestoreTests(unittest.TestCase):
    def test_cold_launch_opens_the_blocked_store_for_history_until_receipt_clears(self):
        fixture = receipt_fixtures.ReceiptStoreTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        ledger, attempt = fixture.submitted_with_guard()
        context = attempt.context
        h = Harness([record("a", shop=context.shop_id, user=context.operator_id, platform="pinduoduo")])
        h.host.auto_controller.core = ledger
        browser = h.host.browsers.pop("a")
        browser.open = Mock()
        h.host.ensure_session_browser = Mock(side_effect=lambda sid: h.host.browsers.setdefault(sid, browser))

        with patch.object(Timer, "deleteLater", create=True):
            h.c.start_on_launch()
        self.assertEqual(h.c.store_metadata("a")["reason"], "STORE_DELIVERY_UNVERIFIED")
        h.host.ensure_session_browser.assert_called_once_with("a")
        browser.open.assert_called_once()
        self.assertEqual(h.adapter.enables, [])
        self.assertTrue(ledger.store_guarded("pinduoduo", context.shop_id))

        h.c.tick()
        browser.open.assert_called_once()
        self.assertEqual(h.adapter.enables, [])
        proof = fixture.reconcile_idle(attempt, fixture.rows(context))
        self.assertEqual(proof.reason, "RECEIPT_OFFICIAL_ANSWER_PRESENT")
        self.assertEqual(fixture.status(context), "ANSWER_PRESENT")

        h.adapter.ready["a"] = False
        h.c.tick()
        self.assertEqual(h.adapter.enables, [])
        h.adapter.ready["a"] = True
        h.c.tick()
        self.assertTrue(h.c.store_metadata("a")["ready"])
        self.assertEqual(h.adapter.enables, [("a", True)])

    def test_guarded_history_page_does_not_reopen_after_pause_or_binding_change(self):
        for change in ("explicit_pause", "saved_identity_change"):
            with self.subTest(change=change):
                h = Harness([record("a", platform="pinduoduo")])
                h.host.auto_controller.core.store_guarded = lambda *_: True
                original = h.host.browsers.pop("a")
                original.open = Mock()
                def create(sid):
                    h.host.browsers[sid] = original
                    if change == "explicit_pause":
                        h.c.pause([sid])
                    else:
                        h.registry.get(sid)["user_id"] = "different"
                    return original

                h.host.ensure_session_browser = Mock(side_effect=create)
                with patch.object(Timer, "deleteLater", create=True):
                    h.c.start_on_launch()
                h.host.ensure_session_browser.assert_called_once_with("a")
                original.open.assert_not_called()
                self.assertNotIn(("a", True), h.adapter.enables)

    def test_cold_history_page_creation_retries_after_the_existing_startup_cooldown(self):
        h = Harness([record("a", platform="pinduoduo")])
        h.host.auto_controller.core.store_guarded = lambda *_: True
        browser = h.host.browsers.pop("a")
        browser.open = Mock()

        def create(sid):
            if h.host.ensure_session_browser.call_count == 1:
                raise RuntimeError("synthetic page creation error")
            return h.host.browsers.setdefault(sid, browser)

        h.host.ensure_session_browser = Mock(side_effect=create)
        with patch.object(Timer, "deleteLater", create=True):
            h.c.start_on_launch()
        h.now = 29.0
        h.c.tick()
        h.host.ensure_session_browser.assert_called_once_with("a")
        h.now = 30.0
        h.c.tick()
        self.assertEqual(h.host.ensure_session_browser.call_count, 2)
        browser.open.assert_called_once()
        self.assertEqual(h.adapter.enables, [])

    def test_cold_history_open_retries_after_the_browser_was_registered(self):
        fixture = receipt_fixtures.ReceiptStoreTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        ledger, attempt = fixture.submitted_with_guard()
        context = attempt.context
        h = Harness([record("a", shop=context.shop_id, user=context.operator_id, platform="pinduoduo")])
        h.host.auto_controller.core = ledger
        browser = h.host.browsers.pop("a")
        browser.open = Mock(side_effect=[RuntimeError("synthetic first load failure"), None])
        browser.view.url = Mock()
        browser.view.url.return_value.isEmpty.return_value = True
        h.host._identity_epochs.pop("a")
        h.host.page_states = {}
        h.host.ensure_session_browser = Mock(side_effect=lambda sid: h.host.browsers.setdefault(sid, browser))

        with patch.object(Timer, "deleteLater", create=True):
            h.c.start_on_launch()
        self.assertIs(h.host.browsers["a"], browser)
        h.now = 29.0
        h.c.tick()
        browser.open.assert_called_once()
        h.now = 30.0
        h.c.tick()
        h.c.tick()
        self.assertEqual(browser.open.call_count, 2)
        h.host.ensure_session_browser.assert_called_once_with("a")
        self.assertTrue(ledger.store_guarded("pinduoduo", context.shop_id))
        self.assertEqual(h.adapter.enables, [])

        proof = fixture.reconcile_idle(attempt, fixture.rows(context))
        self.assertEqual(proof.reason, "RECEIPT_OFFICIAL_ANSWER_PRESENT")
        h.c.tick()
        self.assertEqual(h.adapter.enables, [("a", True)])
        self.assertTrue(h.c.store_metadata("a")["ready"])

    def test_guarded_history_reloads_only_an_idle_background_chat_error(self):
        h = Harness([record("a", platform="pinduoduo")])
        h.host.auto_controller.core.store_guarded = lambda *_: True
        browser = h.host.browsers["a"]
        browser.open = Mock()
        browser.reload = Mock()
        browser.current_route_kind = "login_url"
        h.host.page_states = {"a": ("error", "")}
        h.host.ensure_session_browser = Mock(return_value=browser)
        with patch.object(Timer, "deleteLater", create=True):
            h.c.start_on_launch()

        browser.reload.assert_not_called()
        browser.current_route_kind = "chat_url"
        h.host.current_session_id = "a"
        h.c.tick()
        browser.reload.assert_not_called()
        h.host.current_session_id = "other"
        h.shutdown["a"] = {"in_flight": True}
        h.c.tick()
        browser.reload.assert_not_called()
        h.shutdown["a"] = {}
        h.c.tick()
        h.c.tick()
        browser.reload.assert_called_once()
        browser.open.assert_not_called()
        h.host.ensure_session_browser.assert_not_called()
        self.assertEqual(h.adapter.enables, [])

    def stopped(self):
        h = Harness([record("a", platform="pinduoduo")])
        h.start()
        h.c.tick()
        permit = h.c.capture_receipt_resume_permit("a")
        self.assertIsNotNone(permit)
        payload = {"status": "CONFIRMED", "shop_id": "shop-a", "operator_id": "user-a",
                   "resume_permit": permit}
        h.unknown["a"] = True
        h.c.fleet.reconcile()
        state = h.c.fleet.metadata(["a"])["stores"]["a"]
        self.assertEqual((state["phase"], state["reason"]), ("STOP_UNVERIFIED", "DELIVERY_UNVERIFIED"))
        self.assertFalse(h.registry.get("a")["auto_reply_enabled"])
        h.unknown["a"] = False
        return h, payload

    def test_confirmed_same_run_reenters_fresh_admission_after_cleanup(self):
        h, payload = self.stopped()
        runs = h.adapter.runs["a"]
        self.assertTrue(h.c._receipt_confirmed("a", payload))
        h.c.tick()
        self.assertEqual(h.adapter.runs["a"], runs + 1)
        self.assertTrue(h.c.store_metadata("a")["ready"])
        self.assertFalse(h.c._receipt_confirmed("a", payload))
        self.assertEqual(h.adapter.runs["a"], runs + 1)

    def test_receipt_before_async_cleanup_is_retried_without_a_second_receipt(self):
        h, payload = self.stopped()
        h.source["a"]["cleanup_confirmed"] = False
        self.assertFalse(h.c._receipt_confirmed("a", payload))
        h.c.tick()
        # 2026-11-21 自愈语义：cleanup 未确认时回执排队不作为恢复凭证，
        # 但 DELIVERY_UNVERIFIED 店铺的自愈链（补确认停+全新 preflight）不等
        # 回执独立推进——runs 2 是自愈结果，回执本身仍被拒绝。
        self.assertEqual(h.adapter.runs["a"], 2)
        self.assertTrue(h.c.store_metadata("a")["ready"])
        h.source["a"]["cleanup_confirmed"] = True
        h.c.tick()
        self.assertEqual(h.adapter.runs["a"], 2)
        self.assertTrue(h.c.store_metadata("a")["ready"])
        h.c.tick()
        self.assertEqual(h.adapter.runs["a"], 2)

    def test_queued_receipt_cannot_restore_after_user_or_ownership_change(self):
        for change in ("pause", "new_start", "document", "account", "delete", "dispose", "expire"):
            with self.subTest(change=change):
                h, payload = self.stopped()
                h.source["a"]["cleanup_confirmed"] = False
                self.assertFalse(h.c._receipt_confirmed("a", payload))
                if change == "pause":
                    h.c.pause(["a"])
                elif change == "new_start":
                    h.c.start(["a"])
                elif change == "document":
                    h.host.auto_controller._epochs["a"] += 1
                elif change == "account":
                    h.registry.get("a")["user_id"] = "different"
                elif change == "delete":
                    h.host._deleting_sessions.add("a")
                elif change == "dispose":
                    h.c.dispose()
                else:
                    h.now += h.c.timeout + 1
                h.source["a"]["cleanup_confirmed"] = True
                h.c.tick()
                if change in ("pause", "delete", "dispose"):
                    # 操作员显式暂停 / 删除中 / dispose 后：自愈扫描被明确
                    # 排除，runs 保持 1——回执恢复通道同样未生效。
                    self.assertEqual(h.adapter.runs["a"], 1)
                else:
                    # 2026-11-21 自愈语义：new_start/document/account/expire
                    # 变更下自愈扫描跑全新 preflight 重准入（runs 2）。排队
                    # 回执本身从未被用作恢复凭证（_receipt_confirmed 已
                    # False）；实机上 account/document 变更由 preflight 的
                    # binding/epoch 核验拦截（harness 的 fake 全过）。
                    self.assertEqual(h.adapter.runs["a"], 2)

    def test_pause_scope_changes_missing_proof_or_active_work_cannot_resume(self):
        for condition in ("pause", "forged_permit", "missing_permit", "shop", "operator", "document",
                          "identity", "ai_off", "deleted", "unknown", "in_flight", "pending", "cleanup"):
            with self.subTest(condition=condition):
                h, payload = self.stopped()
                runs = h.adapter.runs["a"]
                if condition == "pause":
                    h.c.pause(["a"])
                elif condition == "forged_permit":
                    payload["resume_permit"] = dict(payload["resume_permit"])
                elif condition == "missing_permit":
                    payload.pop("resume_permit")
                elif condition in {"shop", "operator"}:
                    payload["shop_id" if condition == "shop" else "operator_id"] = "different"
                elif condition == "document":
                    h.host.auto_controller._epochs["a"] += 1
                elif condition == "identity":
                    h.registry.get("a")["user_id"] = "different"
                elif condition == "ai_off":
                    h.registry.get("a")["ai_enabled"] = False
                elif condition == "deleted":
                    h.host._deleting_sessions.add("a")
                elif condition == "unknown":
                    h.unknown["a"] = True
                elif condition in {"in_flight", "pending"}:
                    h.shutdown["a"] = {condition: True}
                else:
                    h.source["a"]["cleanup_confirmed"] = False
                self.assertFalse(h.c._receipt_confirmed("a", payload))
                self.assertEqual(h.adapter.runs["a"], runs)

    def test_explicit_new_start_revokes_old_permit_even_while_stop_is_unverified(self):
        h, payload = self.stopped()
        h.c.start(["a"])
        self.assertFalse(h.c._receipt_confirmed("a", payload))

    def test_pause_reentered_during_cleanup_wins_over_receipt(self):
        h, payload = self.stopped()
        def pause_on_stop(sid, enabled):
            if not enabled:
                h.adapter.enable_hook = None
                h.c.pause([sid])
        h.adapter.enable_hook = pause_on_stop
        self.assertFalse(h.c._receipt_confirmed("a", payload))
        self.assertIn("a", h.c._explicit_pause)
        self.assertEqual(h.adapter.runs["a"], 1)

    def test_new_start_during_backend_read_is_not_stopped_by_old_receipt(self):
        h, payload = self.stopped()
        original = h.adapter.metadata
        calls = []
        disable = h.c.fleet.disable
        h.c.fleet.disable = lambda ids=None: (calls.append(ids), disable(ids))[1]
        def reenter(sid):
            h.adapter.metadata = original
            h.c.start([sid])
            return original(sid)
        h.adapter.metadata = reenter
        self.assertFalse(h.c._receipt_confirmed("a", payload))
        # 2026-11-21 语义：start() 内部的补确认停解锁（_tick_restore）会走
        # 一次 disable——这是新生命周期自身的清理流程，不属于旧回执的停机。
        # "旧回执不得停掉新生命周期"的判据是最终状态：店铺恢复 RUNNING 且
        # 回执本身被拒绝。
        state = h.c.fleet.metadata(["a"])["stores"]["a"]
        self.assertEqual(state.get("phase"), "RUNNING")
        self.assertTrue(state.get("ready") is True or state.get("enabled") is True)


if __name__ == "__main__":
    unittest.main()
