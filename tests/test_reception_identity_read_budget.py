"""Production account reads wait for bounded IPC, without extending send leases."""
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
import unittest

from ui.native_reception import NativeReceptionUI
from ui.reception_auto_reply import OwnedPageTransport
from tests import test_reception_identity_timeout as timeout_tests


class AccountReadBudgetTests(unittest.TestCase):
    def setUp(self):
        self.case = timeout_tests.IdentityTimeoutTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.host, self.page = self.case.host, self.case.page
        self.transport = OwnedPageTransport()
        self.transport._sdk_preflight_read_timeout = 30.0
        self.host.auto_controller = NS(transport=self.transport)
        self.owner_type = patch('PyQt6.QtWebEngineCore.QWebEnginePage', NS)
        self.owner_type.start()
        self.addCleanup(self.owner_type.stop)
        self.script_runner = self.case.enter.target.run_owned_page_script

    def probe(self):
        NativeReceptionUI._probe_account_identity(self.host, 'a', self.case.browser)

    def test_formal_read_uses_same_budget_for_page_hold_timer_and_callback(self):
        with patch('ui.native_reception.QTimer.singleShot') as timer:
            self.probe()
        self.script_runner.assert_called_once()
        self.assertEqual(self.script_runner.call_args.kwargs['timeout_ms'], 30000)
        self.assertEqual(timer.call_args.args[0], 30000)
        self.case.now += 12
        self.case.callbacks[-1]({})
        self.host.fleet.identity_probe_verified.assert_called_once_with('a')
        self.assertNotIn('a', self.host._identity_fail_streak)
        self.assertFalse(self.host.auto_controller.__dict__.get('enabled', False))

    def test_late_callback_still_rejected_at_new_deadline(self):
        self.probe()
        self.case.now += 30
        self.case.callbacks[-1]({})
        self.host.fleet.identity_probe_verified.assert_not_called()
        self.assertEqual(self.host._identity_fail_streak['a'], 1)

    def test_epoch_change_rejects_delayed_valid_account(self):
        self.probe()
        self.case.now += 12
        self.host._identity_epochs['a'] += 1
        self.case.callbacks[-1]({})
        self.host.fleet.identity_probe_verified.assert_not_called()

    def test_binding_change_rejects_delayed_valid_account(self):
        self.probe()
        self.case.now += 12
        self.case.record['user_id'] = 'different-operator'
        self.case.callbacks[-1]({})
        self.host.fleet.identity_probe_verified.assert_not_called()
        self.assertEqual(self.host.account_states['a'], 'unverified')

    def test_newer_probe_token_is_not_consumed_by_old_callback(self):
        self.probe()
        callback = self.case.callbacks[-1]
        newer = object()
        self.host._identity_pending['a'] = newer
        self.case.now += 12
        callback({})
        self.assertIs(self.host._identity_pending['a'], newer)
        self.host.fleet.identity_probe_verified.assert_not_called()

    def test_strict_pilot_keeps_original_eight_second_budget(self):
        self.host._pilot_guard_sid = 'a'
        self.host._pilot_guard_token = object()
        self.probe()
        self.assertEqual(self.script_runner.call_args.kwargs['timeout_ms'], 8000)
        self.case.now += 9
        self.case.callbacks[-1]({})
        self.host.fleet.identity_probe_verified.assert_not_called()
        self.assertEqual(self.host.account_states['a'], 'unverified')

    def test_custom_transport_keeps_original_budget(self):
        for transport in (NS(), OwnedPageTransport()):
            with self.subTest(transport=type(transport).__name__):
                self.host.auto_controller.transport = transport
                self.probe()
                self.assertEqual(self.script_runner.call_args.kwargs['timeout_ms'], 8000)
                self.case.callbacks[-1]({})

    def test_pdd_formal_read_uses_bounded_budget_too(self):
        self.case.record['platform'] = 'pinduoduo'
        self.probe()
        self.assertEqual(self.script_runner.call_args.kwargs['timeout_ms'], 30000)

    def test_non_webengine_page_keeps_original_budget(self):
        self.case.page = object()
        self.probe()
        self.assertEqual(self.script_runner.call_args.kwargs['timeout_ms'], 8000)

    def test_transport_subclass_and_other_platform_keep_original_budget(self):
        class CustomTransport(OwnedPageTransport):
            pass

        custom = CustomTransport()
        custom._sdk_preflight_read_timeout = 30.0
        self.host.auto_controller.transport = custom
        self.probe()
        self.assertEqual(self.script_runner.call_args.kwargs['timeout_ms'], 8000)
        self.case.callbacks[-1]({})
        self.host.auto_controller.transport = self.transport
        self.case.record['platform'] = 'kuaishou'
        self.probe()
        self.assertEqual(self.script_runner.call_args.kwargs['timeout_ms'], 8000)


if __name__ == '__main__':
    unittest.main()
