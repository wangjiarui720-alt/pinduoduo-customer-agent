import unittest
from unittest.mock import patch

from core.message_watchdog import inspect_accounts


class MessageWatchdogTests(unittest.TestCase):
    def test_aggregates_health_without_sending(self):
        def health(shop_id, user_id):
            return {"shop_id": shop_id, "user_id": user_id,
                    "status": "CRITICAL" if shop_id == "bad" else "HEALTHY"}

        with patch("core.message_watchdog.get_shop_health", side_effect=health):
            result = inspect_accounts([
                {"shop_id": "ok", "user_id": "u1"},
                {"shop_id": "bad", "user_id": "u2"},
                {"shop_id": "", "user_id": "u3"},
            ])
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["counts"]["LOCAL_HEALTHY"], 1)
        self.assertEqual(result["counts"]["CRITICAL"], 1)
        self.assertEqual(result["critical_shops"], ["bad"])
        self.assertEqual(len(result["errors"]), 1)

    def test_one_shop_failure_does_not_stop_scan(self):
        def health(shop_id, _user_id):
            if shop_id == "bad":
                raise RuntimeError("db unavailable")
            return {"shop_id": shop_id, "status": "HEALTHY"}

        with patch("core.message_watchdog.get_shop_health", side_effect=health):
            result = inspect_accounts([{"shop_id": "bad"}, {"shop_id": "ok"}])
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["snapshots"][0]["shop_id"], "ok")
        self.assertEqual(result["counts"]["LOCAL_HEALTHY"], 1)
        self.assertEqual(len(result["errors"]), 1)

    def test_quiet_mode_keeps_health_calculation_without_detail_logs(self):
        with patch("core.message_watchdog.get_shop_health", return_value={
            "shop_id": "ok", "status": "LOCAL_HEALTHY", "metrics": {}
        }), patch("core.message_watchdog.logger.info") as info:
            result = inspect_accounts(
                [{"shop_id": "ok", "user_id": "u1"}],
                log_details=False,
                log_snapshot=False,
            )
        self.assertEqual(result["counts"]["LOCAL_HEALTHY"], 1)
        info.assert_not_called()


if __name__ == "__main__":
    unittest.main()
