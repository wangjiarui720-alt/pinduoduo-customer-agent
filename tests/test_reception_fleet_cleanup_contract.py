"""Unverified backend cleanup must not be presented as a confirmed stop."""
import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from core.reception_fleet import ReceptionFleet
from tests import test_reception_fleet as fleet_fixture
from tests import test_reception_capacity_diagnostics as runtime_fixture
from core.reception_store_dispatch import StoreDispatchScheduler


class FleetCleanupContractTests(unittest.TestCase):
    def make_fleet(self, cleanup_marker):
        rows = {'sid': fleet_fixture.record('sid')}
        adapter = fleet_fixture.Adapter(rows)
        original_metadata = adapter.metadata
        def metadata(sid):
            state = original_metadata(sid)
            if cleanup_marker != 'absent':
                state['cleanup_ok'] = cleanup_marker
            return state
        adapter.metadata = metadata
        fleet = ReceptionFleet(fleet_fixture.Registry(rows), {'douyin': adapter})
        self.assertTrue(fleet.enable(['sid'])['stores']['sid']['enabled'])
        return fleet, adapter

    def test_explicit_cleanup_result_must_be_strictly_true(self):
        for marker in (False, None, 0, 1, 'true'):
            with self.subTest(marker=marker):
                fleet, adapter = self.make_fleet(marker)
                state = fleet.disable(['sid'])['stores']['sid']
                self.assertEqual(state['phase'], 'STOP_UNVERIFIED')
                self.assertFalse(state['cleanup_ok'])
                starts = adapter.calls.count(('sid', True))
                self.assertEqual(fleet.enable(['sid'])['stores']['sid']['phase'], 'STOP_UNVERIFIED')
                self.assertEqual(adapter.calls.count(('sid', True)), starts)

    def test_true_and_missing_field_remain_compatible(self):
        for marker in (True, 'absent'):
            with self.subTest(marker=marker):
                fleet, _ = self.make_fleet(marker)
                state = fleet.disable(['sid'])['stores']['sid']
                self.assertNotEqual(state['phase'], 'STOP_UNVERIFIED')
                self.assertTrue(state['cleanup_ok'])


class RuntimeCleanupIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runtime_fixture.DiagnosticTests.setUpClass()

    def test_synchronous_source_stop_error_is_not_confirmed(self):
        case = runtime_fixture.DiagnosticTests('test_scheduler_limit_surfaces_without_releasing_shop')
        case.setUp()
        self.addCleanup(case.doCleanups)
        f = case.f
        f.scheduler = StoreDispatchScheduler(clock=lambda: f.fixture.now, max_records=2)
        f.runtime.scheduler = f.scheduler
        fleet = case.fleet(f.sid)
        self.assertTrue(fleet.enable([f.sid])['stores'][f.sid]['enabled'])
        f.source.stop_raises = True
        f.source.emit_event(f.sid, f.source.started[-1][1], name='synthetic-new')
        self.assertFalse(f.runtime.metadata(f.sid)['cleanup_ok'])
        state = fleet.reconcile()['stores'][f.sid]
        self.assertEqual(state['phase'], 'STOP_UNVERIFIED')
        self.assertFalse(state['cleanup_ok'])
        self.assertFalse(state['enabled'])


if __name__ == '__main__':
    unittest.main()
