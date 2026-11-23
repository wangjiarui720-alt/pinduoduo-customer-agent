import os
import unittest
from unittest.mock import patch
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QCheckBox
from tests import test_shop_manager_compact_rows as fixtures


class PilotSingleControlsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ShopManagerCompactRowsTests.setUpClass()
        cls.app = fixtures.ShopManagerCompactRowsTests.app

    def setUp(self):
        self.env = patch.dict(os.environ, {'VUTIDE_DOUYIN_PILOT_ONLY': '1'})
        self.env.start()
        self.f = fixtures.ShopManagerCompactRowsTests(methodName='runTest')
        self.f.setUp()
        self.sid = self.f.b['session_id']

    def tearDown(self):
        self.f.tearDown()
        self.env.stop()

    def switch(self, wide=False, policy='auto'):
        f = self.f
        if wide:
            f.ui.resize(1300, 650)
            self.app.processEvents()
            f.ui.refresh_sessions()
            self.app.processEvents()
            return f.ui.table.cellWidget(f.row(self.sid), 3 if policy == 'auto' else 5).findChild(QCheckBox)
        return f.panel(self.sid).findChild(QCheckBox, 'compact-shop-' + policy)

    def test_pilot_start_does_not_call_setter_or_change_state(self):
        for wide in (False, True):
            with self.subTest(wide=wide):
                f = self.f
                if not wide:
                    f.ui.resize(480, 650); self.app.processEvents(); f.ui.refresh_sessions()
                switch = self.switch(wide)
                self.assertFalse(switch.isChecked())
                self.assertIn('试运行', switch.toolTip())
                QTest.mouseClick(switch, Qt.MouseButton.LeftButton)
                f.host.fleet.set_enabled.assert_not_called()
                self.assertFalse(switch.isChecked())
                self.assertIn('试运行', f.ui.status_label.text())

    def test_stop_remains_available_in_pilot(self):
        f = self.f
        f.host.fleet.store_metadata = lambda _sid: {'desired': True}
        f.ui._row_snapshot = None; f.ui.refresh_sessions(); self.app.processEvents()
        switch = self.switch(False)
        self.assertTrue(switch.isChecked())
        # 提交走 _queue_policy 的 QTimer.singleShot(0, run_action)（native
        # click stack 之后再校验新鲜度）：mouseClick 触发 pressed 抓取 scope，
        # 再等事件循环一拍让 run_action 落到 setter。
        QTest.mouseClick(switch, Qt.MouseButton.LeftButton)
        QTest.qWait(50)
        f.host.fleet.set_enabled.assert_called_once_with(self.sid, False)

    def test_pinduoduo_limit_is_explicit(self):
        f = self.f
        sid = f.a['session_id']
        switch = f.panel(sid).findChild(QCheckBox, 'compact-shop-auto')
        self.assertIn('拼多多', switch.toolTip())
        self.assertIn('历史待回复', switch.toolTip())
        switch.click()
        f.host.fleet.set_enabled.assert_not_called()
        self.assertIn('拼多多', f.ui.status_label.text())

    def test_ai_preference_unaffected(self):
        f = self.f
        # 新会话默认 AI 开（2026-11-10 起），先显式置关，再验证试运行态下点击可开。
        f.registry.set_reply_policy(self.sid, ai_enabled=False)
        f.ui._row_snapshot = None
        f.ui.refresh_sessions()
        self.app.processEvents()
        self.switch(False, 'ai').click()
        # AI 偏好同样经 _queue_policy 延迟一拍提交（见 test_stop…）；
        # click() 编程点击不触发 pressed（无 scope → 防护拒绝路径），
        # 需 mouseClick 走真实按压抓取。
        QTest.mouseClick(self.switch(False, 'ai'), Qt.MouseButton.LeftButton)
        QTest.qWait(50)
        f.host.fleet.set_ai_enabled.assert_called_once_with(self.sid, True)

    def test_mode_change_during_press_rechecks_on_release(self):
        f = self.f
        with patch.dict(os.environ, {'VUTIDE_DOUYIN_PILOT_ONLY': '0'}):
            switch = self.switch(False)
            QTest.mousePress(switch, Qt.MouseButton.LeftButton)
            with patch.dict(os.environ, {'VUTIDE_DOUYIN_PILOT_ONLY': '1'}):
                QTest.mouseRelease(switch, Qt.MouseButton.LeftButton)
        f.host.fleet.set_enabled.assert_not_called()
        self.assertFalse(switch.isChecked())
        self.assertIn('试运行', f.ui.status_label.text())

    def test_normal_mode_still_starts_by_keyboard(self):
        f = self.f
        with patch.dict(os.environ, {'VUTIDE_DOUYIN_PILOT_ONLY': '0'}):
            switch = self.switch(False)
            switch.setFocus(); self.app.processEvents()
            QTest.keyClick(switch, Qt.Key.Key_Space)
            # 键盘激活同样经 _queue_policy 延迟一拍提交（见 test_stop…）。
            QTest.qWait(50)
        f.host.fleet.set_enabled.assert_called_once_with(self.sid, True)

    def test_mode_change_during_guard_after_toggle_does_not_submit(self):
        for wide in (False, True):
            with self.subTest(wide=wide), patch.dict(os.environ, {'VUTIDE_DOUYIN_PILOT_ONLY': '0'}):
                f = self.f
                f.host.fleet.set_enabled.reset_mock()
                if not wide:
                    f.ui.resize(480, 650); self.app.processEvents(); f.ui.refresh_sessions()
                switch = self.switch(wide)
                self.assertFalse(switch.isChecked())
                original = f.host.fleet.store_metadata
                changed = []
                def get(sid):
                    result = original(sid)
                    if switch.isChecked() and not changed:
                        changed.append(True)
                        os.environ['VUTIDE_DOUYIN_PILOT_ONLY'] = '1'
                    return result
                # auto 提交的 guard 阶段读 store_metadata（run_action 延迟
                # 一拍），registry.get 只在 ai 分支被调——钩子挂对读取点。
                with patch.object(f.host.fleet, 'store_metadata', side_effect=get):
                    QTest.mouseClick(switch, Qt.MouseButton.LeftButton)
                    # run_action 由 singleShot(0) 调度且 qWait 不触发 hook，
                    # processEvents 逐轮泵事件（hook 在第一轮内执行）。
                    for _ in range(6):
                        self.app.processEvents()
                self.assertTrue(changed)
                f.host.fleet.set_enabled.assert_not_called()

    def test_pilot_to_normal_between_press_and_release_does_not_start(self):
        for wide in (False, True):
            with self.subTest(wide=wide), patch.dict(os.environ, {'VUTIDE_DOUYIN_PILOT_ONLY': '1'}):
                f = self.f
                f.host.fleet.set_enabled.reset_mock()
                if not wide:
                    f.ui.resize(480, 650); self.app.processEvents(); f.ui.refresh_sessions()
                switch = self.switch(wide)
                self.assertFalse(switch.isChecked())
                QTest.mousePress(switch, Qt.MouseButton.LeftButton)
                os.environ['VUTIDE_DOUYIN_PILOT_ONLY'] = '0'
                QTest.mouseRelease(switch, Qt.MouseButton.LeftButton)
                f.host.fleet.set_enabled.assert_not_called()
                self.assertFalse(switch.isChecked())
                self.assertIn('模式', f.ui.status_label.text())

    def test_stop_allowed_when_mode_changes_during_press(self):
        f = self.f
        f.host.fleet.store_metadata = lambda _sid: {'desired': True}
        f.ui._row_snapshot = None; f.ui.refresh_sessions(); self.app.processEvents()
        switch = self.switch(False)
        self.assertTrue(switch.isChecked())
        QTest.mousePress(switch, Qt.MouseButton.LeftButton)
        with patch.dict(os.environ, {'VUTIDE_DOUYIN_PILOT_ONLY': '0'}):
            QTest.mouseRelease(switch, Qt.MouseButton.LeftButton)
        # press 期间模式变化（1→0）允许停止提交；run_action 延迟一拍。
        QTest.qWait(50)
        f.host.fleet.set_enabled.assert_called_once_with(self.sid, False)
