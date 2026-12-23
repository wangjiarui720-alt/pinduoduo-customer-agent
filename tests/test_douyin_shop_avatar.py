"""Synthetic URL extraction and lifecycle tests; no real accounts or requests."""
import unittest
from tests import test_douyin_avatar_probe as fixture
from ui.douyin_shop_avatar import DouyinShopAvatarController, valid_douyin_logo_url


class DouyinShopAvatarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.DouyinProbeTests.setUpClass()

    def setUp(self):
        self.f = fixture.DouyinProbeTests('test_only_fixed_category_emitted')
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.controller = DouyinShopAvatarController(self.f.f.host, poll_ms=10, timeout_ms=1000,
                                                     clock=lambda: self.f.f.now[0])
        self.addCleanup(self.controller.dispose)
        self.results = []
        self.controller.completed.connect(lambda *args: self.results.append(args))

    def begin(self):
        self.assertTrue(self.controller.probe(self.f.sid, self.f.browser))
        self.f.page.reply('STARTED', 'DY_AVATAR_REQUEST_STARTED')
        self.controller._poll(self.controller._pending[self.f.sid])

    def test_bound_verified_url(self):
        self.begin()
        url = 'https://img.ecombdimg.com/fixture.png'
        self.f.page.reply('READY', 'DY_AVATAR_OFFICIAL_VERIFIED', logo_url=url)
        self.assertEqual(self.results, [(self.f.sid, 'shop-A', 'operator-A', 4, url)])

    def test_production_browser_callback_budget_constructs_douyin_controller(self):
        from ui.native_reception import _PRODUCTION_ACCOUNT_PROBE_TIMEOUT_MS
        from ui.pdd_shop_avatar import PddShopAvatarController

        timeout = _PRODUCTION_ACCOUNT_PROBE_TIMEOUT_MS
        controller = DouyinShopAvatarController(self.f.f.host, timeout_ms=timeout)
        self.addCleanup(controller.dispose)
        self.assertEqual(controller.timeout_ms, timeout)
        with self.assertRaisesRegex(ValueError, "invalid_avatar_lookup_timing"):
            PddShopAvatarController(self.f.f.host, timeout_ms=timeout)

    def test_late_verified_url_still_allows_retry(self):
        statuses = []
        self.controller.status.connect(statuses.append)
        self.begin()
        item = self.controller._pending[self.f.sid]
        self.f.f.now[0] = item.deadline
        self.f.page.reply('READY', 'DY_AVATAR_OFFICIAL_VERIFIED',
                          logo_url='https://ecombdimg.com/late.png')
        self.assertEqual(self.results, [])
        self.assertEqual(statuses[-1], 'read_callback_deadline')
        self.f.f.now[0] += 30
        self.begin()
        self.f.page.reply('READY', 'DY_AVATAR_OFFICIAL_VERIFIED',
                          logo_url='https://ecombdimg.com/retry.png')
        self.assertEqual(len(self.results), 1)

    def test_production_retries_expired_budget_after_cooldown(self):
        self.begin()
        self.f.page.reply('BLOCKED', 'DY_AVATAR_REQUEST_TIMEOUT')
        self.f.f.now[0] += 31
        self.begin()
        self.f.page.reply('BLOCKED', 'DY_AVATAR_REQUEST_TIMEOUT')

        self.f.f.now[0] += 599
        self.assertFalse(self.controller.probe(self.f.sid, self.f.browser))
        self.f.f.now[0] += 1
        self.begin()
        url = 'https://img.ecombdimg.com/recovered.png'
        self.f.page.reply('READY', 'DY_AVATAR_OFFICIAL_VERIFIED', logo_url=url)
        self.assertEqual(self.results, [(self.f.sid, 'shop-A', 'operator-A', 4, url)])

    def test_rejects_other_hosts_and_extra_fields(self):
        self.begin()
        self.f.page.reply('READY', 'DY_AVATAR_OFFICIAL_VERIFIED', logo_url='https://example.invalid/img')
        self.assertEqual(self.results, [])
        self.f.f.host._identity_epochs[self.f.sid] += 1
        self.begin()
        self.f.page.reply('READY', 'DY_AVATAR_OFFICIAL_VERIFIED',
                          logo_url='https://ecombdimg.com/img', unexpected='private')
        self.assertEqual(self.results, [])

    def test_identity_change_or_cancel_discards_result(self):
        self.begin()
        self.f.f.host._identity_epochs[self.f.sid] += 1
        self.f.page.reply('READY', 'DY_AVATAR_OFFICIAL_VERIFIED', logo_url='https://ecombdimg.com/img')
        self.assertEqual(self.results, [])
        self.begin()
        self.controller.cancel(self.f.sid)
        self.f.page.reply('READY', 'DY_AVATAR_OFFICIAL_VERIFIED', logo_url='https://ecombdimg.com/img')
        self.assertEqual(self.results, [])

    def test_profile_change_discards_late_result(self):
        self.begin()
        self.f.profile.path += '-replaced'
        self.f.page.reply('READY', 'DY_AVATAR_OFFICIAL_VERIFIED', logo_url='https://ecombdimg.com/img')
        self.assertEqual(self.results, [])

    def test_transient_identity_cancel_discards_late_result_and_retries_once(self):
        self.begin()
        self.controller.cancel(self.f.sid, transient=True)
        self.f.page.reply('READY', 'DY_AVATAR_OFFICIAL_VERIFIED',
                          logo_url='https://ecombdimg.com/old.png')
        self.assertEqual(self.results, [])
        self.f.f.now[0] += 29.9
        self.assertFalse(self.controller.probe(self.f.sid, self.f.browser))
        self.f.f.now[0] += .1
        self.begin()
        self.f.page.reply('READY', 'DY_AVATAR_OFFICIAL_VERIFIED',
                          logo_url='https://ecombdimg.com/new.png')
        self.assertEqual(self.results, [(self.f.sid, 'shop-A', 'operator-A', 4,
                                        'https://ecombdimg.com/new.png')])
        self.f.f.now[0] += 60
        self.assertFalse(self.controller.probe(self.f.sid, self.f.browser))

    def test_url_validation(self):
        for url in ('https://ecombdimg.com/a', 'https://a.b.ecombdimg.com:443/a?x=1'):
            self.assertTrue(valid_douyin_logo_url(url))
        for url in ('http://ecombdimg.com/a', 'https://ecombdimg.com.example.invalid/a',
                    'https://user@ecombdimg.com/a', 'https://ecombdimg.com:444/a',
                    'https://ecombdimg.com./a', 'https://.ecombdimg.com/a',
                    'https://bad..ecombdimg.com/a', 'https://-bad.ecombdimg.com/a',
                    'https://127.0.0.1/a', 'https://ecombdimg.com\\@example.invalid/a'):
            with self.subTest(url=url):
                self.assertFalse(valid_douyin_logo_url(url))
