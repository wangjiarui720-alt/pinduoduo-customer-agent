"""Business-hours UI communicates its actual scope without changing settings."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QCoreApplication, QEvent, QTime
from PyQt6.QtWidgets import QApplication

from config import config
from ui.setting_ui import BusinessHoursCard, SettingUI


class BusinessHoursScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        # 固定字体基准：同分片内其它隔离测试（如 fleet_menu_viewport）在
        # 模块级 app.setFont(9pt) 且不恢复，并行下污染全局字体使布局度量
        # 缩小 3-4px。像素/布局断言以显式字体为测量基准，前后恢复。
        from PyQt6.QtGui import QFont
        cls._saved_font = cls.app.font()
        cls.app.setFont(QFont('Microsoft YaHei UI', 10))
        # 同款：固定 style（windowsvista 与 Fusion 的控件 padding 差 3-4px，
        # 并行下同分片像素测试可能切换全局 style 且不恢复）。
        cls._saved_style = cls.app.style().objectName()
        cls.app.setStyle('Fusion')

    @classmethod
    def tearDownClass(cls):
        cls.app.setFont(cls._saved_font)
        cls.app.setStyle(cls._saved_style)

    def tearDown(self):
        if hasattr(self, "widget"):
            self.widget.close()
            self.widget.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()

    def test_scope_note_wraps_and_time_values_roundtrip(self):
        self.widget = BusinessHoursCard()
        self.widget.show()
        self.assertEqual(self.widget.start_time_picker.columns[0].accessibleDescription(), '营业开始时间 · 小时')
        self.assertEqual(self.widget.end_time_picker.columns[1].accessibleDescription(), '营业结束时间 · 分钟')
        note = self.widget.scope_note
        for width in (320, 480, 800):
            # 窗口加高：250 高下并行布局微差会把 note 压缩 4px
            # （heightForWidth=48 vs height=44）——本用例测 wordWrap
            # 与换行高度，不测窗口紧凑度。
            self.widget.resize(width, 400)
            # 布局完成是异步的（并行 CPU 竞争下单次 processEvents 不够）：
            # 泵事件直到 height 稳定不低于 heightForWidth。
            import time as _t
            _deadline = _t.time() + 2.0
            while _t.time() < _deadline:
                self.app.processEvents()
                if note.height() >= note.heightForWidth(note.width()):
                    break
                _t.sleep(0.02)
            self.assertTrue(note.wordWrap())
            self.assertEqual(note.toolTip(), note.text())
            self.assertEqual(note.accessibleName(), note.text())
            self.assertIn("营业时间外新买家消息不自动生成与发送", note.text())
            # a6447a7 文案更新：原「关闭时不限制时间」合并进现文案
            self.assertIn("已保存且时间完整时", note.text())
            self.assertGreaterEqual(note.height(), note.heightForWidth(note.width()))
        for start, end in (("08:30", "22:15"), ("23:00", "08:00")):
            with self.subTest(start=start, end=end):
                self.widget.setConfig({"business_hours": {"start": start, "end": end, "enforce": True}})
                data = self.widget.getConfig()
                self.assertEqual(data["business_hours"], {"start": start, "end": end, "enforce": True})
                self.assertEqual(data["businessHours"], data["business_hours"])
        # enforce 缺省按关闭处理（f8556db 门禁默认 false）
        self.widget.setConfig({"business_hours": {"start": "08:00", "end": "20:00"}})
        self.assertFalse(self.widget.getConfig()["business_hours"]["enforce"])

    def test_save_roundtrip_and_cross_midnight_validation_unchanged(self):
        with patch.object(SettingUI, "loadConfig"):
            self.widget = SettingUI()
        # 多页面结构后 loadConfig 尾段写入的 disk-digest/_load_ok 守卫被
        # patch 掉从未执行——保存前置守卫需要显式放行 + digest stub。
        self.widget._settings_load_ok = True
        self.widget._settings_disk_digest = b"stub-digest"
        # loadConfig 尾段（被 patch）写入的三组指纹基线——空 dict 让
        # _omit_unchanged_missing/无损显示校验不省略任何键。
        self.widget._settings_other_fingerprints = {}
        self.widget._settings_parity_fingerprints = {}
        self.widget._settings_llm_fingerprints = {}
        card = self.widget.business_hours_card
        card.start_time_picker.setTime(QTime(8, 30))
        card.end_time_picker.setTime(QTime(22, 15))
        saved_snapshot = {}

        def read_snapshot(_config):
            return b"stub-digest", saved_snapshot

        def write_snapshot(patch, *, save):
            nonlocal saved_snapshot
            self.assertTrue(save)
            saved_snapshot = config._deep_merge(saved_snapshot, patch)
            return saved_snapshot

        with patch.object(self.widget.llm_config_card, "getConfig", return_value={
                "api_key": "test-placeholder", "model_name": "test-model"}), \
             patch.object(self.widget.prompt_config_card, "getConfig", return_value={"instructions": []}), \
             patch.object(self.widget.shipping_policy_card, "isComplete", return_value=True), \
             patch.object(self.widget.shipping_policy_card, "getConfig", return_value={"shipping_policy": {}}), \
             patch.object(self.widget.scene_prompt_config_card, "savePrompts") as save_prompts, \
             patch("ui.setting_ui._read_verified_config_file", side_effect=read_snapshot), \
             patch("ui.setting_ui.config.get", return_value=""), \
             patch("ui.setting_ui.config.update", side_effect=write_snapshot) as update, \
             patch("ui.setting_ui.InfoBar.success"), \
             patch("ui.setting_ui.QMessageBox.warning") as warning, \
             patch("ui.setting_ui.QMessageBox.critical") as critical:
            self.widget.onSaveConfig()
            critical.assert_not_called()
            self.assertEqual(update.call_count, 1)
            saved = update.call_args.args[0]
            self.assertEqual(saved["business_hours"], {"start": "08:30", "end": "22:15", "enforce": False})
            self.assertTrue(update.call_args.kwargs["save"])
            save_prompts.assert_called_once_with()

            update.reset_mock()
            save_prompts.reset_mock()
            card.start_time_picker.setTime(QTime(23, 0))
            card.end_time_picker.setTime(QTime(8, 0))
            self.widget.onSaveConfig()
            critical.assert_not_called()
            warning.assert_not_called()
            # 跨午夜窗口（23:00→08:00）是支持语义：core 门禁
            # is_within_business_hours 的 start>end 分支按跨零点判定，
            # 设置页允许保存。真正被拒的只有 start==end。
            self.assertEqual(update.call_count, 1)
            self.assertEqual(
                update.call_args.args[0]["business_hours"],
                {"start": "23:00", "end": "08:00", "enforce": False})
            save_prompts.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
