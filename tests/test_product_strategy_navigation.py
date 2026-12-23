"""Product strategy navigation uses explicit verified identities, not names."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from ui.main_ui import MainWindow


class ProductStrategyNavigationTests(unittest.TestCase):
    def setUp(self):
        self.knowledge = SimpleNamespace(
            _shop_view_epoch=3, _thumbnail_generation=7,
            current_shop_id=12, _current_shop_identity=(1, 'official-1'),
            _product_search_timer=SimpleNamespace(isActive=lambda: False),
            _product_for_identity=Mock(return_value=object()), _show_message=Mock())
        self.editor = SimpleNamespace(_verified_scopes={('douyin', 'official-1')},
                                      prepare_product_rule=Mock(return_value=True),
                                      _current_id=None,
                                      status=SimpleNamespace(text=lambda: '草稿未保存'))
        self.host = SimpleNamespace(knowledge_view=self.knowledge,
                                    reception_strategy_editor_view=self.editor,
                                    _navigation_sequence=0,
                                    stackedWidget=SimpleNamespace(currentWidget=lambda: self.knowledge),
                                    open_tool=Mock())
        self.request = (12, 'goods-1', 31, (1, 'official-1'), 3, 7)
        self.sources = [{'internal_id': 12, 'platform': 'douyin', 'shop_id': 'official-1'}]

    def test_verified_product_opens_unsaved_strategy(self):
        with patch('core.reception_reply_engine.list_shared_knowledge_sources', return_value=self.sources):
            self.assertTrue(MainWindow._open_product_strategy(self.host, self.request))
        args, kwargs = self.editor.prepare_product_rule.call_args
        self.assertEqual(args, (('douyin', 'official-1'), 12, 'goods-1'))
        self.assertTrue(kwargs['request_current']())
        self.assertTrue(kwargs['verify_product']())
        self.host.open_tool.assert_called_once_with('strategy')

    def test_first_navigation_does_not_require_existing_sequence(self):
        del self.host._navigation_sequence
        with patch('core.reception_reply_engine.list_shared_knowledge_sources', return_value=self.sources):
            self.assertTrue(MainWindow._open_product_strategy(self.host, self.request))
        self.assertTrue(self.editor.prepare_product_rule.call_args.kwargs['request_current']())

    def test_ambiguous_mapping_and_stale_product_do_not_navigate(self):
        with patch('core.reception_reply_engine.list_shared_knowledge_sources', return_value=self.sources * 2):
            self.assertFalse(MainWindow._open_product_strategy(self.host, self.request))
        self.knowledge._shop_view_epoch += 1
        with patch('core.reception_reply_engine.list_shared_knowledge_sources', return_value=self.sources):
            self.assertFalse(MainWindow._open_product_strategy(self.host, self.request))
        self.editor.prepare_product_rule.assert_not_called()
        self.host.open_tool.assert_not_called()

    def test_product_replaced_while_preparing_draft_does_not_open_editor(self):
        self.knowledge._product_for_identity.side_effect = [object(), None]
        with patch('core.reception_reply_engine.list_shared_knowledge_sources', return_value=self.sources):
            self.assertFalse(MainWindow._open_product_strategy(self.host, self.request))
        self.editor.prepare_product_rule.assert_called_once()
        self.host.open_tool.assert_not_called()
        self.assertIn('原商品记录已变化', self.knowledge._show_message.call_args.args[1])

    def test_existing_draft_does_not_navigate(self):
        self.editor.prepare_product_rule.return_value = False
        with patch('core.reception_reply_engine.list_shared_knowledge_sources', return_value=self.sources):
            self.assertFalse(MainWindow._open_product_strategy(self.host, self.request))
        self.host.open_tool.assert_not_called()

    def test_navigation_failure_reports_unsaved_draft(self):
        self.host.open_tool.return_value = False
        with patch('core.reception_reply_engine.list_shared_knowledge_sources', return_value=self.sources):
            self.assertFalse(MainWindow._open_product_strategy(self.host, self.request))
        self.editor.prepare_product_rule.assert_called_once()
        self.assertIn('草稿已保留', self.knowledge._show_message.call_args.args[1])

    def test_navigation_away_invalidates_pending_request(self):
        def prepare(_scope, _shop, _goods, *, request_current, verify_product):
            self.host._navigation_sequence += 1
            self.host.stackedWidget.currentWidget = lambda: object()
            self.assertFalse(request_current())
            return False
        self.editor.prepare_product_rule.side_effect = prepare
        with patch('core.reception_reply_engine.list_shared_knowledge_sources', return_value=self.sources):
            self.assertFalse(MainWindow._open_product_strategy(self.host, self.request))
        self.host.open_tool.assert_not_called()
        self.knowledge._show_message.assert_not_called()

    def test_navigation_away_and_back_does_not_show_stale_warning(self):
        def prepare(_scope, _shop, _goods, *, request_current, verify_product):
            self.host._navigation_sequence += 2
            self.assertFalse(request_current())
            return False
        self.editor.prepare_product_rule.side_effect = prepare
        with patch('core.reception_reply_engine.list_shared_knowledge_sources', return_value=self.sources):
            self.assertFalse(MainWindow._open_product_strategy(self.host, self.request))
        self.host.open_tool.assert_not_called()
        self.knowledge._show_message.assert_not_called()

    def test_newly_verified_shop_refreshes_scope_before_preparing(self):
        self.editor._verified_scopes.clear()
        def refresh(*, select_id):
            self.assertIsNone(select_id)
            self.editor._verified_scopes.add(('douyin', 'official-1'))
            return True
        self.editor.refresh_rules = Mock(side_effect=refresh)
        with patch('core.reception_reply_engine.list_shared_knowledge_sources', return_value=self.sources):
            self.assertTrue(MainWindow._open_product_strategy(self.host, self.request))
        self.editor.refresh_rules.assert_called_once_with(select_id=None)
        self.editor.prepare_product_rule.assert_called_once()

    def test_navigation_during_scope_refresh_does_not_prepare(self):
        self.editor._verified_scopes.clear()
        def refresh(*, select_id):
            self.host._navigation_sequence += 1
            self.host.stackedWidget.currentWidget = lambda: object()
            return True
        self.editor.refresh_rules = Mock(side_effect=refresh)
        with patch('core.reception_reply_engine.list_shared_knowledge_sources', return_value=self.sources):
            self.assertFalse(MainWindow._open_product_strategy(self.host, self.request))
        self.editor.prepare_product_rule.assert_not_called()
        self.host.open_tool.assert_not_called()

    def test_still_unverified_shop_explains_status_without_forcing_relogin(self):
        self.editor._verified_scopes.clear()
        self.editor.refresh_rules = Mock(return_value=True)
        with patch('core.reception_reply_engine.list_shared_knowledge_sources', return_value=self.sources):
            self.assertFalse(MainWindow._open_product_strategy(self.host, self.request))
        self.editor.prepare_product_rule.assert_not_called()
        message = self.knowledge._show_message.call_args.args[1]
        self.assertIn('身份尚未核验', message)
        self.assertNotIn('重新登录', message)

    def test_inflight_mutation_does_not_refresh_or_prepare(self):
        self.editor._verified_scopes.clear()
        self.editor._mutation_in_flight = True
        self.editor.refresh_rules = Mock()
        with patch('core.reception_reply_engine.list_shared_knowledge_sources', return_value=self.sources):
            self.assertFalse(MainWindow._open_product_strategy(self.host, self.request))
        self.editor.refresh_rules.assert_not_called()
        self.editor.prepare_product_rule.assert_not_called()
        self.host.open_tool.assert_not_called()

    def test_closing_window_does_not_prepare_or_show_warning(self):
        self.host._closing = True
        with patch('core.reception_reply_engine.list_shared_knowledge_sources') as sources:
            self.assertFalse(MainWindow._open_product_strategy(self.host, self.request))
        sources.assert_not_called()
        self.editor.prepare_product_rule.assert_not_called()
        self.knowledge._show_message.assert_not_called()
        self.host.open_tool.assert_not_called()


if __name__ == '__main__':
    unittest.main()
