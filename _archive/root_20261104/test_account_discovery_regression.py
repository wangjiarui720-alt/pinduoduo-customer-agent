"""Offline tests of the real polling method; no Qt, DB writes or sends."""
import ast
import types
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock


class AccountDiscoveryTests(TestCase):
    def test_initial_transfer_options_use_local_fallback_without_platform_request(self):
        """首屏构建卡片不应同步请求平台客服列表，避免 UI 被网络阻塞。"""
        source = (Path(__file__).parent / 'ui/auto_reply/ui.py').read_text(encoding='utf-8-sig')
        tree = ast.parse(source)
        methods = {
            node.name: node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)
            and node.name in {'_get_transfer_candidates_for_account', '_apply_transfer_target_options'}
        }
        namespace = {
            'build_transfer_candidates': Mock(),
            'normalize_cs_uid': lambda _shop, uid: uid,
            'db_manager': types.SimpleNamespace(get_transfer_target=lambda *args: None),
            'AutoReplyCard': object,
        }
        exec(
            compile(ast.Module(body=list(methods.values()), type_ignores=[]), '<ui-methods>', 'exec'),
            namespace,
        )
        ui = types.SimpleNamespace(
            accounts_data=[{'channel_name': 'pinduoduo', 'shop_id': 'shop-1', 'user_id': 'u-1', 'status': 1}],
            logger=Mock(),
        )
        card = types.SimpleNamespace(account_data=ui.accounts_data[0], setTransferOptions=Mock())

        ui._get_transfer_candidates_for_account = types.MethodType(
            namespace['_get_transfer_candidates_for_account'], ui
        )
        apply_options = types.MethodType(namespace['_apply_transfer_target_options'], ui)
        apply_options(card, include_platform=False)

        card.setTransferOptions.assert_called_once()
        self.assertEqual(card.setTransferOptions.call_args.args[0], [])

    def test_startup_status_refresh_can_skip_platform_lookup(self):
        source = (Path(__file__).parent / 'ui/auto_reply/ui.py').read_text(encoding='utf-8-sig')
        tree = ast.parse(source)
        method = next(node for node in ast.walk(tree)
                      if isinstance(node, ast.FunctionDef)
                      and node.name == '_update_all_cards_auto_reply_status')
        namespace = {'auto_reply_manager': types.SimpleNamespace(is_running=lambda _account: True),
                     'AutoReplyCard': object}
        exec(compile(ast.Module(body=[method], type_ignores=[]), '<ui-method>', 'exec'), namespace)
        apply_options = Mock()
        card = types.SimpleNamespace(account_data={'shop_id': 'shop-1'},
                                     setAutoReplyStatus=Mock())
        layout = types.SimpleNamespace(count=lambda: 2,
                                       itemAt=lambda _index: types.SimpleNamespace(widget=lambda: card))
        ui = types.SimpleNamespace(accounts_layout=layout,
                                   _apply_transfer_target_options=apply_options,
                                   logger=Mock())
        namespace['_update_all_cards_auto_reply_status'](ui, include_platform=False)
        apply_options.assert_called_once_with(card, include_platform=False)

    def test_new_shops_are_discovered_without_duplicates(self):
        tree = ast.parse((Path(__file__).parent / 'ui/auto_reply/ui.py').read_text(encoding='utf-8-sig'))
        method = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == 'start_all_silent')
        rows = [dict(shop_id='old', user_id='1', status=1),
                dict(shop_id='future-shop', user_id='2', status=1),
                dict(shop_id='offline', user_id='3', status=0)]
        running = set()
        manager = Mock()
        manager.is_running.side_effect = lambda a: (a['shop_id'], a['user_id']) in running
        def start(a):
            running.add((a['shop_id'], a['user_id']))
            return True
        manager.start_auto_reply.side_effect = start
        namespace = dict(db_manager=SimpleNamespace(get_all_accounts_with_details=lambda: rows),
                         auto_reply_manager=manager, QTimer=Mock())
        exec(compile(ast.Module(body=[method], type_ignores=[]), '<polling-method>', 'exec'), namespace)
        ui = SimpleNamespace(accounts_data=[dict(shop_id='old', user_id='1', status=0)],
                             _automatic_restore_enabled=True,
                             _auto_reply_starting=False, _startup_recovery_pending=False,
                             _shipping_policy_ready=lambda: True,
                             logger=Mock(), refreshAccountList=Mock(),
                             _connect_auto_reply_signals=Mock(), _update_all_cards_auto_reply_status=Mock(),
                             updateStats=Mock(), _log_startup_health_snapshot=Mock())
        poll = namespace['start_all_silent']
        self.assertEqual(poll(ui), 2)
        self.assertEqual(len(ui.accounts_data), 3)
        self.assertEqual(ui.accounts_data[0]['status'], 1)
        self.assertEqual(poll(ui), 0)
        self.assertEqual(len(ui.accounts_data), 3)
        self.assertEqual(manager.start_auto_reply.call_count, 2)
        # 账号已全部运行时，后续巡检不应再次触发平台客服列表请求。
        self.assertEqual(ui._update_all_cards_auto_reply_status.call_count, 1)
        self.assertFalse(ui._auto_reply_starting)
        ui.logger.error.assert_not_called()
