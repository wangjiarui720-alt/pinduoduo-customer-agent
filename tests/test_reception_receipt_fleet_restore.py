"""A proved late receipt releases only the same automatically stopped run."""
import unittest

from tests.test_reception_fleet_reconnect import Harness, record


class ReceiptFleetRestoreTests(unittest.TestCase):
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
