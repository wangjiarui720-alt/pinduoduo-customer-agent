"""Network diagnostic feedback regression using a disposable Qt subprocess."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

_RUNNER = r'''
import asyncio, importlib.util, json, os, platform, socket, sqlite3, subprocess, sys, threading, types, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch
root = Path(__file__).resolve().parent
platform.release = lambda: '10'
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
for key in ('USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP', 'HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME'):
    os.environ[key] = str(root)
def blocked(*args, **kwargs):
    raise AssertionError('unexpected external operation')

# On Windows asyncio creates its wakeup socket pair over loopback.
_socketpair = socket.socketpair
_connect = socket.socket.connect
_creating_pair = threading.local()
def local_socketpair(*args, **kwargs):
    _creating_pair.active = True
    try:
        return _socketpair(*args, **kwargs)
    finally:
        _creating_pair.active = False
def connect_for_socketpair(sock, address):
    if getattr(_creating_pair, 'active', False) and address[0] in ('127.0.0.1', '::1'):
        return _connect(sock, address)
    return blocked()

sqlite3.connect = blocked
socket.create_connection = blocked
socket.getaddrinfo = blocked
socket.socketpair = local_socketpair
socket.socket.connect = connect_for_socketpair
socket.socket.connect_ex = blocked
subprocess.Popen = blocked
from PyQt6.QtNetwork import QNetworkAccessManager
for method in ('get', 'post', 'put', 'head', 'deleteResource', 'sendCustomRequest'):
    setattr(QNetworkAccessManager, method, blocked)
dark = types.ModuleType('darkdetect'); dark.theme = lambda: 'Light'; sys.modules['darkdetect'] = dark
core = types.ModuleType('core'); core.__path__ = []; sys.modules['core'] = core
quota = types.ModuleType('core.quota_client'); quota.quota_client = lambda: None; sys.modules['core.quota_client'] = quota
diagnostics = types.ModuleType('core.network_diagnostics'); diagnostics.check_jev_api = lambda: {}; sys.modules['core.network_diagnostics'] = diagnostics
config = types.ModuleType('config'); sys.modules['config'] = config
spec = importlib.util.spec_from_file_location('candidate', root / 'ui' / 'onedesk_settings_cards.py')
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
from PyQt6.QtCore import QCoreApplication, QEvent, Qt
from PyQt6.QtTest import QSignalSpy
from PyQt6.QtWidgets import QApplication, QScrollArea, QVBoxLayout, QWidget
app = QApplication([])
class NetworkTests(unittest.TestCase):
    def setUp(self):
        config.get_config = lambda key, default: default
        diagnostics.check_jev_api = lambda: {'detail': '样本结果'}
        self.snapshot_file = root / 'runtime' / 'reception_fleet_status.json'
        self.snapshot_file.parent.mkdir(exist_ok=True)
        self.write_snapshot([{'alias': '假店', 'platform': 'douyin', 'page_state': 'ready',
                              'reception_state': 'LISTENING', 'fleet': {'phase': 'RUNNING'}}])
        self.card = mod.NetworkDiagnosticsCard(); self.card.show(); app.processEvents()
    def write_snapshot(self, rows, *, age=0, state='running', receipt=None):
        self.sample_time = datetime.now(timezone.utc) - timedelta(seconds=age)
        self.snapshot_file.write_text(json.dumps({'host_state': state, 'stores': rows,
                                                   'updated_at_utc': self.sample_time.isoformat(),
                                                   'pdd_receipt_recovery': receipt}), encoding='utf-8')
    def tearDown(self):
        self.card.close(); self.card.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete); app.processEvents()
    def check_unknown(self):
        label = self.card._result_label
        self.assertIn('未确认', label.text())
        self.assertNotIn('已连通', label.text()); self.assertNotIn('接口正常', label.text())
        self.assertNotIn('假店', label.text())
        self.assertIn('假店', self.card._reception_status_label.text())
    def refresh(self):
        with_result = QSignalSpy(self.card._result_ready)
        self.card.refresh()
        self.assertTrue(bool(with_result) or with_result.wait(3000))
        app.processEvents()
        self.assertTrue(self.card._probe_btn.isEnabled())
    def test_long_diagnostic_rows_keep_narrow_width_and_remain_selectable(self):
        self.card.resize(320, 600)
        self.refresh()
        self.card._result_label.setText('HTTP 403 · ' + '响应详情' * 45)
        self.write_snapshot([{
            'alias': '店铺-' + 'x' * 180, 'platform': 'pinduoduo', 'page_state': 'ready',
            'reception_state': 'FAILED',
            'fleet': {'phase': 'STOP_UNVERIFIED', 'reason': 'RECEIVE_RESULT_UNVERIFIED'},
            'source': {'ready': False, 'reason': 'SCOPE_CHANGED'},
            'last_outcome': 'SENT_UNVERIFIED',
        }, {
            'alias': '等待核验店铺', 'platform': 'pinduoduo', 'page_state': 'ready',
            'reception_state': 'FAILED',
            'source': {'ready': False, 'reason': 'RECEIVE_RESULT_UNVERIFIED',
                       'cleanup_confirmed': True, 'receive_unverified_detail': {
                           'action': 'stop', 'check': 'cleanup_scope_unverified'}},
        }])
        self.card.refresh_reception_status()
        app.processEvents()
        self.assertEqual(self.card.width(), 320)
        self.assertIn('消息源对应的店铺会话已变化 · 最近一次回复待平台确认',
                      self.card._reception_status_label.text())
        self.assertIn('旧接收连接清理已确认 · 首次停止旧连接时未能核对原接待范围',
                      self.card._reception_status_label.text())
        for label in (self.card._result_label, self.card._reception_status_label):
            self.assertLessEqual(label.geometry().right(), self.card.width() - 20)
            self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
            self.assertTrue(label.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse)
            self.assertTrue(label.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByKeyboard)

    def test_hosted_card_shrinks_after_the_long_snapshot_expires(self):
        scroll = QScrollArea()
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.addWidget(self.card)
        layout.addStretch()
        scroll.setWidget(content)
        scroll.setWidgetResizable(True)
        scroll.resize(340, 420)
        scroll.show()
        self.addCleanup(scroll.close)
        self.card.show()
        shop = {'platform': 'pinduoduo', 'page_state': 'ready', 'reception_state': 'BLOCKED'}
        rows = [dict(shop, alias=f'演示店铺 {index}') for index in range(10)]
        self.write_snapshot(rows)
        self.card.refresh_reception_status()
        app.processEvents()
        long_height = self.card.height()
        self.write_snapshot(rows, age=60)
        self.card.refresh_reception_status()
        app.processEvents()
        label = self.card._reception_status_label
        self.assertIn('接待状态待核对', label.text())
        self.assertLess(self.card.height(), long_height, (self.card.minimumHeight(), self.card.sizeHint(),
                        content.height(), label.height(), label.minimumHeight(), label.geometry()))
        self.assertLessEqual(self.card.height() - label.geometry().bottom(), 24)

    def test_status_refresh_preserves_unchanged_selected_shop_text(self):
        shop = {'alias': '测试🌟店铺', 'platform': 'douyin', 'page_state': 'ready'}
        self.write_snapshot([shop])
        self.card.refresh_reception_status()
        label = self.card._reception_status_label
        selected = '🌟店铺'
        offset = label.text().encode('utf-16-le').find(selected.encode('utf-16-le')) // 2
        label.setSelection(offset, 4)
        self.assertEqual(label.selectedText(), selected)
        self.write_snapshot([dict(shop, alias='另一家店'), shop], age=2)
        self.card.refresh_reception_status()
        self.assertEqual(label.selectedText(), selected)
        self.assertGreater(label.selectionStart(), offset)
        self.write_snapshot([])
        self.card.refresh_reception_status()
        self.assertFalse(label.hasSelectedText())
        self.assertIn('快照内暂无店铺', label.text())

    def test_none_empty_and_non_mapping_are_unconfirmed(self):
        for value in (None, {}, False, 'not a snapshot'):
            with self.subTest(value=value):
                mod.quota_client = lambda value=value: types.SimpleNamespace(check_quota_response=lambda: value)
                self.refresh(); self.check_unknown()
    def test_confirmed_probe_only_reports_response(self):
        mod.quota_client = lambda: types.SimpleNamespace(check_quota_response=lambda: True)
        label = self.card._result_label; self.refresh()
        self.assertIs(self.card._result_label, label)
        self.assertIn('已返回数据', label.text()); self.assertNotIn('接口正常', label.text())
        self.assertRegex(label.text(), r'^检测发起时间  \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}（本机时间）')
        previous = label.text()
        self.card.reception_status_button.click()
        self.assertEqual(label.text(), previous)
        self.assertIn('快照时间', self.card._reception_status_label.text())
    def test_factory_or_request_exception_is_unconfirmed(self):
        def fail(): raise RuntimeError('synthetic failure')
        mod.quota_client = fail; self.refresh(); self.check_unknown()
        mod.quota_client = lambda: types.SimpleNamespace(check_quota_response=fail)
        self.refresh(); self.check_unknown()
    def test_empty_snapshot_is_distinct_from_a_failed_read(self):
        mod.quota_client = lambda: types.SimpleNamespace(check_quota_response=lambda: False)
        self.write_snapshot([])
        self.card.reception_status_button.click(); text = self.card._reception_status_label.text()
        self.assertIn('快照内暂无店铺', text)
        self.assertIn('快照时间', text)
        self.assertNotIn('无法完整读取', text)

    def test_store_snapshot_describes_reception_and_delivery_separately(self):
        def row(alias, platform, state, phase, reason='', route='chat_url'):
            return dict(alias=alias, platform=platform, page_state='ready', route=route,
                        reception_state=state, fleet=dict(phase=phase, reason=reason))
        self.write_snapshot([
            row('shop-1', 'douyin', 'AWAITING_LOGIN', 'BLOCKED', 'LOGIN_REQUIRED', 'login'),
            row('shop-2', 'pinduoduo', 'BLOCKED', 'BLOCKED', 'STORE_DELIVERY_UNVERIFIED'),
            dict(row('shop-3', 'pinduoduo', 'FAILED', 'STOP_UNVERIFIED', 'RECEIVE_RESULT_UNVERIFIED'),
                 source={'ready': False, 'reason': 'SCOPE_CHANGED'}, last_outcome='DRAFT_REVIEW'),
            dict(row('shop-4', 'douyin', 'LISTENING', 'RUNNING', 'BACKEND_DELIVERY_PENDING'),
                 live_browser_identity='verified', source={'ready': True}),
            dict(row('shop-8', 'pinduoduo', 'LISTENING', 'RUNNING', 'BACKEND_READY'),
                 live_browser_identity='verified', source={'ready': True},
                 runtime={'reason': 'EVENT_NOT_ADMITTED', 'in_flight': False}),
            dict(row('shop-5', 'douyin', 'INITIALIZING', 'STARTING', 'BACKEND_BASELINE_PENDING'),
                 live_browser_identity='verified'),
            dict(row('shop-6', 'douyin', 'INITIALIZING', 'PREPARING', 'BACKEND_BASELINE_PENDING'),
                 live_browser_identity='unverified',
                 source={'ready': False, 'reason': 'CLEANUP_UNCONFIRMED',
                         'last_source_failure': {'action': 'preflight', 'check': 'native_source_callback_timeout'}}),
            dict(row('shop-7', 'pinduoduo', 'INITIALIZING', 'PREPARING', 'LOGIN_AND_SOURCE_CHECK'),
                 source={'ready': False, 'reason': 'RECEIVE_RESULT_UNVERIFIED',
                         'last_source_failure': {'action': 'poll', 'check': 'native_source_callback_timeout'}},
                 last_outcome='SENT_UNVERIFIED',
                 decision={'jve_mode': 'advisory', 'last_candidate_verdict': {'available': False}}),
        ])
        self.card.reception_status_button.click(); text = self.card._reception_status_label.text()
        self.assertIn('shop-1（抖音飞鸽） · 平台登录页 · 等待平台登录', text)
        self.assertIn('shop-2（拼多多） · 页面已加载 · 发送结果待核验', text)
        self.assertIn('shop-3（拼多多） · 页面已加载 · 接收结果待核验 · 消息源对应的店铺会话已变化', text)
        self.assertIn('店铺会话已变化 · 最近一次回复候选需人工核对', text)
        self.assertIn('shop-4（抖音飞鸽） · 页面已加载 · 监听中 · 出站任务处理中', text)
        self.assertIn('shop-8（拼多多） · 页面已加载 · 监听中 · 最近一条进线未进入自动回复队列', text)
        self.assertIn('shop-5（抖音飞鸽） · 页面已加载 · 本店账号已核验 · 正在建立消息监听基线', text)
        self.assertIn('shop-6（抖音飞鸽） · 页面已加载 · 当前账号尚未核验 · 旧接收连接清理待核验 · 最近一次消息源预检回调超时', text)
        self.assertIn('shop-7（拼多多） · 页面已加载 · 正在核对账号和消息源 · 接收结果待核验'
                      ' · 最近一次消息源轮询回调超时 · 最近一次回复待平台确认', text)
        self.assertIn('最近缓存候选的 JEV 建议不可用', text)
        self.assertIn('已核验监听 2/8 家', text)
        self.assertIn('抖音飞鸽 1/4 家 · 拼多多 1/4 家', text)
        self.assertIn('准备中 3 家 · 等待登录 1 家 · 接待受阻 2 家', text)
        self.assertNotIn('STOP_UNVERIFIED', text)
        self.assertNotIn('无法完整读取', text)

    def test_send_awaiting_confirmation_is_distinct_from_other_admission_skips(self):
        store = dict(alias='shop-1', platform='pinduoduo', page_state='ready',
            route='chat_url', reception_state='LISTENING', live_browser_identity='verified',
            fleet=dict(phase='RUNNING', reason='BACKEND_READY'), source={'ready': True},
            runtime={'reason': 'OBLIGATION_AWAITING_CONFIRMATION', 'in_flight': False,
                     'realtime_buyer_callback_count': 0,
                     'pending_replies': {'candidate_count': 1, 'coverage': 'PARTIAL_SAMPLE'}})
        self.write_snapshot([store])
        self.card.reception_status_button.click()
        text = self.card._reception_status_label.text()
        self.assertIn('监听中 · 已有发送待确认，暂不重复发送', text)
        self.assertIn('本轮收到 0 次买家实时回调', text)
        self.assertIn('当前已核验监听的店铺，本轮尚无实时买家回调。', text)
        self.assertIn('部分扫描发现 1 条待回复候选', text)
        self.assertNotIn('最近一条进线未进入自动回复队列', text)

        store['runtime']['reason'] = 'PDD_SILENT_RECOMMENDATION_NEEDS_HUMAN'
        self.write_snapshot([store])
        self.card.reception_status_button.click()
        text = self.card._reception_status_label.text()
        self.assertIn('监听中 · 平台面板候选待人工核对', text)
        self.assertIn('本轮收到 0 次买家实时回调', text)
        self.assertNotIn('已有发送待确认', text)

    def test_no_callback_summary_requires_all_verified_listener_counts(self):
        def store(alias, count):
            return dict(alias=alias, platform='douyin', page_state='ready',
                route='chat_url', reception_state='LISTENING', live_browser_identity='verified',
                fleet=dict(phase='RUNNING', reason='BACKEND_READY'), source={'ready': True},
                runtime={'realtime_buyer_callback_count': count})
        for second, expected_empty, expected_unknown in (
            (0, True, False), (1, False, False), (None, False, True),
            (False, False, True), (-1, False, True), (100000001, False, True),
        ):
            self.write_snapshot([store('shop-1', 0), store('shop-2', second)])
            self.card.reception_status_button.click()
            text = self.card._reception_status_label.text()
            self.assertEqual('本轮尚无实时买家回调' in text, expected_empty, repr(second))
            self.assertEqual('1 家已核验监听店铺暂无实时买家回调计数' in text, expected_unknown, repr(second))

        for pdd_count, expected_empty in ((0, True), (None, False), (1, False)):
            self.write_snapshot([store('shop-1', 2), dict(store('shop-2', pdd_count), platform='pinduoduo')])
            self.card.reception_status_button.click()
            text = self.card._reception_status_label.text()
            self.assertEqual('拼多多 · 1 家已核验监听店铺，本轮尚无实时买家回调。' in text,
                             expected_empty, repr(pdd_count))
            self.assertNotIn('当前已核验监听的店铺，本轮尚无实时买家回调。', text)

    def test_pending_candidate_count_requires_a_known_scan_scope(self):
        for coverage, phase, count, expected in (
            ('LOADED_CACHE', 'READY', 2, '已加载会话发现 2 条待回复候选'),
            ('PANEL_FIRST_PAGE', 'READY', 3, '待回复面板首页发现 3 条待回复候选'),
            ('LOADED_CACHE', 'READY', 0, '已加载会话待回复候选 0 条'),
            ('PARTIAL_SAMPLE', 'READY', 0, '部分扫描待回复候选 0 条'),
            ('LOADED_CACHE', 'READING', 0, None),
            ('PARTIAL_SAMPLE', 'SOURCE_MANAGED', 0, None),
            ('PARTIAL_SAMPLE', 'READY', True, None),
            ('UNKNOWN', 'READY', 0, None),
            ('UNKNOWN', 'READY', 3, None),
        ):
            with self.subTest(coverage=coverage, phase=phase, count=count):
                self.write_snapshot([dict(
                    alias='shop-1', platform='douyin', page_state='ready', route='chat_url',
                    reception_state='LISTENING', live_browser_identity='verified',
                    fleet=dict(phase='RUNNING', reason='BACKEND_READY'), source={'ready': True},
                    runtime={'pending_replies': {
                        'coverage': coverage, 'phase': phase, 'candidate_count': count,
                    }},
                )])
                self.card.reception_status_button.click()
                text = self.card._reception_status_label.text()
                if expected is None:
                    self.assertNotIn('条待回复候选', text)
                    self.assertNotIn('待回复候选 0 条', text)
                    if coverage == 'PARTIAL_SAMPLE' and phase == 'SOURCE_MANAGED':
                        self.assertIn('消息源仅抽查部分会话', text)
                else:
                    self.assertIn(expected, text)

    def test_stale_listener_hides_live_counts_until_the_scope_is_verified_again(self):
        current = dict(alias='示例店', platform='pinduoduo', page_state='ready', route='chat_url',
                       reception_state='LISTENING', live_browser_identity='verified',
                       fleet={'phase': 'RUNNING', 'reason': 'BACKEND_READY'},
                       source={'ready': True, 'phase': 'ACTIVE'},
                       runtime={'in_flight': True, 'realtime_buyer_callback_count': 7,
                                'pending_replies': {'candidate_count': 3, 'coverage': 'PARTIAL_SAMPLE'}},
                       last_outcome='SENT_UNVERIFIED', obligations={'needs_human': 2})
        for overrides, reason in (
            ({'live_browser_identity': 'mismatch'}, '当前账号与店铺绑定不一致'),
            ({'source': {'ready': False, 'phase': 'BLOCKED', 'reason': 'SCOPE_CHANGED'}},
             '消息源对应的店铺会话已变化'),
            ({'renderer_suspended': True}, '页面已挂起'),
            ({'route': 'login'}, '平台登录页'),
        ):
            with self.subTest(overrides=overrides):
                self.write_snapshot([dict(current, **overrides)])
                self.card.reception_status_button.click()
                text = self.card._reception_status_label.text()
                self.assertIn('已核验监听 0/1 家', text)
                self.assertIn(reason, text)
                self.assertIn('监听待核验', text)
                self.assertIn('有在途记录，当前状态待核对 1 家', text)
                self.assertNotIn('有在途接待任务', text)
                self.assertNotIn('接待任务处理中', text)
                self.assertNotIn('本轮收到 7 次买家实时回调', text)
                self.assertNotIn('发现 3 条待回复候选', text)
                self.assertIn('最近一次回复待平台确认', text)
                self.assertIn('2 项回复任务需人工核对', text)
                self.assertNotIn('快照无法完整读取', text)

        self.write_snapshot([current])
        self.card.reception_status_button.click()
        text = self.card._reception_status_label.text()
        self.assertIn('已核验监听 1/1 家', text)
        self.assertIn('有在途接待任务 1 家', text)
        self.assertIn('本轮收到 7 次买家实时回调', text)
        self.assertIn('部分扫描发现 3 条待回复候选', text)
        self.assertNotIn('有在途记录，当前状态待核对', text)

    def test_receive_status_reports_cleanup_only_when_confirmed(self):
        for cleanup in (True, False, None):
            with self.subTest(cleanup=cleanup):
                self.write_snapshot([dict(alias='shop-1', platform='pinduoduo',
                    page_state='ready', route='chat_url', reception_state='FAILED',
                    source={'ready': False, 'reason': 'RECEIVE_RESULT_UNVERIFIED',
                            'phase': 'BLOCKED', 'cleanup_confirmed': cleanup,
                            'receive_unverified_detail': {
                                'action': 'stop', 'check': 'cleanup_scope_unverified'}})])
                self.card.reception_status_button.click()
                label = self.card._reception_status_label.text()
                self.assertEqual('旧接收连接清理已确认' in label, cleanup is True)
                self.assertEqual('旧接收连接清理待核验' in label, cleanup is False)
                self.assertIn('首次停止旧连接时未能核对原接待范围', label)

    def test_source_stop_receipt_pending_is_visible_in_diagnostics(self):
        for platform, check in (('douyin', 'native_source_result_unverified'),
                                ('pinduoduo', 'original_run_unverified'),
                                ('pinduoduo', 'cleanup_scope_unverified')):
            with self.subTest(platform=platform, check=check):
                self.write_snapshot([dict(alias='shop-1', platform=platform, page_state='ready',
                    route='chat_url', reception_state='FAILED', live_browser_identity='verified',
                    fleet=dict(phase='PREPARING', reason='LOGIN_AND_SOURCE_CHECK'),
                    source={'ready': False, 'reason': 'RECEIVE_RESULT_UNVERIFIED', 'phase': 'BLOCKED',
                            'cleanup_confirmed': False, 'receive_unverified_detail': {
                                'action': 'stop', 'check': check}})])
                self.card.reception_status_button.click()
                text = self.card._reception_status_label.text()
                if check == 'cleanup_scope_unverified':
                    self.assertIn('首次停止旧连接时未能核对原接待范围', text)
                    self.assertIn('旧接收连接清理待核验', text)
                else:
                    self.assertIn('旧接收连接停止回执待核验', text)
                    self.assertNotIn('旧接收连接清理待核验', text)

    def test_rejected_recovery_shows_the_recovery_reason_on_a_paused_store(self):
        self.write_snapshot([{
            'alias': 'shop-1', 'platform': 'pinduoduo', 'page_state': 'ready',
            'route': 'chat_url', 'reception_state': 'BLOCKED',
            'fleet': {'phase': 'PAUSED', 'reason': 'EXPLICIT_PAUSE',
                      'recovery_phase': 'BLOCKED', 'recovery_reason': 'RECOVERY_CAUSE_REJECTED'},
        }])
        self.card.reception_status_button.click()
        text = self.card._reception_status_label.text()
        self.assertIn('接待受阻 1 家', text)
        self.assertIn('自动重连条件未通过核验，请检查店铺接待页 · 已暂停接待', text)

    def test_snapshot_distinguishes_saved_on_from_unopened_reception(self):
        store = {'platform': 'pinduoduo', 'page_state': 'loading', 'reception_state': 'OFF',
                 'fleet': {'phase': 'OFF', 'reason': 'NOT_ENABLED'}}
        self.write_snapshot([dict(store, alias='待启动', auto_preference=True, renderer_suspended=True),
                             dict(store, alias='未开启', auto_preference=False)])
        self.card.refresh_reception_status()
        text = self.card._reception_status_label.text()
        self.assertIn('已核验监听 0/2 家', text)
        self.assertIn('未开启接待 1 家', text)
        self.assertIn('已保存接待开启偏好，尚未运行 1 家', text)
        self.assertIn('待启动（拼多多） · 页面已挂起 · 未开启接待 · 已保存开启偏好', text)
        stale_listener = dict(store, reception_state='LISTENING', renderer_suspended=True,
                              live_browser_identity='verified', source={'ready': True})
        self.assertFalse(self.card._is_verified_listener(stale_listener))

    def test_reconnect_snapshot_only_shows_retry_delay_while_waiting(self):
        store = dict(alias='shop-1', platform='douyin', page_state='ready',
                     reception_state='RECONNECTING', fleet={'phase': 'RECONNECTING',
                         'recovery_phase': 'RETRY_WAIT', 'retry_in_seconds': 15})
        self.write_snapshot([store])
        self.card.reception_status_button.click()
        self.assertIn('快照时距下次重试约 15 秒', self.card._reception_status_label.text())
        store['fleet']['recovery_phase'] = 'WAIT_CLEANUP'
        self.write_snapshot([store])
        self.card.reception_status_button.click()
        self.assertIn('等待原连接退出', self.card._reception_status_label.text())
        self.assertNotIn('距下次重试', self.card._reception_status_label.text())
        store['fleet']['recovery_phase'] = 'WAIT_PROOF'
        self.write_snapshot([store])
        self.card.reception_status_button.click()
        self.assertIn('正在重新核对店铺登录与消息源', self.card._reception_status_label.text())

    def test_receipt_recovery_stage_is_distinct_from_live_listener_state(self):
        for stage, expected in (("CHECKING_HISTORY", "正在回查平台会话历史"),
                                ("READ_UNVERIFIED", "历史回查尚未确认送达")):
            self.write_snapshot([], receipt={'state': stage, 'last_reason': 'internal secret-detail'})
            self.card.refresh_reception_status()
            text = self.card._reception_status_label.text()
            self.assertIn(f"拼多多历史回执 · {expected}", text)
            self.assertNotIn('secret-detail', text)
        self.write_snapshot([], receipt={'state': 'SOME_RETRY_DELAY', 'last_result': 'UNVERIFIED',
                                         'last_reason': 'RECEIPT_OUTBOUND_ORDER_UNVERIFIED'})
        self.card.refresh_reception_status()
        self.assertIn('回执待核验，等待下次回查 · 上次回查无法核对出站消息在会话中的顺序',
                      self.card._reception_status_label.text())

    def test_scope_change_explains_pause_without_overriding_startup(self):
        base = dict(platform='douyin', page_state='ready', route='chat_url',
                    fleet=dict(phase='PREPARING', reason='LOGIN_AND_SOURCE_CHECK'),
                    runtime=dict(phase='PAUSED', reason='SCOPE_OR_CONTROLLER_CHANGED'))
        self.write_snapshot([
            dict(base, alias='shop-1', reception_state='PAUSED'),
            dict(base, alias='shop-2', reception_state='INITIALIZING', obligations={'needs_human': True}),
            dict(base, alias='shop-3', reception_state='INITIALIZING',
                 fleet=dict(phase='RUNNING', reason='BACKEND_DELIVERY_PENDING')),
            dict(base, alias='shop-4', reception_state='LISTENING', live_browser_identity='verified',
                 source={'ready': True}, runtime={'in_flight': True, 'reason': 'EXISTING_CONTROLLER_OWNS_REPLY'},
                 fleet=dict(phase='RUNNING', reason='BACKEND_READY'), obligations={'needs_human': 2}),
        ])
        self.card.reception_status_button.click()
        text = self.card._reception_status_label.text()
        self.assertIn('shop-1（抖音飞鸽） · 页面已加载 · 店铺会话或接待连接已变化，需重新核验 · 已暂停接待', text)
        self.assertIn('shop-2（抖音飞鸽） · 页面已加载 · 正在核对账号和消息源', text)
        self.assertIn('shop-3（抖音飞鸽） · 页面已加载 · 正在核对账号和消息源 · 出站任务处理中', text)
        self.assertIn('shop-4（抖音飞鸽） · 页面已加载 · 监听中 · 接待任务已交接，处理中', text)
        self.assertIn('有在途接待任务 1 家', text)
        self.assertIn('接待任务已交接，处理中 · 2 项回复任务需人工核对', text)
        self.assertIn('1 家店铺共有 2 项回复任务需人工核对', text)

    def test_startup_timeout_in_an_older_snapshot_and_a_current_reconnect(self):
        base = dict(platform='douyin', page_state='error', route='chat_url')
        blocked = dict(phase='OFF', reason='NOT_ENABLED', recovery_phase='BLOCKED',
                       recovery_reason='STARTUP_WAIT_RETRY')
        self.write_snapshot([
            dict(base, alias='shop-1', reception_state='OFF', fleet=blocked),
            dict(base, alias='shop-6', page_state='ready', reception_state='BLOCKED', fleet=blocked),
            dict(base, alias='shop-7', page_state='ready', reception_state='BLOCKED', fleet=blocked,
                 live_browser_identity='unverified'),
            dict(base, alias='shop-2', page_state='loading', reception_state='RECONNECTING',
                 fleet=dict(phase='RECONNECTING', reason='LOGIN_AND_SOURCE_CHECK')),
            dict(base, alias='shop-3', page_state='ready', reception_state='LISTENING',
                 live_browser_identity='unverified', source={'ready': True},
                 fleet=dict(blocked, phase='RUNNING', reason='BACKEND_READY')),
            dict(base, alias='shop-4', reception_state='FAILED',
                 fleet=dict(blocked, phase='PAUSED', reason='RECEIVE_RESULT_UNVERIFIED',
                            recovery_reason='RECOVERY_BINDING_CHANGED')),
            dict(base, alias='shop-5', reception_state='FAILED',
                 fleet=dict(blocked, phase='PAUSED', reason='RECEIVE_RESULT_UNVERIFIED',
                            recovery_reason='RECOVERY_BACKEND_STOPPED')),
        ])
        self.card.reception_status_button.click(); text = self.card._reception_status_label.text()
        self.assertIn('shop-1（抖音飞鸽） · 页面加载失败 · 接待启动超时，接待尚未恢复，请核对接待页', text)
        self.assertIn('shop-6（抖音飞鸽） · 页面已加载 · 接待启动超时，页面已就绪，请在店铺管理核对接待状态', text)
        self.assertIn('shop-7（抖音飞鸽） · 页面已加载 · 接待启动超时，当前账号尚未核验', text)
        self.assertIn('shop-2（抖音飞鸽） · 页面加载中 · 正在重连', text)
        self.assertIn('shop-3（抖音飞鸽） · 页面已加载 · 监听待核验 · 当前账号待核验', text)
        self.assertIn('已核验监听 0/7 家', text)
        self.assertIn('重连中 1 家', text)
        self.assertNotIn('STARTUP_WAIT_RETRY', text)
        self.assertIn('shop-4（抖音飞鸽） · 页面加载失败 · 接收结果待核验 · 恢复接待前需重新核验当前店铺页面', text)
        self.assertIn('shop-5（抖音飞鸽） · 页面加载失败 · 接收结果待核验 · 接待服务已停止，需重新核验后接入 · 已暂停接待', text)

    def test_shop_attention_shortcut_uses_the_host_route_without_probing(self):
        called = []
        button = self.card.shop_attention_button
        self.assertFalse(button.isVisible())
        self.card.bind_shop_attention(lambda: called.append(True))
        self.assertTrue(button.isVisible())
        with patch.object(mod.NetworkDiagnosticsCard, '_read_results', side_effect=blocked):
            button.click()
        self.assertEqual(called, [True])
        self.assertIn('点击「开始检测」', self.card._result_label.text())
        self.card.bind_human_followups(lambda: called.append('followups'))
        self.assertTrue(self.card.human_followups_button.isVisible())
        with patch.object(mod.NetworkDiagnosticsCard, '_read_results', side_effect=blocked):
            self.card.human_followups_button.click()
        self.assertEqual(called, [True, 'followups'])
    def test_invalid_rows_are_safe_and_marked_incomplete(self):
        mod.quota_client = lambda: types.SimpleNamespace(check_quota_response=lambda: False)
        self.write_snapshot([None, 123, {'alias':'假店','platform':'假平台','page_state':'已登录','fleet':'invalid'}, {'alias':[],'platform':{},'page_state':3,'fleet':{'phase':[]}}])
        self.card.reception_status_button.click(); text = self.card._reception_status_label.text()
        self.assertIn('假店', text); self.assertIn('待核验', text)
        self.assertIn('部分店铺状态快照无法完整读取', text)
        self.assertNotIn('暂无已接入店铺', text)
    def test_invalid_snapshot_container_or_read_error_stays_unknown(self):
        for rows in (None, {}, 'broken'):
            with self.subTest(rows=rows):
                self.write_snapshot(rows)
                self.card.reception_status_button.click()
                self.assertIn('接待状态待核对', self.card._reception_status_label.text())
                self.assertNotIn('快照内暂无店铺', self.card._reception_status_label.text())
        with patch.object(mod, '_read_fleet_snapshot', side_effect=OSError):
            self.card.reception_status_button.click()
        self.assertIn('接待状态待核对', self.card._reception_status_label.text())
    def test_initial_copy_describes_a_snapshot(self):
        self.assertIn('快照时间 ' + self.sample_time.astimezone().strftime('%m-%d %H:%M:%S'),
                      self.card._reception_status_label.text())
        self.assertIn('假店', self.card._reception_status_label.text())
        self.assertNotIn('检查各平台网络连通性', self.card._result_label.text())

    def test_rejected_poll_distinguishes_a_listener_that_has_not_started(self):
        row = {'alias': '演示店', 'platform': 'douyin', 'page_state': 'ready',
               'reception_state': 'FAILED', 'fleet': {'phase': 'BLOCKED', 'reason': 'RECEIVE_RESULT_UNVERIFIED'},
               'source': {'ready': False, 'phase': 'BLOCKED', 'cleanup_confirmed': False,
                          'last_source_failure': {'action': 'poll',
                          'check': 'native_source_poll_renderer_rejected', 'diagnostics': ['INGRESS_NOT_STARTED']}}}
        self.write_snapshot([row])
        self.card.reception_status_button.click()
        status = self.card._reception_status_label.text()
        self.assertIn('接收结果待核验', status)
        self.assertIn('轮询时当前页面的消息监听尚未启动', status)
        self.assertIn('旧接收连接清理待核验', status)
        self.assertNotIn('INGRESS_NOT_STARTED', status)

    def test_local_reload_clears_expired_future_and_stopped_snapshots_without_probing(self):
        row = {'alias': '新商家', 'platform': 'pinduoduo', 'page_state': 'ready',
               'reception_state': 'LISTENING', 'fleet': {'phase': 'RUNNING'}}
        with patch.object(self.card, '_read_results', side_effect=blocked) as network:
            for age, state in ((25, 'running'), (-60, 'running'), (0, 'stopped')):
                with self.subTest(age=age, state=state):
                    self.write_snapshot([row], age=age, state=state)
                    self.card.reception_status_button.click()
                    status = self.card._reception_status_label.text()
                    self.assertIn('接待状态待核对', status)
                    self.assertNotIn('监听中', status)
                    self.assertNotIn('快照内暂无店铺', status)
            self.write_snapshot([row])
            self.card.reception_status_button.click()
            self.assertIn('新商家（拼多多）', self.card._reception_status_label.text())
        network.assert_not_called()
        self.assertTrue(self.card._probe_btn.isEnabled())

    def test_visible_timer_refresh_stops_when_hidden_and_resumes_on_show(self):
        timer = self.card._reception_status_timer
        self.assertTrue(timer.isActive())
        self.assertEqual(timer.interval(), 5000)
        timer.setInterval(30)
        expired = QSignalSpy(timer.timeout)
        self.write_snapshot([], age=25)
        self.assertTrue(expired.wait(1000))
        self.assertIn('接待状态待核对', self.card._reception_status_label.text())
        self.card.hide(); app.processEvents()
        self.assertFalse(timer.isActive())
        self.write_snapshot([])
        self.card.show(); app.processEvents()
        self.assertTrue(timer.isActive())
        self.assertIn('快照内暂无店铺', self.card._reception_status_label.text())

    def test_worker_failure_reenables_network_button_and_leaves_reception_visible(self):
        with patch.object(self.card, '_read_results', side_effect=ValueError):
            self.refresh()
        self.assertIn('检测未完成', self.card._result_label.text())
        self.assertIn('假店', self.card._reception_status_label.text())
    def test_probes_only_configured_origins_and_deduplicates_sites(self):
        platforms = {
            'douyin': {'name': '抖音飞鸽', 'entry_url': 'https://shop.test:443/qa?private=1'},
            'pinduoduo': {'name': '拼多多', 'entry_url': 'https://shop.test/#other'},
            'taobao': {'name': '淘宝', 'entry_url': 'https://unused.test/'},
        }
        self.card.bind_registry(types.SimpleNamespace(
            platforms=lambda: platforms,
            list_sessions=lambda: [{'platform': key} for key in ('douyin', 'douyin', 'pinduoduo')],
        ))
        config.get_config = lambda key, default: 'https://models.test:8443/private-token/v1?key=secret'
        probe = AsyncMock(return_value={
            'https://shop.test/': '已响应（HTTP 403 · 10 ms）',
            'https://models.test:8443/': '无法连接',
        })
        with patch.object(mod, '_probe_diagnostic_sites', probe):
            self.refresh()
        probe.assert_awaited_once_with(['https://shop.test/', 'https://models.test:8443/'])
        text = self.card._result_label.text()
        self.assertIn('抖音飞鸽 · 已响应（HTTP 403 · 10 ms）', text)
        self.assertIn('拼多多 · 已响应（HTTP 403 · 10 ms）', text)
        self.assertIn('模型站点 · 无法连接', text)
        for private_value in ('淘宝', 'models.test', 'private-token', 'secret'):
            self.assertNotIn(private_value, text)
    def test_active_fallback_site_is_reported_separately_and_deduplicated(self):
        settings = {
            'llm.api_base': 'https://model.test/main',
            'llm.fallback.enabled': True,
            'llm.fallback.api_base': 'https://model.test/fallback?token=secret',
        }
        config.get_config = settings.get
        probe = AsyncMock(return_value={'https://model.test/': '已响应'})
        with patch.object(mod, '_probe_diagnostic_sites', probe):
            self.refresh()
        probe.assert_awaited_once_with(['https://model.test/'])
        result = self.card._result_label.text()
        self.assertIn('模型站点 · 已响应', result.splitlines())
        self.assertIn('兜底模型站点 · 已响应', result.splitlines())
        self.assertNotIn('secret', result)
        settings['llm.fallback.enabled'] = False
        with patch.object(mod, '_probe_diagnostic_sites', probe):
            self.refresh()
        self.assertNotIn('兜底模型站点', self.card._result_label.text())

    def test_empty_store_list_and_model_address_with_userinfo_never_probe(self):
        self.card.bind_registry(types.SimpleNamespace(platforms=lambda: {}, list_sessions=lambda: []))
        config.get_config = lambda key, default: 'https://user:secret@private.test/v1'
        with patch.object(mod, '_probe_diagnostic_sites', AsyncMock()) as probe:
            self.refresh()
        probe.assert_not_awaited()
        text = self.card._result_label.text()
        self.assertIn('接待站点：暂无已添加店铺', text)
        self.assertIn('模型站点 · 没有可检测的站点地址', text)
        self.assertNotIn('secret', text)
        self.assertIsNone(mod._diagnostic_origin('https://private.test:0/v1'))
    def test_missing_platform_list_still_reports_the_model_response(self):
        self.card.bind_registry(types.SimpleNamespace(list_sessions=lambda: []))
        config.get_config = lambda key, default: 'https://models.test/v1'
        probe = AsyncMock(return_value={'https://models.test/': '请求超时'})
        with patch.object(mod, '_probe_diagnostic_sites', probe):
            self.refresh()
        probe.assert_awaited_once_with(['https://models.test/'])
        self.assertIn('平台列表读取失败', self.card._result_label.text())
        self.assertIn('模型站点 · 请求超时', self.card._result_label.text())
    def test_http_probe_reads_headers_without_credentials_or_redirects(self):
        import httpx

        class HeaderOnlyStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                raise AssertionError('diagnostics must not consume response bodies')
                yield b''

        seen = []
        async def respond(request):
            seen.append(str(request.url))
            self.assertEqual(request.method, 'GET')
            self.assertNotIn('cookie', request.headers)
            self.assertNotIn('authorization', request.headers)
            if request.url.host == 'stalled.test':
                await asyncio.Event().wait()
            if request.url.host == 'slow.test':
                raise httpx.ReadTimeout('synthetic timeout', request=request)
            return httpx.Response(302, headers={'Location': 'https://unrelated.test/'}, stream=HeaderOnlyStream())

        client = httpx.AsyncClient(transport=httpx.MockTransport(respond), cookies={'test': 'sample'})
        with (patch.object(httpx, 'AsyncClient', return_value=client) as ctor,
              patch.object(mod, '_SITE_PROBE_TIMEOUT_SECONDS', 0.1)):
            result = asyncio.run(mod._probe_diagnostic_sites([
                'https://shop.test/', 'https://slow.test/', 'https://stalled.test/',
            ]))
        self.assertFalse(ctor.call_args.kwargs['follow_redirects'])
        self.assertCountEqual(seen, ['https://shop.test/', 'https://slow.test/', 'https://stalled.test/'])
        self.assertEqual(result['https://stalled.test/'], result['https://slow.test/'])
        self.assertIn('HTTP 302', result['https://shop.test/'])
        self.assertEqual(result['https://slow.test/'], '请求超时')
    def test_button_keeps_ui_responsive_and_reports_jev_rejection(self):
        began = threading.Event()
        finish = threading.Event()
        workers = []
        gui_thread = threading.get_ident()
        completions = []
        def completed(text):
            on_gui = threading.get_ident() == gui_thread
            completions.append((on_gui, on_gui and self.card._probe_btn.isEnabled(),
                                on_gui and self.card._result_label.text() == text))
        self.card._result_ready.connect(completed, Qt.ConnectionType.DirectConnection)
        mod.quota_client = lambda: types.SimpleNamespace(check_quota_response=lambda: False)
        def check():
            workers.append(threading.get_ident())
            began.set()
            finish.wait(3)
            return {'status': 'error', 'detail': '服务可达，决策请求被拒绝（HTTP 403）'}
        diagnostics.check_jev_api = check
        result = QSignalSpy(self.card._result_ready)
        self.assertFalse(began.is_set())
        try:
            self.card._probe_btn.click()
            self.assertTrue(began.wait(2))
            self.assertFalse(self.card._probe_btn.isEnabled())
            self.assertIn('正在检测', self.card._result_label.text())
            self.write_snapshot([])
            self.card.reception_status_button.click()
            self.assertIn('快照内暂无店铺', self.card._reception_status_label.text())
            self.card.refresh()
        finally:
            finish.set()
        self.assertTrue(bool(result) or result.wait(3000))
        app.processEvents()
        self.assertEqual(len(workers), 1)
        self.assertNotEqual(workers[0], threading.get_ident())
        self.assertIn('决策请求被拒绝（HTTP 403）', self.card._result_label.text())
        self.assertNotIn('假店', self.card._result_label.text())
        self.assertIn('快照内暂无店铺', self.card._reception_status_label.text())
        self.assertTrue(self.card._probe_btn.isEnabled())
        self.assertEqual(completions, [(True, True, True)])
if __name__ == '__main__': unittest.main(verbosity=2)
'''
class NetworkDiagnosticsIsolatedTests(unittest.TestCase):
    def test_page_description_limits_the_site_probe_to_http(self):
        source = (Path(__file__).resolve().parents[1] / 'ui' / 'setting_ui.py').read_text(encoding='utf-8')
        self.assertIn('检查接待站点与模型地址的 HTTP 响应', source)
        self.assertNotIn('检测各平台网络连通性', source)

    def test_network_status_two_scales(self):
        source = Path(__file__).resolve().parents[1] / 'ui' / 'onedesk_settings_cards.py'
        with tempfile.TemporaryDirectory(prefix='network-status-qt-test-') as tmp:
            root = Path(tmp); (root / 'ui').mkdir()
            shutil.copy2(source, root / 'ui' / 'onedesk_settings_cards.py')
            script = root / 'run_tests.py'; script.write_text(_RUNNER, encoding='utf-8')
            env = {key: os.environ[key] for key in ('SYSTEMROOT', 'WINDIR', 'PATH', 'COMSPEC') if key in os.environ}
            env.update({'QT_QPA_PLATFORM':'offscreen', 'PYTHONUTF8':'1', 'PYTHONDONTWRITEBYTECODE':'1'})
            for key in ('USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP', 'HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME'):
                env[key] = str(root)
            for scale in ('1', '1.5'):
                with self.subTest(scale=scale):
                    env['QT_SCALE_FACTOR'] = scale
                    run = subprocess.run([sys.executable, str(script)], cwd=root, env=env, capture_output=True,
                                         text=True, encoding='utf-8', errors='replace', timeout=45)
                    self.assertEqual(run.returncode, 0, run.stdout + '\n' + run.stderr)
                    self.assertIn('Ran 34 tests', run.stderr)
if __name__ == '__main__': unittest.main()
