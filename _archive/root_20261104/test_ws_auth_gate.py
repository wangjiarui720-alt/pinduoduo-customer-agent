import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from core.connection_status import ConnectionState
from Channel.pinduoduo.core.pdd_lifecycle import LifecycleMixin, parse_ws_auth_result


class WebSocketAuthGateTests(unittest.TestCase):
    def test_auth_success_is_explicit(self):
        frame = '{"response":"auth","auth":{"result":"ok","status":1}}'
        self.assertIs(parse_ws_auth_result(frame), True)

    def test_auth_failure_is_not_online(self):
        frame = '{"response":"auth","auth":{"result":"fail"}}'
        self.assertIs(parse_ws_auth_result(frame), False)

    def test_business_or_binary_frame_is_not_auth(self):
        self.assertIsNone(parse_ws_auth_result('{"response":"push"}'))
        self.assertIsNone(parse_ws_auth_result(b"\x1f\x8b\x08"))

    def test_missing_token_never_reports_connection_success(self):
        owner = SimpleNamespace(
            status_manager=Mock(),
            logger=Mock(),
            _mark_account_auth_expired=Mock(),
        )
        success = Mock()
        failure = Mock()
        token_client = Mock()
        token_client.get_token.return_value = None
        with patch("Channel.pinduoduo.core.pdd_lifecycle.GetToken", return_value=token_client):
            asyncio.run(LifecycleMixin.init(owner, "shop", "user", "店铺", success, failure))
        success.assert_not_called()
        failure.assert_called_once()
        self.assertIn("AUTH_EXPIRED", failure.call_args.args[0])
        self.assertEqual(
            owner.status_manager.update_status.call_args.args[3],
            ConnectionState.ERROR,
        )
        owner._mark_account_auth_expired.assert_called_once_with("shop", "user", "店铺")

    def test_auth_expiry_persists_account_offline(self):
        owner = SimpleNamespace(channel_name="pinduoduo", logger=Mock())
        db_mock = Mock()
        db_mock.update_account_status.return_value = True
        with patch("Channel.pinduoduo.core.pdd_lifecycle.db_manager", db_mock):
            LifecycleMixin._mark_account_auth_expired(owner, "shop", "user", "店铺")
        update_status = db_mock.update_account_status
        update_status.assert_called_once_with("pinduoduo", "shop", "user", 3)


if __name__ == "__main__":
    unittest.main()
