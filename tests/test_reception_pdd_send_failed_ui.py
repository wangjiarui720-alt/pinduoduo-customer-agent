"""PDD negative submission status remains visible without claiming delivery."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtWidgets import QApplication
from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_native_reception import FakeBrowser
from ui.native_reception import NativeReceptionUI


class PddSendFailedUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / 'sessions.json')
        self.a = self.registry.create('pinduoduo', '模拟店 A')
        self.b = self.registry.create('pinduoduo', '模拟店 B')
        self.ui = NativeReceptionUI(registry=self.registry, browser_factory=FakeBrowser, import_legacy=False)
        self.ui.open_session(self.a['session_id'])

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def test_submission_failed_is_scoped_and_does_not_claim_delivery(self):
        a, b = self.a['session_id'], self.b['session_id']
        store = {'phase': 'RUNNING', 'enabled': True, 'ready': True, 'requested': True}
        reply = {
            a: {'last_reply_phase': 'SEND_FAILED', 'last_reply_reason': 'SUBMISSION_FAILED', 'in_flight': False},
            b: {'last_reply_phase': 'CONFIRMED', 'last_reply_reason': 'SERVER_HISTORY_CONFIRMED', 'in_flight': False},
        }
        fleet = SimpleNamespace(store_metadata=lambda sid: dict(store),
                                pdd=SimpleNamespace(metadata=lambda sid: dict(reply[sid])))
        with patch.object(self.ui, 'fleet', fleet), patch.object(self.ui, '_refresh_risk_review_badge', Mock()):
            self.ui._restore_pdd_fleet_controls(self.a)
            text = self.ui.auto_status_label.text()
            self.assertIn('上一轮发送结果异常', text)
            self.assertIn('核对平台会话', text)
            self.assertIn('人工跟进', text)
            self.assertEqual(self.ui.auto_status_label.toolTip(), text)
            self.assertNotIn('已获平台历史确认', text)
            self.assertNotIn('买家已收到', text)
            self.ui._restore_pdd_fleet_controls(self.b)
            self.assertEqual(self.ui.auto_status_label.text(), text)
            with patch.object(self.ui, 'current_session_id', b):
                self.ui._restore_pdd_fleet_controls(self.b)
                self.assertIn('已获平台历史确认', self.ui.auto_status_label.text())
            self.ui._restore_pdd_fleet_controls(self.a)
            self.assertIn('上一轮发送结果异常', self.ui.auto_status_label.text())
            reply[a]['in_flight'] = True
            self.ui._restore_pdd_fleet_controls(self.a)
            self.assertIn('消息处理中', self.ui.auto_status_label.text())
            reply[a]['in_flight'] = False
            reply[a]['last_reply_phase'] = 'SENT_UNVERIFIED'
            self.ui._restore_pdd_fleet_controls(self.a)
            self.assertIn('待核验', self.ui.auto_status_label.text())
            store.update(phase='PAUSED', enabled=False, ready=False, reason='EXPLICIT_PAUSE')
            reply[a]['last_reply_phase'] = 'SEND_FAILED'
            self.ui._restore_pdd_fleet_controls(self.a)
            self.assertNotIn('消息监听运行', self.ui.auto_status_label.text())
            self.assertNotIn('已获平台历史确认', self.ui.auto_status_label.text())
            store.update(phase='RUNNING', enabled=True, ready=True, reason='ACCOUNT_AND_SOURCE_READY')
            reply[a].update(last_reply_phase='CONFIRMED', last_reply_reason='SERVER_HISTORY_CONFIRMED')
            self.ui._restore_pdd_fleet_controls(self.a)
            self.assertIn('已获平台历史确认', self.ui.auto_status_label.text())
            self.assertNotIn('上一轮发送结果异常', self.ui.auto_status_label.text())


if __name__ == '__main__':
    unittest.main()
