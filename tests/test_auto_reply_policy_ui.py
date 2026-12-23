import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication, QMessageBox
from PyQt6.QtCore import QPoint

from config import Config
from core.auto_reply_policy import (AutoReplyPolicyError, check_configured_reply_scope,
                                    load_auto_reply_policy, save_auto_reply_policy)
from ui.auto_reply_policy_ui import AutoReplyPolicyUI


class AutoReplyPolicyUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["reply-policy-tests"])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "config.json"
        self.path.write_text(json.dumps({"native_shops": {"test-shop": {"armed": False}}}), encoding="utf-8")
        self.store = Config(self.path, auto_create=False)
        self.pages = []

    def tearDown(self):
        for page in self.pages:
            page.deleteLater()
        self.app.processEvents()

    def page(self):
        page = AutoReplyPolicyUI(config_store=self.store)
        self.pages.append(page)
        return page

    def test_ui_round_trip_saves_real_independent_switches_without_arming_a_shop(self):
        page = self.page()
        self.assertIn("尚未保存", page.status.text())
        page.logistics.setChecked(False)
        page.presale.setChecked(True)
        page.goods.setChecked(False)
        self.assertTrue(page.save())
        restored = self.page()
        self.assertFalse(restored.logistics.isChecked())
        self.assertTrue(restored.presale.isChecked())
        self.assertFalse(restored.goods.isChecked())
        self.assertTrue(restored.high.isChecked())
        self.assertFalse(restored.high.isEnabled())
        self.assertFalse(check_configured_reply_scope("黑色有货吗", config_store=self.store).allowed)
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertFalse(payload["native_shops"]["test-shop"]["armed"])
        self.assertIn("已保存并核对", page.status.text())
        self.assertFalse(page.save_button.isEnabled())
        self.assertIn("与已保存设置一致", page.save_button.accessibleDescription())
        self.assertTrue(check_configured_reply_scope("你好呀，在吗？", config_store=self.store).allowed)

    def test_failed_writer_shows_failure_and_never_success(self):
        page = self.page()
        before = self.path.read_bytes()
        with patch("config.Config.save", return_value=False):
            self.assertFalse(page.save())
        self.assertIn("保存失败", page.status.text())
        self.assertEqual(self.path.read_bytes(), before)
        self.assertTrue(page.save_button.isEnabled())

    def test_reentry_reads_newly_saved_policy_when_form_has_no_draft(self):
        page = self.page()
        page.show()
        page.hide()
        save_auto_reply_policy(logistics=False, presale=True, goods=True, config_store=self.store)
        page.show()
        self.app.processEvents()
        self.assertFalse(page.logistics.isChecked())
        self.assertFalse(page.save_button.isEnabled())
        self.assertIn("已读取保存", page.status.text())

    def test_stale_draft_cannot_overwrite_an_externally_saved_category(self):
        page = self.page()
        page.show()
        page.goods.setChecked(False)
        save_auto_reply_policy(logistics=False, presale=True, goods=True, config_store=self.store)
        before = self.path.read_bytes()
        with patch("ui.auto_reply_policy_ui.save_auto_reply_policy") as write:
            self.assertFalse(page.save())
            write.assert_not_called()
        self.assertIn("其他操作已更新", page.status.text())
        self.assertFalse(page.save_button.isEnabled())
        self.assertTrue(page.logistics.isChecked())
        self.assertFalse(page.goods.isChecked())
        page.hide()
        page.show()
        self.assertFalse(page.goods.isChecked())
        self.assertEqual(self.path.read_bytes(), before)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            self.assertFalse(page.reload_policy())
        self.assertFalse(page.goods.isChecked())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            self.assertTrue(page.reload_policy())
        self.assertFalse(page.logistics.isChecked())
        self.assertTrue(page.goods.isChecked())
        self.assertFalse(page.save_button.isEnabled())
        self.assertEqual(self.path.read_bytes(), before)

    def test_reentry_detects_conflict_and_keeps_draft_before_save_is_clicked(self):
        page = self.page()
        page.show()
        page.presale.setChecked(False)
        self.assertIn('默认值（尚未保存） · 普通售前咨询：开启', page.saved_difference.text())
        page.hide()
        save_auto_reply_policy(logistics=True, presale=True, goods=False, config_store=self.store)
        page.show()
        self.assertFalse(page.presale.isChecked())
        self.assertTrue(page.goods.isChecked())
        self.assertFalse(page.save_button.isEnabled())
        self.assertIn("草稿仍保留", page.status.text())
        self.assertIn('本次读到的配置值 · 普通售前咨询：开启', page.saved_difference.text())
        self.assertIn('颜色、尺码、库存、材质：关闭', page.saved_difference.text())
        self.assertIn("核对值为开启", page.presale.accessibleDescription())
        self.assertIn("核对值为关闭", page.goods.accessibleDescription())

    def test_save_acknowledgement_without_matching_readback_does_not_announce_success(self):
        page = self.page()
        page.goods.setChecked(False)
        with patch("ui.auto_reply_policy_ui.save_auto_reply_policy") as write:
            self.assertFalse(page.save())
            self.assertFalse(page.load_policy())
            self.assertFalse(page.save())
            write.assert_called_once()
        self.assertFalse(page.goods.isChecked())
        self.assertFalse(page.save_button.isEnabled())
        self.assertIn("结果待核验", page.status.text())

    def test_explicit_reload_recovers_a_written_policy_after_readback_failed(self):
        page = self.page()
        page.goods.setChecked(False)
        first_read = load_auto_reply_policy(config_store=self.store)
        with patch("ui.auto_reply_policy_ui.load_auto_reply_policy", side_effect=[
                first_read, AutoReplyPolicyError("模拟写后读取失败")]):
            self.assertFalse(page.save())
        self.assertFalse(load_auto_reply_policy(config_store=self.store)["goods"])
        self.assertFalse(page.load_policy())
        self.assertIn("结果待核验", page.status.text())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            self.assertTrue(page.reload_policy())
        self.assertFalse(page.goods.isChecked())
        self.assertFalse(page.save_button.isEnabled())
        self.assertIn("已读取保存", page.status.text())

    def test_written_policy_can_be_verified_if_the_writer_reports_an_error_after_writing(self):
        page = self.page()
        page.logistics.setChecked(False)

        def write_then_error(**values):
            save_auto_reply_policy(**values)
            raise AutoReplyPolicyError("模拟写后异常")

        with patch("ui.auto_reply_policy_ui.save_auto_reply_policy", side_effect=write_then_error):
            self.assertTrue(page.save())
        self.assertFalse(load_auto_reply_policy(config_store=self.store)["logistics"])
        self.assertIn("已保存并核对", page.status.text())

    def test_new_edits_during_write_keep_their_own_unsaved_state(self):
        page = self.page()
        page.goods.setChecked(False)

        def write_and_edit(**values):
            self.assertFalse(page.save_button.isEnabled())
            self.assertIn("正在处理配置", page.save_button.accessibleDescription())
            page.presale.setChecked(False)
            self.assertFalse(page.save())
            return save_auto_reply_policy(**values)

        with patch("ui.auto_reply_policy_ui.save_auto_reply_policy", side_effect=write_and_edit) as write:
            self.assertTrue(page.save())
            write.assert_called_once()
        self.assertTrue(load_auto_reply_policy(config_store=self.store)["presale"])
        self.assertFalse(page.presale.isChecked())
        self.assertTrue(page.save_button.isEnabled())
        self.assertIn("后续修改待保存", page.status.text())

    def test_corrupted_policy_after_opening_preserves_draft_and_blocks_saving(self):
        page = self.page()
        page.goods.setChecked(False)
        self.path.write_text("{broken", encoding="utf-8")
        with patch("ui.auto_reply_policy_ui.save_auto_reply_policy") as write:
            self.assertFalse(page.save())
            write.assert_not_called()
        self.assertFalse(page.goods.isChecked())
        self.assertTrue(page.logistics.isChecked())
        self.assertFalse(page.save_button.isEnabled())
        self.assertIn("读取失败", page.status.text())
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{broken")

    def test_retry_after_read_failure_keeps_draft_until_saved_scope_is_verified(self):
        save_auto_reply_policy(logistics=True, presale=True, goods=True, config_store=self.store)
        original = self.path.read_bytes()
        for disk_changed in (False, True):
            with self.subTest(disk_changed=disk_changed):
                self.path.write_bytes(original)
                page = self.page()
                page.resize(320, 330)
                page.show()
                page.goods.setChecked(False)
                self.path.write_text("{broken", encoding="utf-8")
                self.assertFalse(page.save())
                self.assertFalse(page.save_button.isEnabled())
                self.assertEqual(page.reload_button.text(), "重新核对")
                self.app.processEvents()
                for control in (page.status, page.reload_button, page.save_button):
                    bounds = control.rect().translated(control.mapTo(page, QPoint()))
                    self.assertTrue(page.rect().contains(bounds))
                self.path.write_bytes(original)
                if disk_changed:
                    save_auto_reply_policy(logistics=False, presale=True, goods=True, config_store=self.store)
                before_retry = self.path.read_bytes()

                with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as question, \
                        patch("ui.auto_reply_policy_ui.save_auto_reply_policy") as write:
                    page.reload_button.click()
                    question.assert_not_called()
                    write.assert_not_called()

                self.assertFalse(page.goods.isChecked())
                self.assertTrue(page.logistics.isChecked())
                self.assertEqual(page.reload_button.text(), "重新读取")
                self.assertEqual(page.save_button.isEnabled(), not disk_changed)
                self.assertEqual(self.path.read_bytes(), before_retry)
                if disk_changed:
                    self.assertIn("其他操作已更新", page.status.text())
                    self.assertIn("普通物流咨询：关闭", page.saved_difference.text())
                else:
                    self.assertIn("未保存修改", page.status.text())
                page.close()

    def test_risk_notice_explains_native_reception_without_changing_shop_state(self):
        page = self.page()
        self.assertIn("未命中这些分类的咨询仍按其他接待规则判断", page.scope_note.text())
        self.assertIn("可能先回复", page.risk_note.text())
        self.assertIn("尝试生成待复核记录", page.risk_note.text())
        self.assertIn("命中全局转人工关键词", page.risk_note.text())
        self.assertIn("不生成自动回复，留给人工处理", page.risk_note.text())
        self.assertTrue(page.high.isHidden())
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertFalse(payload["native_shops"]["test-shop"]["armed"])

    def test_compact_resize_scroll_preserves_unsaved_choices_and_footer(self):
        page = self.page()
        before = self.path.read_bytes()
        page.resize(320, 250)
        page.show()
        page.logistics.setChecked(False)
        self.app.processEvents()
        self.assertGreater(page.settings_scroll.verticalScrollBar().maximum(), 0)
        page.settings_scroll.ensureWidgetVisible(page.risk_note)
        self.app.processEvents()
        self.assertTrue(page.save_button.isVisible())
        self.assertTrue(page.reload_button.isVisible())
        self.assertFalse(page.save_button.geometry().intersects(page.reload_button.geometry()))
        self.assertLessEqual(page.save_button.mapTo(page, QPoint()).y() + page.save_button.height(), page.height())
        compact_width = (page.reload_button.sizeHint().width() + page.save_button.sizeHint().width()
                         + page._footer_actions.spacing() + 56)
        page.resize(compact_width, 300)
        self.app.processEvents()
        self.assertLess(page.reload_button.y(), page.save_button.y())
        page.resize(800, 600)
        self.app.processEvents()
        self.assertEqual(page.reload_button.y(), page.save_button.y())
        self.assertFalse(page.logistics.isChecked())
        self.assertEqual(self.path.read_bytes(), before)

    def test_bad_json_blocks_initial_ui_and_cannot_be_overwritten_by_save(self):
        self.path.write_text("{broken", encoding="utf-8")
        page = self.page()
        self.assertFalse(page.save_button.isEnabled())
        self.assertFalse(page.logistics.isChecked())
        self.assertFalse(page.goods.isChecked())
        self.assertIn("读取失败", page.status.text())
        self.assertFalse(page.save())
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{broken")
