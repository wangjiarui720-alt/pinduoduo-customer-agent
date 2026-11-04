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
        self.assertEqual(h.adapter.runs["a"], 1)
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
                self.assertEqual(h.adapter.runs["a"], 1)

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
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
