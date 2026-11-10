"""Synthetic pending-stop audit; no production database or live page."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from tests import test_reception_store_runtime as fixtures
from tests import test_reception_fleet_ui as ui_fixtures
from ui.reception_fleet import ReceptionFleetCoordinator


class StopPendingCleanupAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ReceptionStoreRuntimeTests.setUpClass()

    def setUp(self):
        self.f = fixtures.ReceptionStoreRuntimeTests('test_recheck_records_fixed_failure_without_exception_payload')
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        guard = patch('ui.reception_store_runtime.store_enable_guard_reason', return_value=None)
        guard.start()
        self.addCleanup(guard.stop)

    def subject(self, adapter):
        host = SimpleNamespace(registry=SimpleNamespace(get=lambda sid: {'platform': 'douyin'}))
        return SimpleNamespace(host=host, adapters={'douyin': adapter},
            _blocked={self.f.sid: 'STOP_UNVERIFIED'})

    def test_real_runtime_cleanup_failure_must_remain_blocked(self):
        f = self.f
        self.assertTrue(f.runtime.enable(f.sid, True)['ready'])
        f.source.stop_raises = True
        self.assertFalse(f.runtime.enable(f.sid, False)['cleanup_ok'])
        calls_before = len(f.source.stopped)
        adapter = SimpleNamespace(set_enabled=lambda sid, enabled: f.runtime.enable(sid, enabled),
                                  stop_runtime=lambda sid: f.runtime.enable(sid, False),
                                  metadata=lambda sid: f.runtime.metadata(sid))
        subject = self.subject(adapter)
        ReceptionFleetCoordinator._stop_pending(subject, f.sid)
        self.assertEqual(subject._blocked.get(f.sid), 'STOP_UNVERIFIED')
        self.assertEqual(len(f.source.stopped), calls_before)
        self.assertFalse(f.runtime.metadata(f.sid)['cleanup_ok'])
        self.assertEqual(f.fixture.transport.sends, [])

    def test_legacy_absent_cleanup_key_is_still_accepted(self):
        adapter = SimpleNamespace(set_enabled=lambda sid, enabled: None,
                                  stop_runtime=lambda sid: None,
                                  metadata=lambda sid: {'enabled': False})
        subject = self.subject(adapter)
        ReceptionFleetCoordinator._stop_pending(subject, self.f.sid)
        self.assertNotIn(self.f.sid, subject._blocked)

    def test_user_pause_during_preflight_surfaces_failed_cleanup(self):
        f = self.f
        self.assertTrue(f.runtime.enable(f.sid, True)['ready'])
        f.source.stop_raises = True
        self.assertFalse(f.runtime.enable(f.sid, False)['cleanup_ok'])
        before = len(f.source.stopped)
        record = ui_fixtures.coordinator_record(f.sid)
        coordinator = ui_fixtures.PureCoordinatorHarness({f.sid: record})
        coordinator.adapters['douyin'] = SimpleNamespace(
            set_enabled=lambda sid, enabled: f.runtime.enable(sid, enabled),
            stop_runtime=lambda sid: f.runtime.enable(sid, False),
            metadata=lambda sid: f.runtime.metadata(sid))
        coordinator._pending[f.sid] = 0.0
        coordinator.pause([f.sid])
        self.assertEqual(coordinator.store_metadata(f.sid)['phase'], 'STOP_UNVERIFIED')
        self.assertEqual(len(f.source.stopped), before)
        self.assertFalse(coordinator.store_metadata(f.sid)['enabled'])
        self.assertEqual(f.fixture.transport.sends, [])

    def test_explicit_successful_cleanup_is_accepted(self):
        adapter = SimpleNamespace(set_enabled=lambda sid, enabled: None,
                                  stop_runtime=lambda sid: None,
                                  metadata=lambda sid: {'enabled': False, 'cleanup_ok': True})
        subject = self.subject(adapter)
        ReceptionFleetCoordinator._stop_pending(subject, self.f.sid)
        self.assertNotIn(self.f.sid, subject._blocked)

    def test_nonboolean_cleanup_value_must_not_prove_stop(self):
        for value in (None, 0, 1, 'False'):
            with self.subTest(cleanup=value):
                adapter = SimpleNamespace(set_enabled=lambda sid, enabled: None,
                    stop_runtime=lambda sid: None,
                    metadata=lambda sid: {'enabled': False, 'cleanup_ok': value})
                subject = self.subject(adapter)
                ReceptionFleetCoordinator._stop_pending(subject, self.f.sid)
                self.assertEqual(subject._blocked.get(self.f.sid), 'STOP_UNVERIFIED')

if __name__ == '__main__':
    unittest.main(verbosity=2)
