"""Probe protocol tests with synthetic pages only; never contacts a platform."""
import copy
import gc
import unittest
import weakref
from types import SimpleNamespace
from tests import test_pdd_shop_avatar_controller as fixture
from ui.douyin_avatar_probe import DouyinAvatarProbe

URL = 'https://im.jinritemai.com/pc_seller_v2/main/workspace'


class DouyinProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.PddAvatarControllerTests.setUpClass()

    def setUp(self):
        self.f = fixture.PddAvatarControllerTests('test_verified_result_only_once')
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        registry = self.f.host.registry
        record = registry.create('douyin')
        self.sid = record['session_id']
        registry.bind_verified_identity(self.sid, {'success': True, 'platform': 'douyin',
                                                    'shop_id': 'shop-A', 'user_id': 'operator-A'})
        self.profile = fixture.FakeProfile(record['profile_dir'])
        self.page = fixture.FakePage(self.profile); self.page.current_url = URL
        self.browser = SimpleNamespace(_disposed=False, session=copy.deepcopy(registry.get(self.sid)),
            profile=self.profile, current_route_kind='chat_url',
            view=SimpleNamespace(page=lambda: self.page, url=lambda: self.page.url()))
        self.f.host.browsers = {self.sid: self.browser}
        self.f.host._identity_epochs = {self.sid: 4}
        self.f.host.account_states = {self.sid: 'verified'}
        self.f.host.page_states = {self.sid: ('ready', '')}
        self.probe = DouyinAvatarProbe(self.f.host, poll_ms=10, timeout_ms=1000, clock=lambda: self.f.now[0])
        self.addCleanup(self.probe.dispose)
        self.results = []
        self.statuses = []
        self.probe.completed.connect(self.results.append)
        self.probe.status.connect(self.statuses.append)

    def begin(self):
        self.assertTrue(self.probe.probe(self.sid, self.browser))
        self.page.reply('STARTED', 'DY_AVATAR_REQUEST_STARTED')
        self.probe._poll(self.probe._pending[self.sid])

    def test_early_watchdog_does_not_read_before_start_callback(self):
        self.assertTrue(self.probe.probe(self.sid, self.browser))
        item = self.probe._pending[self.sid]
        self.f.now[0] = item.deadline - 0.01
        item.timer.stop()
        self.probe._poll(item)
        self.assertTrue(item.timer.isActive())
        self.assertEqual(self.page.calls, ["start"])

        self.f.now[0] = item.deadline
        self.probe._poll(item)
        self.assertNotIn(self.sid, self.probe._pending)
        self.assertTrue(self.probe._attempted[self.sid]["retryable"])
        self.assertEqual(self.statuses, ['start_callback_deadline'])

    def test_early_watchdog_rearms_while_read_is_in_flight(self):
        self.begin()
        item = self.probe._pending[self.sid]
        self.f.now[0] = item.deadline - 0.01
        item.timer.stop()  # A single-shot timer is inactive when its slot runs.
        self.probe._poll(item)
        self.assertTrue(item.timer.isActive())
        self.assertEqual(self.page.calls.count("read"), 1)

        self.f.now[0] = item.deadline
        self.probe._poll(item)
        self.assertNotIn(self.sid, self.probe._pending)
        self.assertTrue(self.probe._attempted[self.sid]["retryable"])

    def test_only_fixed_category_emitted(self):
        self.begin(); self.page.reply('READY', 'DY_AVATAR_OFFICIAL_VERIFIED', classification='HTTPS_BYTEIMG')
        self.assertEqual(self.results, ['HTTPS_BYTEIMG'])
        self.assertEqual(self.statuses, ['started'])
        self.assertFalse(self.probe.probe(self.sid, self.browser))

    def test_capacity_defers_first_attempt_without_using_retry_budget(self):
        self.probe._pending.update(one=object(), two=object())
        try:
            self.assertFalse(self.probe.probe(self.sid, self.browser))
            self.assertEqual(self.page.calls, [])
            self.assertNotIn(self.sid, self.probe._attempted)
        finally:
            self.probe._pending.clear()
        self.begin()
        self.assertEqual(self.page.calls, ['start', 'read'])

    def test_distinguishes_platform_timeout_from_probe_deadline(self):
        self.begin()
        self.page.reply('BLOCKED', 'DY_AVATAR_REQUEST_TIMEOUT')
        self.assertEqual(self.statuses, ['started', 'request_timeout'])

        self.f.now[0] += 30
        self.begin()
        item = self.probe._pending[self.sid]
        self.f.now[0] = item.deadline
        self.probe._poll(item)
        self.assertEqual(self.statuses[-2:], ['started', 'read_callback_deadline'])

    def test_extra_payload_and_unknown_category_are_discarded(self):
        self.begin(); self.page.reply('READY', 'DY_AVATAR_OFFICIAL_VERIFIED', classification='HTTPS_OTHER', logo_url='private')
        self.assertEqual(self.results, [])
        self.f.host._identity_epochs[self.sid] += 1
        self.begin(); self.page.reply('READY', 'DY_AVATAR_OFFICIAL_VERIFIED', classification='private')
        self.assertEqual(self.results, [])

    def test_late_result_after_identity_change_is_discarded(self):
        self.begin(); self.f.host._identity_epochs[self.sid] += 1
        self.page.reply('READY', 'DY_AVATAR_OFFICIAL_VERIFIED', classification='EMPTY')
        self.assertEqual(self.results, [])

    def test_transient_retry_is_bounded_and_delayed(self):
        self.begin(); self.page.reply('BLOCKED', 'DY_AVATAR_REQUEST_FAILED')
        self.assertEqual(self.statuses, ['started', 'request_failed'])
        self.assertFalse(self.probe.probe(self.sid, self.browser))
        self.f.now[0] += 31
        self.begin(); self.page.reply('BLOCKED', 'DY_AVATAR_REQUEST_FAILED')
        self.f.now[0] += 31
        self.assertFalse(self.probe.probe(self.sid, self.browser))

    def test_route_mismatch_prevents_probe(self):
        self.page.current_url = 'https://im.jinritemai.com/not-workspace'
        self.assertFalse(self.probe.probe(self.sid, self.browser))
        self.assertEqual(self.page.calls, [])

    def test_bad_profile_and_unverified_account_cannot_start(self):
        self.profile.path += '-other'
        self.assertFalse(self.probe.probe(self.sid, self.browser))
        self.profile.path = self.f.host.registry.get(self.sid)['profile_dir']
        self.f.host.account_states[self.sid] = 'unverified'
        self.assertFalse(self.probe.probe(self.sid, self.browser))
        self.assertEqual(self.page.calls, [])

    def test_cancel_drops_late_reply_and_releases_lookup(self):
        self.begin()
        callback = self.page.callbacks[0][2]
        ref = weakref.ref(self.probe._pending[self.sid])
        self.probe.cancel(self.sid)
        gc.collect()
        self.assertIsNone(ref())
        callback({'schema_version': 1, 'nonce': 'late', 'document_epoch': '42',
                  'status': 'READY', 'reason': 'DY_AVATAR_OFFICIAL_VERIFIED',
                  'classification': 'EMPTY'})
        self.assertEqual(self.results, [])
