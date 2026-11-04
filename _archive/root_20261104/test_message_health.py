import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from core.connection_status import ConnectionState, ConnectionStatusManager
from core.message_health import get_shop_health


class _Manager:
    def __init__(self, state):
        self.state = state

    def get_status(self, shop_id, user_id):
        return SimpleNamespace(state=self.state)


class _EmptyManager:
    def get_status(self, shop_id, user_id):
        return None


class _MetricManager:
    def __init__(self, status):
        self.status = status

    def get_status(self, shop_id, user_id):
        return self.status


class _Container:
    def __init__(self, manager):
        self.manager = manager

    def get(self, _service):
        return self.manager


class MessageHealthTests(unittest.TestCase):
    def test_connected_empty_inbox_is_healthy(self):
        inbox = {"unknown_send_result": 0, "failed": 0, "processing": 0, "retry": 0, "received": 0}
        with patch("core.di_container.container", _Container(_Manager(ConnectionState.CONNECTED))), \
                patch("core.message_health.message_inbox_service") as service:
            service.health_snapshot.return_value = inbox
            result = get_shop_health("shop-1", "user-1")
        self.assertEqual(result["status"], "LOCAL_HEALTHY")
        self.assertEqual(result["legacy_status"], "HEALTHY")

    def test_processing_is_degraded(self):
        inbox = {"unknown_send_result": 0, "failed": 0, "processing": 1, "retry": 0, "received": 0}
        with patch("core.di_container.container", _Container(_Manager(ConnectionState.CONNECTED))), \
                patch("core.message_health.message_inbox_service") as service:
            service.health_snapshot.return_value = inbox
            result = get_shop_health("shop-1", "user-1")
        self.assertEqual(result["status"], "DEGRADED")

    def test_unknown_send_result_is_critical(self):
        inbox = {"unknown_send_result": 1, "failed": 0, "processing": 0, "retry": 0, "received": 0}
        with patch("core.di_container.container", _Container(_Manager(ConnectionState.CONNECTED))), \
                patch("core.message_health.message_inbox_service") as service:
            service.health_snapshot.return_value = inbox
            result = get_shop_health("shop-1", "user-1")
        self.assertEqual(result["status"], "CRITICAL")

    def test_disconnected_is_critical_even_with_empty_inbox(self):
        inbox = {"unknown_send_result": 0, "failed": 0, "processing": 0, "retry": 0, "received": 0}
        with patch("core.di_container.container", _Container(_Manager(ConnectionState.DISCONNECTED))), \
                patch("core.message_health.message_inbox_service") as service:
            service.health_snapshot.return_value = inbox
            result = get_shop_health("shop-1", "user-1")
        self.assertEqual(result["status"], "CRITICAL")

    def test_missing_connection_is_recovering(self):
        inbox = {"unknown_send_result": 0, "failed": 0, "processing": 0, "retry": 0, "received": 0}
        with patch("core.di_container.container", _Container(_EmptyManager())), \
                patch("core.message_health.message_inbox_service") as service:
            service.health_snapshot.return_value = inbox
            result = get_shop_health("shop-1", "user-1")
        self.assertEqual(result["status"], "RECOVERING")
        self.assertFalse(result["metrics"]["ws_connected"])

    def test_persisted_offline_account_is_critical_after_restart(self):
        """A restart must not turn an explicitly offline account into RECOVERING."""
        inbox = {"unknown_send_result": 0, "failed": 0, "processing": 0, "retry": 0, "received": 0}
        with patch("core.di_container.container", _Container(_EmptyManager())), \
                patch("core.message_health.message_inbox_service") as service, \
                patch("core.message_health.db_manager") as db:
            service.health_snapshot.return_value = inbox
            db.get_accounts_by_shop.return_value = [{"user_id": "user-1", "status": 3}]
            result = get_shop_health("shop-1", "user-1")
        self.assertEqual(result["status"], "CRITICAL")
        self.assertEqual(result["account_status"], 3)
        self.assertIn("ACCOUNT_OFFLINE", result["degraded_reasons"])
        self.assertEqual(result["platform_sync_status"], "UNKNOWN")

    def test_metrics_include_live_connection_and_inbox_timestamps(self):
        ws_seen = datetime(2026, 10, 8, 10, 0, 1)
        inbox_seen = datetime(2026, 10, 8, 10, 0, 2)
        processed = datetime(2026, 10, 8, 10, 0, 3)
        replied = datetime(2026, 10, 8, 10, 0, 4)
        status = SimpleNamespace(
            state=ConnectionState.CONNECTED,
            last_ws_message_at=ws_seen,
            ws_frame_count=17,
            reconnect_count=2,
        )
        inbox = {
            "unknown_send_result": 0, "failed": 0, "processing": 0,
            "retry": 0, "received": 0, "sent_unverified": 1,
            "verified": 3, "last_inbox_message_at": inbox_seen,
            "last_processed_at": processed, "last_reply_at": replied,
            "last_platform_sync_at": None, "platform_sync_status": "UNKNOWN",
            "platform_unanswered_count": None,
            "recovered_message_count": 4,
        }
        with patch("core.di_container.container", _Container(_MetricManager(status))), \
                patch("core.message_health.message_inbox_service") as service:
            service.health_snapshot.return_value = inbox
            result = get_shop_health("shop-1", "user-1")
        metrics = result["metrics"]
        self.assertEqual(metrics["last_ws_message_at"], ws_seen)
        self.assertEqual(metrics["last_inbox_message_at"], inbox_seen)
        self.assertEqual(metrics["last_processed_at"], processed)
        self.assertEqual(metrics["last_reply_at"], replied)
        self.assertEqual(metrics["recovered_message_count"], 4)
        self.assertEqual(metrics["sent_unverified_count"], 1)
        self.assertEqual(metrics["verified_count"], 3)
        self.assertEqual(metrics["titan_reconnect_count"], 0)
        self.assertIsNone(metrics["titan_last_retry_at"])


class ConnectionStatusMetricsTests(unittest.TestCase):
    def test_record_ws_message_tracks_timestamp_and_frame_count(self):
        manager = ConnectionStatusManager()
        manager.update_status("shop-1", "user-1", "demo", ConnectionState.CONNECTED)
        manager.record_ws_message("shop-1", "user-1")
        manager.record_ws_message("shop-1", "user-1")
        status = manager.get_status("shop-1", "user-1")
        self.assertIsNotNone(status.last_ws_message_at)
        self.assertEqual(status.ws_frame_count, 2)

    def test_record_titan_retry_tracks_schedule_without_changing_primary_state(self):
        manager = ConnectionStatusManager()
        manager.update_status("shop-2", "user-2", "demo", ConnectionState.CONNECTED)
        manager.record_titan_retry("shop-2", "user-2", 60.0)
        manager.record_titan_retry("shop-2", "user-2", 120.0)
        status = manager.get_status("shop-2", "user-2")
        self.assertEqual(status.state, ConnectionState.CONNECTED)
        self.assertEqual(status.titan_reconnect_count, 2)
        self.assertEqual(status.titan_next_retry_delay, 120.0)
        self.assertIsNotNone(status.titan_last_retry_at)


if __name__ == "__main__":
    unittest.main()
