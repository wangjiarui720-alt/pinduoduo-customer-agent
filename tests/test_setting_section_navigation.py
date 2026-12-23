"""Settings section navigation uses existing editors, without business writes."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt, QTime
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel, QMessageBox

from config import Config
from core import reception_notifier
from ui.setting_ui import (SettingUI, _config_field_fingerprints, _llm_widget_fingerprints,
                           _other_widget_fingerprints, _read_verified_config_file)
REAL_SAVE = SettingUI.onSaveConfig


class SettingSectionNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.load = patch.object(SettingUI, "loadConfig")
        self.save = patch.object(SettingUI, "onSaveConfig")
        self.reset = patch.object(SettingUI, "onResetConfig")
        self.load_mock = self.load.start()
        self.save_mock = self.save.start()
        self.reset_mock = self.reset.start()
        self.page = SettingUI()
        snapshot = patch("ui.setting_ui._read_verified_config_file", return_value=("fixture", {}))
        snapshot.start()
        self.addCleanup(snapshot.stop)
        critical = patch.object(QMessageBox, "critical")
        critical_mock = critical.start()
        self.addCleanup(critical.stop)
        self.addCleanup(critical_mock.assert_not_called)
        # These tests exercise field-level validation after a verified load.
        self.page._settings_load_ok = True
        self.page._settings_disk_digest = "fixture"
        self.page._settings_llm_fingerprints = _llm_widget_fingerprints(
            self.page.llm_config_card, self.page.llm_fallback_config_card)
        self.page._settings_other_fingerprints = _other_widget_fingerprints(
            self.page.prompt_config_card, self.page.shipping_policy_card,
            self.page.business_hours_card, self.page.night_mode_card)
        self.page.resize(1050, 700)
        self.page.show()
        self.app.processEvents()

    def tearDown(self):
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()
        self.reset.stop()
        self.save.stop()
        self.load.stop()

    def test_message_notice_save_round_trip_preserves_unrelated_settings(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            initial = {"unrelated": {"keep": True}, "notifications": {"muted_shops": ["muted-fixture-shop"]}}
            path.write_text(json.dumps(initial), encoding="utf-8")
            fixture_config = Config(path, auto_create=False)
            card = self.page.cross_shop_notice_card
            model_draft = self.page.llm_config_card.model_name_edit
            model_draft.setText("未提交的跨分区模型草稿")
            card.setConfig(initial)
            card.set_saved_status(initial)
            pending_shop = "pending-fixture-shop"
            registry = Mock()
            registry.list_sessions.return_value = [{
                "platform": "pinduoduo", "shop_id": pending_shop, "display_name": "演示待静音店",
                "identity_verified": True,
            }]
            card.bind_registry(registry)
            self.page._settings_disk_digest, _ = _read_verified_config_file(fixture_config)
            self.page._settings_parity_fingerprints = _config_field_fingerprints(card.getConfig())
            card.sound_switch.setChecked(True)
            card.radio_realtime.setChecked(True)
            card._store_rows[pending_shop][2].click()
            registry.list_sessions.side_effect = OSError("synthetic read failure")
            card.refresh()
            summaries = [label.text() for label in card.findChildren(QLabel)]
            self.assertTrue(any("仍会随消息提醒保存" in text for text in summaries))
            with patch("ui.setting_ui.config", fixture_config), patch(
                "ui.setting_ui._read_verified_config_file", wraps=_read_verified_config_file
            ):
                card.save_btn.click()
            self.assertIn("已保存并核对", card.save_feedback.text())
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["unrelated"], {"keep": True})
            self.assertEqual(model_draft.text(), "未提交的跨分区模型草稿")
            self.assertNotIn(model_draft.text(), json.dumps(saved, ensure_ascii=False))
            self.assertEqual(saved["notifications"]["muted_shops"], ["muted-fixture-shop", pending_shop])
            self.assertTrue(card.mute_draft_status.isHidden())
            card.setConfig({})
            card.setConfig(saved)
            self.assertTrue(card.sound_switch.isChecked())
            self.assertTrue(card.radio_realtime.isChecked())
            reloaded = Config(path, auto_create=False)
            beep = Mock()
            sound = SimpleNamespace(MessageBeep=beep, MB_ICONASTERISK=1)
            with patch.dict(sys.modules, {"winsound": sound}), patch.object(
                reception_notifier, "_notified_keys", set()
            ):
                notify = reception_notifier.notify_new_buyer_message
                self.assertFalse(notify("douyin", "muted-fixture-shop", "m1", config_get=reloaded.get))
                self.assertFalse(notify("pinduoduo", pending_shop, "m3", config_get=reloaded.get))
                self.assertTrue(notify("douyin", "active-fixture-shop", "m2", config_get=reloaded.get))
                self.assertFalse(notify("douyin", "active-fixture-shop", "m2", config_get=reloaded.get))
            beep.assert_called_once_with(sound.MB_ICONASTERISK)

    def test_order_remark_and_review_sound_save_independently(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            initial = {"handoff_notify": {"voice_enabled": False, "order_note_enabled": False,
                                          "retained": True}}
            path.write_text(json.dumps(initial), encoding="utf-8")
            fixture = Config(path, auto_create=False)
            card = self.page.handoff_notify_card
            card.setConfig(initial)
            self.page._settings_disk_digest, _ = _read_verified_config_file(fixture)
            self.page._settings_parity_fingerprints = _config_field_fingerprints(card.getConfig())
            card.voice_switch.setChecked(True)
            card.note_switch.setChecked(True)
            with patch("ui.setting_ui.config", fixture), patch(
                "ui.setting_ui._read_verified_config_file", wraps=_read_verified_config_file
            ):
                card.note_save_btn.click()
                self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["handoff_notify"],
                                 {"voice_enabled": False, "order_note_enabled": True, "retained": True})
                self.assertTrue(card.voice_switch.isChecked())
                self.assertIn("已保存并核对", card.note_save_btn.accessibleDescription())
                card.save_btn.click()
                self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["handoff_notify"],
                                 {"voice_enabled": True, "order_note_enabled": True, "retained": True})
                self.assertIn("已保存并核对", card.save_btn.accessibleDescription())

    def test_navigation_reuses_cards_and_preserves_drafts_and_read_warning(self):
        page = self.page
        cards = tuple(card for _name, card in page._settings_sections)
        page.llm_config_card.api_base_edit.setText("https://example.invalid/draft")
        page.scene_prompt_config_card.presale_edit.setPlainText("未保存的场景草稿")
        page.scene_prompt_config_card.read_warning.setText("模拟读取失败")
        page.scene_prompt_config_card.read_warning.show()
        page._settings_nav_buttons[4].click()  # AI设置（锚定自动回复标识卡）
        self.app.processEvents()
        self.assertEqual(page._settings_nav_group.checkedId(), 4)
        first_card = page.auto_reply_mark_card
        self.assertTrue(first_card.rect().translated(
            first_card.mapTo(page._settings_scroll.viewport(),
                             first_card.rect().topLeft())
        ).intersects(page._settings_scroll.viewport().rect()))
        self.assertEqual(cards, tuple(card for _name, card in page._settings_sections))
        self.assertEqual(page.llm_config_card.api_base_edit.text(), "https://example.invalid/draft")
        self.assertEqual(page.scene_prompt_config_card.presale_edit.toPlainText(), "未保存的场景草稿")
        self.assertEqual(page.scene_prompt_config_card.read_warning.text(), "模拟读取失败")
        self.save_mock.assert_not_called()
        self.reset_mock.assert_not_called()
        self.load_mock.assert_called_once_with()

    def test_scene_prompt_keyboard_navigation_preserves_draft(self):
        page = self.page
        self.assertTrue(page.open_settings_section("更多功能"))
        card = page.scene_prompt_config_card
        editors = (card.presale_edit, card.insale_edit, card.aftersale_edit)
        self.assertEqual([editor.accessibleName() for editor in editors],
                         ["售前场景提示词", "售中场景提示词", "售后场景提示词"])
        editors[0].setPlainText("未保存的售前规则")
        editors[0].setFocus()
        self.app.processEvents()
        for current, following in zip(editors, editors[1:]):
            self.assertTrue(current.hasFocus())
            QTest.keyClick(current, Qt.Key.Key_Tab)
            self.app.processEvents()
            self.assertTrue(following.hasFocus())
        self.assertEqual(editors[0].toPlainText(), "未保存的售前规则")
        card.global_prompt_button.click()
        self.app.processEvents()
        self.assertTrue(page.prompt_config_card.instructions_edit.hasFocus())
        self.assertEqual(editors[0].toPlainText(), "未保存的售前规则")
        self.save_mock.assert_not_called()

    def test_password_login_shortcut_reveals_membership_without_opening_dialog(self):
        page = self.page
        card = page.password_change_card
        with patch("ui.setting_profile_cards.quota_client",
                   return_value=SimpleNamespace(logged_in=lambda: False)):
            for width in (320, 640, 1050):
                with self.subTest(width=width):
                    page.resize(width, 600)
                    page.open_settings_section("网络诊断")
                    page.open_settings_section("用户信息设置")
                    self.app.processEvents()
                    button = card.membership_button
                    self.assertTrue(button.isVisible())
                    button.setFocus()
                    self.app.processEvents()
                    viewport = page._settings_scroll.viewport()
                    bounds = button.rect().translated(button.mapTo(viewport, button.rect().topLeft()))
                    self.assertTrue(viewport.rect().contains(bounds), (viewport.rect(), bounds))
                    QTest.keyClick(button, Qt.Key.Key_Space)
                    self.assertEqual(page._settings_nav_group.checkedId(), page._section_index("更多功能"))
                    self.assertTrue(page.membership_card._action_button.hasFocus())
        self.save_mock.assert_not_called()

    def test_global_fallback_section_opens_existing_card_without_saving_draft(self):
        page = self.page
        card = page.global_fallback_card
        card.content_edit.setPlainText("未保存的兜底话术")
        page.open_settings_section("网络诊断")
        page.open_settings_section("全局兜底设置")
        self.app.processEvents()
        self.assertEqual(page._settings_nav_group.checkedId(),
                         page._section_index("全局兜底设置"))
        self.assertTrue(card.isVisible())
        self.assertTrue(card.visibleRegion().intersects(card.content_edit.geometry()))
        self.assertEqual(card.content_edit.toPlainText(), "未保存的兜底话术")
        self.save_mock.assert_not_called()

    def test_manual_scroll_updates_highlight_without_later_reposition(self):
        # 多页面结构（2026-11-14）：分区 = 独立页面；切页即选中，页内
        # 滚动不再改变选中分区，也没有后续重定位回调。
        page = self.page
        page._settings_nav_buttons[4].click()
        self.app.processEvents()
        self.assertEqual(page._settings_nav_group.checkedId(), 4)
        self.assertEqual(page._settings_stack.currentIndex(), 4)
        scroll = page._settings_scroll  # AI设置 独立页滚动区
        self.assertTrue(scroll.isAncestorOf(page.handoff_notify_card))
        bar = scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.app.processEvents()
        self.assertEqual(page._settings_nav_group.checkedId(), 4)
        value = bar.value()
        QTest.qWait(150)
        self.assertEqual(bar.value(), value)

    def test_manual_scroll_to_bottom_selects_last_section(self):
        # 原滚动到底自动选中末分区语义已由「点击末分区切换整页」替代；
        # 保留窗口尺寸循环与窄布局下导航按钮完整可见的契约。
        page = self.page
        for height in (400, 1000):
            page.resize(1050, height)
            self.app.processEvents()
            page._settings_nav_buttons[-1].click()
            self.app.processEvents()
            self.assertEqual(page._settings_nav_group.checkedId(),
                             len(page._settings_sections) - 1)
            self.assertEqual(page._settings_stack.currentIndex(),
                             len(page._settings_sections) - 1)

        page.resize(320, 700)
        page.llm_config_card.model_name_edit.setFocus()
        self.app.processEvents()
        page._settings_nav_buttons[-1].click()
        self.app.processEvents()
        selected = page._settings_nav_buttons[-1]
        top_left = selected.mapTo(page._settings_navigation.viewport(), selected.rect().topLeft())
        self.assertTrue(page._settings_navigation.viewport().rect().contains(top_left))
        self.assertTrue(page._settings_navigation.viewport().rect().contains(top_left + selected.rect().bottomRight()))

    def test_narrow_keyboard_navigation_and_wide_restoration(self):
        page = self.page
        card = page.membership_card
        page.llm_config_card.model_name_edit.setText("draft model")
        for width in (320, 480, 1050, 320):
            page.resize(width, 500)
            self.app.processEvents()
            button = page._settings_nav_buttons[-1]
            button.setFocus()
            self.app.processEvents()
            self.assertTrue(button.hasFocus())
            top_left = button.mapTo(page._settings_navigation.viewport(), button.rect().topLeft())
            self.assertTrue(page._settings_navigation.viewport().rect().contains(top_left))
            self.assertTrue(page._settings_navigation.viewport().rect().contains(top_left + button.rect().bottomRight()))
            QTest.keyClick(button, Qt.Key.Key_Space)
            self.app.processEvents()
            self.assertEqual(page._settings_nav_group.checkedId(),
                             len(page._settings_sections) - 1)
            # 多页面结构：Space 激活 = 切到末分区整页（滚动值断言随锚点
            # 语义移除，改为当前页索引）。
            self.assertEqual(page._settings_stack.currentIndex(),
                             len(page._settings_sections) - 1)
            self.assertIs(page._settings_sections[-1][1], card)
            QTest.keyClick(button, Qt.Key.Key_Home)
            self.assertTrue(page._settings_nav_buttons[0].hasFocus())
            self.assertEqual(page._settings_nav_group.checkedId(), 0)
            self.assertEqual(page._settings_stack.currentIndex(), 0)
            QTest.keyClick(page._settings_nav_buttons[0], Qt.Key.Key_End)
            self.assertTrue(button.hasFocus())
            self.assertEqual(page._settings_stack.currentIndex(), len(page._settings_sections) - 1)
            self.assertEqual(page.llm_config_card.model_name_edit.text(), "draft model")

    def test_save_validation_scrolls_to_scene_and_fallback_without_writes(self):
        page = self.page
        scroll = page._settings_scroll
        page.llm_config_card.setConfig({"api_key": "test", "model_name": "test"})
        page.scene_prompt_config_card._failed_scenes.add("insale")
        page.scene_prompt_config_card._refresh_read_warning()
        scene = page.scene_prompt_config_card
        for width in (1050, 320):
            page.resize(width, 700)
            self.app.processEvents()
            scroll.verticalScrollBar().setValue(0)
            with patch.object(scene, "validatePrompts", return_value=False), \
                    patch.object(scene, "savePrompts") as save_prompts, \
                    patch("ui.setting_ui.config.update") as update, \
                    patch.object(QMessageBox, "warning"):
                REAL_SAVE(page)
            update.assert_not_called()
            save_prompts.assert_not_called()
            # 多页面结构：校验聚焦 = 切到 更多功能 独立页 + 页内定位字段。
            self.assertEqual(page._settings_stack.currentIndex(), 8)
            page_scroll = page._settings_scroll  # 当前页（更多功能）
            retry = scene.retry_read_btn
            self.app.processEvents()
            retry_rect = retry.rect().translated(retry.mapTo(page_scroll.viewport(), retry.rect().topLeft()))
            self.assertTrue(page_scroll.viewport().rect().contains(retry_rect))
            self.assertTrue(retry.hasFocus())
            self.assertEqual(page._settings_nav_group.checkedId(), 8)  # 更多功能

        fallback = page.llm_fallback_config_card
        fallback.setConfig({"fallback": {"enabled": False, "api_key": "", "model_name": ""}})
        fallback.fallback_enabled_combo.setCurrentIndex(1)
        with patch.object(page.scene_prompt_config_card, "validatePrompts", return_value=True), \
                patch.object(page.scene_prompt_config_card, "savePrompts") as save_prompts, \
                patch("ui.setting_ui.config.update") as update, \
                patch.object(QMessageBox, "warning"):
            REAL_SAVE(page)
        update.assert_not_called()
        save_prompts.assert_not_called()
        field = fallback.fallback_api_key_edit
        fallback_scroll = page._settings_scroll  # 聚焦后已切到 更多功能 页
        self.assertEqual(page._settings_stack.currentIndex(), 8)
        point = field.mapTo(fallback_scroll.viewport(), field.rect().topLeft())
        self.assertTrue(field.rect().translated(point).intersects(fallback_scroll.viewport().rect()))
        self.assertTrue(field.hasFocus())

    def test_save_validation_focuses_existing_invalid_field_without_writes(self):
        page = self.page
        scene = page.scene_prompt_config_card
        draft = "保留未保存草稿"
        page.prompt_config_card.instructions_edit.setPlainText(draft)
        for which in ("api_key", "model", "origin", "hours", "presale", "carrier", "business", "night"):
            with self.subTest(which=which):
                page.llm_config_card.setConfig({"api_key": "test", "model_name": "test"})
                page.llm_fallback_config_card.setConfig({"fallback": {"enabled": False}})
                page.shipping_policy_card.setConfig({"shipping_policy": {"origin": "test", "dispatch_hours": 24,
                                                                                "presale_rule": "test", "carrier": "test"}})
                page.business_hours_card.start_time_picker.setTime(QTime(8, 0))
                page.business_hours_card.end_time_picker.setTime(QTime(23, 0))
                page.night_mode_card.start_time_picker.setTime(QTime(23, 0))
                page.night_mode_card.end_time_picker.setTime(QTime(8, 0))
                if which == "api_key":
                    field, expected = page.llm_config_card.api_key_edit, 8  # 更多功能
                    field.clear()
                elif which == "model":
                    field, expected = page.llm_config_card.model_name_edit, 8
                    field.clear()
                elif which in ("origin", "hours", "presale", "carrier"):
                    field = getattr(page.shipping_policy_card, {"origin": "origin_edit", "hours": "dispatch_hours_edit",
                                    "presale": "presale_rule_edit", "carrier": "carrier_edit"}[which])
                    expected = 3  # 通用设置
                    field.clear()
                elif which == "business":
                    field, expected = page.business_hours_card.start_time_picker, 3
                    page.business_hours_card.end_time_picker.setTime(QTime(8, 0))
                else:
                    field, expected = page.night_mode_card.start_time_picker, 8  # 更多功能
                    page.night_mode_card.end_time_picker.setTime(QTime(23, 0))
                page._settings_scroll.verticalScrollBar().setValue(0)
                with patch.object(scene, "validatePrompts", return_value=True), \
                        patch.object(scene, "savePrompts") as save_prompts, \
                        patch("ui.setting_ui.config.update") as update, \
                        patch.object(QMessageBox, "warning") as warning:
                    REAL_SAVE(page)
                self.app.processEvents()
                update.assert_not_called()
                save_prompts.assert_not_called()
                warning.assert_called_once()
                self.assertEqual(page._settings_nav_group.checkedId(), expected)
                point = field.mapTo(page._settings_scroll.viewport(), field.rect().topLeft())
                self.assertTrue(field.rect().translated(point).intersects(page._settings_scroll.viewport().rect()))
                self.assertEqual(page.prompt_config_card.instructions_edit.toPlainText(), draft)
                if which not in ("business", "night"):
                    self.assertTrue(field.hasFocus())


if __name__ == "__main__":
    unittest.main()
