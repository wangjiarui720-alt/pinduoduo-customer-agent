"""Exact, read-only shop selection with fake reception and timing sources."""
import copy
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtWidgets import QApplication
from core.reception_reply_timing import DEFAULT_TIMING, ReceptionReplyTimingError
from ui.reception_pacing_ui import ReceptionPacingUI


class PacingShopNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.a = self.session('a', 'ua', 'shop-a')
        self.b = self.session('b', 'ub', 'shop-b')
        self.rows = [self.a, self.b]
        self.registry = SimpleNamespace(
            list_sessions=Mock(side_effect=lambda: copy.deepcopy(self.rows)),
            get=Mock(side_effect=lambda sid: next((copy.deepcopy(r) for r in self.rows
                                                   if r['session_id'] == sid), None)))
        self.host = SimpleNamespace(registry=self.registry, _disposed=False, _host_lock_failed=False,
                                    _identity_epochs={'a': 1, 'b': 2}, _deleting_sessions=set())
        self.store = Mock()
        self.store.get.side_effect = lambda *_: dict(DEFAULT_TIMING)
        self.load = patch('ui.reception_pacing_ui.load_handoff_policy',
                          return_value={'risk_handoff': True, 'risk_words': []})
        self.handoff = self.load.start()
        self.addCleanup(self.load.stop)
        self.save_patch = patch('ui.reception_pacing_ui.save_handoff_policy')
        self.save_global = self.save_patch.start()
        self.addCleanup(self.save_patch.stop)
        self.page = ReceptionPacingUI(timing_store=self.store, shop_lister=lambda: [], reception_host=self.host)

    def tearDown(self):
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

    @staticmethod
    def session(sid, uid, shop):
        return {'session_id': sid, 'user_id': uid, 'platform': 'douyin', 'shop_id': shop,
                'display_name': '同名店', 'identity_verified': True}

    @staticmethod
    def binding(row):
        keys = ('session_id', 'platform', 'browser_engine', 'profile_dir', 'cache_dir',
                'created_at', 'identity_verified', 'verified_at', 'shop_id', 'user_id', 'legacy_account')
        return tuple(row.get(k) for k in keys)

    def select(self, row=None, epoch=2, guard=lambda: True):
        row = row or self.b
        return self.page.select_verified_shop(row['session_id'], self.binding(row), epoch, guard)

    def no_writes(self):
        self.store.save.assert_not_called()
        self.save_global.assert_not_called()

    def test_select_same_name_by_identity_and_preserve_original_draft(self):
        self.assertEqual(self.page._current_shop(), ('douyin', 'shop-a'))
        self.page.fallback_text.setPlainText('原店未保存草稿')
        self.page._timing_unverified.add(('douyin', 'shop-a'))
        self.assertTrue(self.select())
        self.assertEqual(self.page._current_shop(), ('douyin', 'shop-b'))
        self.assertEqual(self.page._timing_drafts[('douyin', 'shop-a')]['fallback_text'], '原店未保存草稿')
        self.assertIn(('douyin', 'shop-a'), self.page._timing_unverified)
        self.no_writes()

    def test_missing_target_does_not_default_to_first_or_drop_draft(self):
        self.page.shop_combo.setCurrentIndex(-1)
        self.rows.remove(self.b)
        self.assertFalse(self.select())
        self.assertIsNone(self.page._current_shop())
        self.no_writes()

    def test_rebound_removed_or_unverified_session_rejected(self):
        for mutate in ('user_id', 'identity_verified', 'removed', 'deleting', 'epoch'):
            with self.subTest(mutate=mutate):
                self.rows = [copy.deepcopy(self.a), copy.deepcopy(self.b)]
                self.host._deleting_sessions.clear()
                self.host._identity_epochs['b'] = 2
                if mutate == 'removed': self.rows.pop()
                elif mutate == 'deleting': self.host._deleting_sessions.add('b')
                elif mutate == 'epoch': self.host._identity_epochs['b'] = 3
                else: self.rows[1][mutate] = False if mutate == 'identity_verified' else 'other'
                self.assertFalse(self.select())
                self.assertNotEqual(self.page._current_shop(), ('douyin', 'shop-b'))
        self.no_writes()

    def test_duplicate_session_or_source_read_failure_rejected(self):
        self.rows.append(copy.deepcopy(self.b))
        self.assertFalse(self.select())
        self.rows.pop()
        self.registry.list_sessions.side_effect = RuntimeError('read failed')
        self.assertFalse(self.select())
        self.no_writes()

    def test_binding_changes_during_source_read(self):
        def read_and_rebind():
            result = copy.deepcopy(self.rows)
            self.rows[1]['user_id'] = 'other'
            return result
        self.registry.list_sessions.side_effect = read_and_rebind
        self.assertFalse(self.select())
        self.assertNotEqual(self.page._current_shop(), ('douyin', 'shop-b'))
        self.no_writes()

    def test_non_identity_binding_change_during_owned_read_rejected(self):
        reads = [0]
        def read_and_change_profile():
            reads[0] += 1
            if reads[0] == 2:
                self.rows[1]['profile_dir'] = 'replacement-profile'
            return copy.deepcopy(self.rows)
        self.registry.list_sessions.side_effect = read_and_change_profile
        self.assertFalse(self.select())
        self.assertNotEqual(self.page._current_shop(), ('douyin', 'shop-b'))
        self.no_writes()

    def test_guard_changes_during_selection_disables_stale_save(self):
        valid = [True]
        def read(platform, shop):
            if shop == 'shop-b': valid[0] = False
            return dict(DEFAULT_TIMING)
        self.store.get.side_effect = read
        self.assertFalse(self.select(guard=lambda: valid[0]))
        self.assertEqual(self.page._current_shop(), ('douyin', 'shop-b'))
        self.assertFalse(self.page.save_button.isEnabled())
        self.assertFalse(self.page.save())
        self.no_writes()

    def test_target_config_read_failure_reports_failure_and_preserves_draft(self):
        self.page.fallback_text.setPlainText('原店草稿')
        def read(platform, shop):
            if shop == 'shop-b':
                raise ReceptionReplyTimingError('read failed')
            return dict(DEFAULT_TIMING)
        self.store.get.side_effect = read
        self.assertFalse(self.select())
        self.assertEqual(self.page._timing_drafts[('douyin', 'shop-a')]['fallback_text'], '原店草稿')
        self.assertIn('读取未确认', self.page.shop_source_status.text())
        self.assertFalse(self.page.save_button.isEnabled())
        self.no_writes()

    def test_single_store_retry_rechecks_identity_and_retains_unconfirmed_draft(self):
        self.rows = [self.b]
        scope = ('douyin', 'shop-b')
        self.page._timing_drafts[scope] = dict(DEFAULT_TIMING, fallback_text='目标店草稿')
        self.page._timing_unverified.add(scope)
        def failed_read(_platform, _shop):
            raise ReceptionReplyTimingError('read failed')
        self.store.get.side_effect = failed_read
        self.assertFalse(self.select())
        self.assertIn('返回接待页', self.page.shop_source_status.text())
        self.assertFalse(self.page.save_button.isEnabled())
        self.store.get.side_effect = lambda *_: dict(DEFAULT_TIMING)
        self.assertTrue(self.select())
        self.assertEqual(self.page.fallback_text.toPlainText(), '目标店草稿')
        self.assertIn(scope, self.page._timing_unverified)
        self.assertFalse(self.page.save_button.isEnabled())
        self.no_writes()

    def test_single_store_retry_after_rebind_cannot_unlock(self):
        self.rows = [self.b]
        self.store.get.side_effect = ReceptionReplyTimingError('read failed')
        self.assertFalse(self.select())
        self.rows[0] = dict(self.b, user_id='rebound')
        self.store.get.side_effect = lambda *_: dict(DEFAULT_TIMING)
        self.assertFalse(self.select())
        self.assertFalse(self.page.save_button.isEnabled())
        self.no_writes()

    def test_reentrant_save_is_blocked_during_selection(self):
        attempts = []
        def read(platform, shop):
            if shop == 'shop-b':
                self.assertFalse(self.page.fallback_text.isEnabled())
                attempts.append(self.page.save())
            return dict(DEFAULT_TIMING)
        self.store.get.side_effect = read
        self.assertTrue(self.select())
        self.assertEqual(attempts, [False])
        self.no_writes()

    def test_reentrant_navigation_is_rejected_without_wrong_selection(self):
        attempts = []
        def read(platform, shop):
            if shop == 'shop-b': attempts.append(self.select(self.a, 1))
            return dict(DEFAULT_TIMING)
        self.store.get.side_effect = read
        self.assertTrue(self.select())
        self.assertEqual(attempts, [False])
        self.assertEqual(self.page._current_shop(), ('douyin', 'shop-b'))
        self.no_writes()

    def test_selection_roundtrip_during_load_is_not_accepted_as_old_request(self):
        entered = [False]
        def read(platform, shop):
            if shop == 'shop-b' and not entered[0]:
                entered[0] = True
                index_a = next(i for i in range(self.page.shop_combo.count())
                               if self.page.shop_combo.itemData(i) == ('douyin', 'shop-a'))
                index_b = next(i for i in range(self.page.shop_combo.count())
                               if self.page.shop_combo.itemData(i) == ('douyin', 'shop-b'))
                self.page.shop_combo.setCurrentIndex(index_a)
                self.page.shop_combo.setCurrentIndex(index_b)
            return dict(DEFAULT_TIMING)
        self.store.get.side_effect = read
        self.assertFalse(self.select())
        self.assertTrue(entered[0])
        self.assertEqual(self.page._current_shop(), ('douyin', 'shop-b'))
        self.no_writes()

    def test_guard_false_before_selection_does_not_change_original_draft(self):
        self.page.fallback_text.setPlainText('原店草稿')
        self.assertFalse(self.select(guard=lambda: False))
        self.assertEqual(self.page._current_shop(), ('douyin', 'shop-a'))
        self.assertEqual(self.page.fallback_text.toPlainText(), '原店草稿')
        self.no_writes()

    def test_unconfirmed_target_remains_locked(self):
        self.page._timing_unverified.add(('douyin', 'shop-b'))
        self.assertTrue(self.select())
        self.assertIn(('douyin', 'shop-b'), self.page._timing_unverified)
        self.assertFalse(self.page.save_button.isEnabled())
        self.no_writes()
