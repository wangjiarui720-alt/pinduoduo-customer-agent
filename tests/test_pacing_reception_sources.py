"""Reply pacing scopes merge verified historical bindings with knowledge sources."""
import copy
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtWidgets import QApplication

from core.reception_reply_timing import DEFAULT_TIMING
from ui.reception_pacing_ui import ReceptionPacingUI


class PacingReceptionSourcesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.douyin = ('douyin', 'official-d')
        self.pdd = ('pinduoduo', 'official-p')
        self.db_rows = [{'platform': 'pinduoduo', 'shop_id': 'official-p', 'display_name': '知识店'}]
        self.sessions = [self.session('s1', 'u1', self.douyin, '抖音店')]
        self.registry = SimpleNamespace(list_sessions=Mock(side_effect=lambda: copy.deepcopy(self.sessions)))
        self.host = SimpleNamespace(registry=self.registry, _disposed=False, _host_lock_failed=False,
                                    _identity_epochs={})
        self.store = Mock()
        self.store.get.side_effect = lambda *_: dict(DEFAULT_TIMING)
        self.store.save.side_effect = lambda _p, _s, value: dict(value)
        self.load = patch('ui.reception_pacing_ui.load_handoff_policy',
                          return_value={'risk_handoff': True, 'risk_words': []})
        self.global_patch = patch('ui.reception_pacing_ui.save_handoff_policy')
        self.notice = patch('ui.reception_pacing_ui.InfoBar')
        self.load.start()
        self.global_save = self.global_patch.start()
        self.notice.start()
        self.page = ReceptionPacingUI(timing_store=self.store, shop_lister=lambda: copy.deepcopy(self.db_rows),
                                      reception_host=self.host)

    def tearDown(self):
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()
        self.notice.stop()
        self.global_patch.stop()
        self.load.stop()

    @staticmethod
    def session(sid, uid, scope, name):
        return {'session_id': sid, 'user_id': uid, 'platform': scope[0], 'shop_id': scope[1],
                'display_name': name, 'identity_verified': True}

    def index(self, scope):
        return next(i for i in range(self.page.shop_combo.count()) if self.page.shop_combo.itemData(i) == scope)

    def test_official_scope_union_and_multi_account_without_login_claim(self):
        self.sessions += [self.session('s2', 'u2', self.douyin, '另一客服'),
                          self.session('s3', 'u3', self.pdd, '接待店'),
                          dict(self.session('s4', 'u4', ('douyin', 'unverified'), '未核验'), identity_verified=False)]
        self.assertTrue(self.page._load_shops())
        self.assertEqual(self.page.shop_combo.count(), 2)
        self.assertIn('知识库、接待历史绑定', self.page.shop_combo.itemText(self.index(self.pdd)))
        self.assertIn('接待历史绑定', self.page.shop_combo.itemText(self.index(self.douyin)))
        self.assertNotIn('已登录', self.page.shop_combo.itemText(self.index(self.douyin)))
        self.assertEqual(self.page._shop_source_bindings[self.douyin], (('s1', 'u1'), ('s2', 'u2')))
        self.assertNotIn(('douyin', 'unverified'), self.page._shop_sources)
        self.store.save.assert_not_called()

    def test_registry_only_shop_saves_official_scope(self):
        self.page.shop_combo.setCurrentIndex(self.index(self.douyin))
        self.page.fallback_text.setPlainText('测试草稿')
        self.assertTrue(self.page.save())
        self.store.save.assert_called_once()
        self.assertEqual(self.store.save.call_args.args[:2], self.douyin)

    def test_host_failure_keeps_selection_draft_and_blocks_shop_write(self):
        self.page.shop_combo.setCurrentIndex(self.index(self.douyin))
        self.page.fallback_text.setPlainText('原草稿')
        self.host._host_lock_failed = True
        self.assertFalse(self.page._load_shops())
        self.assertEqual(self.page._current_shop(), self.douyin)
        self.assertEqual(self.page.fallback_text.toPlainText(), '原草稿')
        self.assertIn('读取失败', self.page.shop_source_status.text())
        self.assertFalse(self.page.save())
        self.global_save.assert_called_once()
        self.store.save.assert_not_called()

    def test_binding_change_requires_explicit_rebase_and_preserves_draft(self):
        self.page.shop_combo.setCurrentIndex(self.index(self.douyin))
        self.page.fallback_text.setPlainText('原草稿')
        self.sessions[0]['user_id'] = 'different-account'
        self.assertTrue(self.page._load_shops())
        self.assertEqual(self.page.fallback_text.toPlainText(), '原草稿')
        self.assertFalse(self.page.save_button.isEnabled())
        self.assertIn(self.douyin, self.page._timing_binding_conflicts)
        self.assertIn('账号绑定已变化', self.page.shop_source_status.text())
        self.assertFalse(self.page.save())
        self.store.save.assert_not_called()
        self.page._discard_and_reload()
        self.assertNotIn(self.douyin, self.page._timing_binding_conflicts)
        self.assertTrue(self.page.save_button.isEnabled())
        self.assertEqual(self.page.fallback_text.toPlainText(), '')

    def test_registry_failure_cannot_downgrade_a_merged_shop_to_db_only(self):
        self.sessions.append(self.session('s3', 'u3', self.pdd, '同一店'))
        self.assertTrue(self.page._load_shops())
        self.page.shop_combo.setCurrentIndex(self.index(self.pdd))
        self.page.fallback_text.setPlainText('未保存内容')
        self.registry.list_sessions.side_effect = RuntimeError('registry unavailable')
        self.assertFalse(self.page._load_shops())
        self.assertIn('接待历史绑定', self.page.shop_combo.currentText())
        self.assertFalse(self.page.save())
        self.store.save.assert_not_called()
        self.assertEqual(self.page.fallback_text.toPlainText(), '未保存内容')

    def test_identical_names_are_distinct_official_scopes(self):
        self.sessions += [self.session('s2', 'u2', ('douyin', 'other-official'), '抖音店')]
        self.assertTrue(self.page._load_shops())
        self.assertIn(self.douyin, self.page._shop_sources)
        self.assertIn(('douyin', 'other-official'), self.page._shop_sources)
        self.assertNotEqual(self.index(self.douyin), self.index(('douyin', 'other-official')))

    def test_invalid_official_scope_and_duplicate_session_are_read_failure(self):
        self.page.shop_combo.setCurrentIndex(self.index(self.douyin))
        self.page.fallback_text.setPlainText('安全草稿')
        self.sessions[0]['shop_id'] = 'unknown'
        self.assertFalse(self.page._load_shops())
        self.assertEqual(self.page.fallback_text.toPlainText(), '安全草稿')
        self.sessions[0]['shop_id'] = self.douyin[1]
        self.sessions.append(self.session('s1', 'different', self.pdd, '重复会话'))
        self.assertFalse(self.page._load_shops())
        self.assertEqual(self.page.fallback_text.toPlainText(), '安全草稿')
        self.store.save.assert_not_called()

    def test_legacy_placeholder_remains_visible_but_is_not_a_connected_scope(self):
        placeholder = ('pinduoduo', 'shop_local')
        self.db_rows.insert(0, {'platform': placeholder[0], 'shop_id': placeholder[1], 'display_name': '旧店'})
        self.assertTrue(self.page._load_shops())
        index = self.index(placeholder)
        self.assertIn('旧标识，待核对', self.page.shop_combo.itemText(index))
        self.assertFalse(self.page.shop_combo.model().item(index).isEnabled())
        self.assertNotIn(placeholder, self.page._shop_sources)
        self.assertTrue(self.page._load_shops())
        self.store.save.assert_not_called()

    def test_placeholder_identity_cannot_become_reception_binding(self):
        self.sessions[0]['shop_id'] = 'shop_local'
        self.assertFalse(self.page._load_shops())
        self.assertIn('读取失败', self.page.shop_source_status.text())
        self.sessions[0]['shop_id'] = self.douyin[1]
        self.sessions[0]['user_id'] = 'shop_placeholder'
        self.assertFalse(self.page._load_shops())
        self.store.save.assert_not_called()

    def test_offline_mode_preserves_legacy_knowledge_scope(self):
        placeholder = ('pinduoduo', 'shop_local')
        rows = [{'platform': placeholder[0], 'shop_id': placeholder[1], 'display_name': '旧店'}]
        page = ReceptionPacingUI(timing_store=self.store, shop_lister=lambda: rows)
        self.addCleanup(page.deleteLater)
        self.assertEqual(page._current_shop(), placeholder)
        self.assertIn(placeholder, page._shop_sources)
        self.assertTrue(page.shop_combo.model().item(0).isEnabled())

    def test_binding_changed_during_global_write_is_partial_not_shop_write(self):
        self.page.shop_combo.setCurrentIndex(self.index(self.douyin))
        self.page.fallback_text.setPlainText('原草稿')
        self.global_save.side_effect = lambda **_: self.sessions[0].update(user_id='new')
        self.assertFalse(self.page.save())
        self.global_save.assert_called_once()
        self.store.save.assert_not_called()
        self.assertIn('节奏设置未改动', self.page.status.text())
        self.assertEqual(self.page.fallback_text.toPlainText(), '原草稿')

    def test_identity_epoch_change_during_read_rejects_even_if_account_returns(self):
        self.page.shop_combo.setCurrentIndex(self.index(self.douyin))
        self.page.fallback_text.setPlainText('原草稿')
        def reenter():
            self.host._identity_epochs['s1'] = self.host._identity_epochs.get('s1', 0) + 2
            return copy.deepcopy(self.sessions)
        self.registry.list_sessions.side_effect = reenter
        self.assertFalse(self.page.save())
        self.global_save.assert_not_called()
        self.store.save.assert_not_called()
        self.assertEqual(self.page.fallback_text.toPlainText(), '原草稿')

    def test_identity_epoch_change_before_refresh_does_not_orphan_same_binding_draft(self):
        self.page.shop_combo.setCurrentIndex(self.index(self.douyin))
        self.page.fallback_text.setPlainText('原草稿')
        self.host._identity_epochs['s1'] = 1
        self.assertTrue(self.page._load_shops())
        self.assertNotIn(self.douyin, self.page._timing_binding_conflicts)
        self.assertEqual(self.page.fallback_text.toPlainText(), '原草稿')
        self.assertTrue(self.page.save())
        self.store.save.assert_called_once()

    def test_identity_epoch_change_during_global_write_blocks_shop_write(self):
        self.page.shop_combo.setCurrentIndex(self.index(self.douyin))
        self.page.fallback_text.setPlainText('原草稿')
        self.global_save.side_effect = lambda **_: self.host._identity_epochs.update(s1=1)
        self.assertFalse(self.page.save())
        self.global_save.assert_called_once()
        self.store.save.assert_not_called()
        self.assertEqual(self.page.fallback_text.toPlainText(), '原草稿')
        self.assertIn('节奏设置未改动', self.page.status.text())

    def test_registry_read_reentrant_selection_rejects_write(self):
        self.page.shop_combo.setCurrentIndex(self.index(self.douyin))
        self.page.fallback_text.setPlainText('原草稿')
        def reenter():
            self.page.shop_combo.setCurrentIndex(self.index(self.pdd))
            self.page.shop_combo.setCurrentIndex(self.index(self.douyin))
            return copy.deepcopy(self.sessions)
        self.registry.list_sessions.side_effect = reenter
        self.assertFalse(self.page.save())
        self.global_save.assert_not_called()
        self.store.save.assert_not_called()
        self.assertEqual(self.page.fallback_text.toPlainText(), '原草稿')


if __name__ == '__main__':
    unittest.main()
