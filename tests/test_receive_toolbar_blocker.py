import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tests.test_reception_receive_status_ui as fixture


class ReceiveToolbarBlockerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.Integration.setUpClass()

    def setUp(self):
        self.t = fixture.Integration("test_signal_refreshes_current_card_and_real_table_with_other_shop_unchanged")
        self.t.setUp()
        self.t.source.rows[self.t.sid] = True

    def tearDown(self):
        self.t.tearDown()

    def assert_text(self, expected):
        self.t.emit_and_wait(self.t.sid)
        text = self.t.ui.auto_status_label.text()
        self.assertIn("接收结果待核验", text)
        self.assertIn(expected, text)
        self.t.assert_preserved()

    def test_source_not_ready_does_not_hide_reason(self):
        self.assert_text("接待页面或消息来源未就绪")

    def test_auth_failure_does_not_hide_reason(self):
        self.t.rows[self.t.sid].update(phase="PAUSED", reason="PDD_AUTH_EXPIRED")
        self.assert_text("拼多多登录已过期")

    def test_active_pause_does_not_append_stale_ready(self):
        self.t.rows[self.t.sid].update(phase="PAUSED", reason="EXPLICIT_PAUSE", preflight_ready=True)
        self.t.emit_and_wait(self.t.sid)
        text = self.t.ui.auto_status_label.text()
        self.assertIn("接收结果待核验", text)
        self.assertNotIn("可开启", text)
        self.t.assert_preserved()

    def test_pending_delivery_keeps_unconfirmed_status(self):
        self.t.rows[self.t.sid].update(phase="PAUSED", reason="SOURCE_OR_PAGE_NOT_READY", dispatch_pending=True)
        self.assert_text("等待平台回执")

    def test_inflight_retains_processing_status(self):
        self.t.rows[self.t.sid].update(phase="PAUSED", reason="SOURCE_OR_PAGE_NOT_READY", in_flight=True)
        self.assert_text("处理状态仍在核对")

    def test_running_inflight_does_not_infer_delivery(self):
        self.t.rows[self.t.sid].update(phase="RUNNING", reason="", enabled=True, ready=True, in_flight=True)
        self.assert_text("消息处理中")
        self.assertNotIn("已获平台确认", self.t.ui.auto_status_label.text())


if __name__ == "__main__":
    unittest.main()
