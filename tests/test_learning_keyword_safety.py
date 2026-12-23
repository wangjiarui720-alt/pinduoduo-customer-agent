"""Isolated asset-page construction and explicit learning/write boundaries."""
import json
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PyQt6.QtWidgets import QApplication
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from database.db_manager import DatabaseManager
from database.models import Channel, Keyword, Shop
from ui.chat_learning_ui import ChatLearningUI
from ui.keyword_ui import KeywordManagerWidget


class AssetPageSafetyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.db = object.__new__(DatabaseManager)
        self.db.engine = create_engine(f"sqlite:///{Path(self.folder.name) / 'assets.db'}")
        self.db.Session = sessionmaker(bind=self.db.engine, expire_on_commit=False)
        self.db.logger = Mock()
        Channel.metadata.create_all(self.db.engine, tables=[Channel.__table__, Shop.__table__, Keyword.__table__])
        with self.db.Session() as session:
            session.add_all([Channel(id=1, channel_name="pinduoduo"), Channel(id=2, channel_name="douyin")])
            session.commit()
        self.widgets = []
        # 自动学习偏好落盘必须隔离到临时目录，避免测试写 runtime/ 生产偏好。
        self.pref = Path(self.folder.name) / "chat_learning_prefs.json"
        pref_patch = patch("ui.chat_learning_ui._AUTO_PREF_PATH", self.pref)
        pref_patch.start()
        self.addCleanup(pref_patch.stop)

    def tearDown(self):
        for widget in self.widgets:
            timer = getattr(widget, "auto_learn_timer", None)
            if timer is not None:
                timer.stop()
            widget.close()
            widget.deleteLater()
        self.app.processEvents()
        self.db.engine.dispose()
        self.folder.cleanup()

    def shop(self, official_id="official-900", *, channel=1):
        with self.db.Session() as session:
            row = Shop(channel_id=channel, shop_id=official_id, shop_name="Synthetic shop")
            session.add(row)
            session.commit()
            return row.id

    def learning(self):
        records = Mock()
        records.get_shop_keys.return_value = [("official-900", "Synthetic")]
        records.list_records.return_value = []
        records.mark_learned.side_effect = lambda ids: len(set(ids))
        records.consume_learnable_pairs.return_value = ([
            {"question": "Question A", "answer": "Answer A", "record_ids": [11, 12, 13]},
            {"question": "Question B", "answer": "Answer B", "record_ids": [21, 22, 23]},
        ], [])
        knowledge = Mock()
        knowledge.get_session.side_effect = self.db.Session
        knowledge.batch_import_customer_service.return_value = (2, 0)
        with patch("ui.chat_learning_ui.ChatRecordService", return_value=records), \
                patch("ui.chat_learning_ui.container.is_registered", return_value=False), \
                patch("ui.chat_learning_ui.KnowledgeService", return_value=knowledge):
            widget = ChatLearningUI()
        self.widgets.append(widget)
        records.reset_mock()
        return widget, records, knowledge

    def keywords(self, manager=None):
        manager = manager or Mock(wraps=self.db)
        with patch("ui.keyword_ui.db_manager", manager):
            widget = KeywordManagerWidget()
        self.widgets.append(widget)
        return widget, manager

    def test_learning_defaults_on_and_explicit_off_persists_and_blocks_late_tick(self):
        widget, records, knowledge = self.learning()
        # 无偏好文件时默认开启：学习闭环不需要用户手动启动。
        self.assertTrue(widget.auto_learn_switch.isChecked())
        self.assertTrue(widget.auto_learn_timer.isActive())
        widget.auto_learn_switch.setChecked(False)
        self.assertFalse(widget.auto_learn_timer.isActive())
        self.assertEqual(json.loads(self.pref.read_text(encoding="utf-8"))["auto_enabled"], False)
        widget.auto_learn_all_shops()
        records.get_shop_keys.assert_not_called()
        knowledge.batch_import_customer_service.assert_not_called()

    def test_saved_off_preference_keeps_learning_off_after_reconstruction(self):
        self.pref.write_text(json.dumps({"auto_enabled": False}), encoding="utf-8")
        widget, records, _ = self.learning()
        self.assertFalse(widget.auto_learn_switch.isChecked())
        self.assertFalse(widget.auto_learn_timer.isActive())
        widget.auto_learn_all_shops()
        records.get_shop_keys.assert_not_called()

    def test_explicit_toggle_starts_timer_and_stopping_blocks_late_tick(self):
        widget, records, _ = self.learning()
        widget.auto_learn_switch.setChecked(False)
        widget.auto_learn_switch.setChecked(True)
        self.assertTrue(widget.auto_learn_timer.isActive())
        widget.auto_learn_switch.setChecked(False)
        self.assertFalse(widget.auto_learn_timer.isActive())
        widget.auto_learn_all_shops()
        records.get_shop_keys.assert_not_called()

    def test_shop_lookup_requires_unique_official_id_and_never_first_local_id(self):
        local_id = self.shop()
        widget, _, _ = self.learning()
        self.assertEqual(widget._find_shop_by_platform_id("official-900").id, local_id)
        for key in (None, "", "shop", "missing", str(local_id), "native-session-uuid"):
            self.assertIsNone(widget._find_shop_by_platform_id(key))
        self.shop(channel=2)
        self.assertIsNone(widget._find_shop_by_platform_id("official-900"))

    def test_auto_unknown_or_cross_channel_ambiguous_shop_never_imports_or_marks(self):
        self.shop()
        self.shop(channel=2)
        widget, records, knowledge = self.learning()
        records.get_shop_keys.return_value = [("missing", "Unknown"), ("official-900", "Ambiguous")]
        widget.auto_learn_switch.setChecked(True)
        widget.auto_learn_all_shops()
        knowledge.batch_import_customer_service.assert_not_called()
        records.mark_learned.assert_not_called()

    def test_auto_unique_full_import_marks_all_record_ids_without_two_per_pair_assumption(self):
        local_id = self.shop()
        widget, records, knowledge = self.learning()
        records.get_shop_keys.return_value = [("official-900", "Synthetic")]
        widget.auto_learn_switch.setChecked(True)
        widget.auto_learn_all_shops()
        self.assertEqual(knowledge.batch_import_customer_service.call_args.args[0], local_id)
        records.mark_learned.assert_called_once_with([11, 12, 13, 21, 22, 23])

    def test_auto_duplicate_skips_count_as_learned_and_unaccounted_counts_never_mark(self):
        self.shop()
        widget, records, knowledge = self.learning()
        records.get_shop_keys.return_value = [("official-900", "Synthetic")]
        widget.auto_learn_switch.setChecked(True)
        # 重复（skipped）= 同店铺同标题+内容已存在，属于已学到，必须标记，
        # 否则批内一行重复就会让整批记录原地打转（真实事故）。
        for result in ((1, 1), (0, 2)):
            with self.subTest(result=result):
                records.mark_learned.reset_mock()
                knowledge.batch_import_customer_service.return_value = result
                widget.auto_learn_all_shops()
                self.assertTrue(records.mark_learned.called)
        # 行数与结果对不上（部分落库未确认/计数非整数）时保留未学习。
        for result in ((1, 0), (True, 0), (0, 1)):
            with self.subTest(result=result):
                records.mark_learned.reset_mock()
                knowledge.batch_import_customer_service.return_value = result
                widget.auto_learn_all_shops()
                self.assertFalse(records.mark_learned.called)

    def test_auto_import_exception_never_marks_records(self):
        self.shop()
        widget, records, knowledge = self.learning()
        records.get_shop_keys.return_value = [("official-900", "Synthetic")]
        knowledge.batch_import_customer_service.side_effect = RuntimeError("synthetic failure")
        widget.auto_learn_switch.setChecked(True)
        widget.auto_learn_all_shops()
        records.mark_learned.assert_not_called()

    def test_manual_learning_button_remains_available_with_auto_off(self):
        self.shop()
        widget, records, knowledge = self.learning()
        widget.auto_learn_switch.setChecked(False)
        with patch("ui.chat_learning_ui.QMessageBox.information"):
            widget.learn_btn.click()
        self.assertFalse(widget.auto_learn_timer.isActive())
        knowledge.batch_import_customer_service.assert_called_once()
        records.mark_learned.assert_called_once_with([11, 12, 13, 21, 22, 23])

    def test_manual_partial_import_preserves_unlearned_records_but_duplicates_are_learned(self):
        self.shop()
        widget, records, knowledge = self.learning()
        # 重复跳过 = 已在知识库，记录应标记；部分落库未确认才保留未学习。
        with patch("ui.chat_learning_ui.QMessageBox.information") as notice:
            knowledge.batch_import_customer_service.return_value = (0, 2)
            widget.learn_from_records()
            self.assertTrue(records.mark_learned.called)
            self.assertNotIn("保留为未学习", notice.call_args.args[2])
        for result in ((1, 0),):
            with self.subTest(result=result), patch("ui.chat_learning_ui.QMessageBox.warning") as notice:
                records.mark_learned.reset_mock()
                knowledge.batch_import_customer_service.return_value = result
                widget.learn_from_records()
                records.mark_learned.assert_not_called()
                self.assertIn("保留为未学习", notice.call_args.args[2])

    def test_manual_import_reports_unconfirmed_record_marking_separately(self):
        self.shop()
        widget, records, knowledge = self.learning()
        records.mark_learned.side_effect = None
        records.mark_learned.return_value = 0
        with patch('ui.chat_learning_ui.QMessageBox.warning') as warn, patch(
                'ui.chat_learning_ui.QMessageBox.information') as success:
            widget.learn_from_records()
        knowledge.batch_import_customer_service.assert_called_once()
        records.mark_learned.assert_called_once()
        success.assert_not_called()
        self.assertIn('案例导入已确认', warn.call_args.args[2])
        self.assertIn('记录标记未能全部确认', warn.call_args.args[2])

    def test_manual_ambiguous_or_missing_shop_warns_without_writing(self):
        self.shop()
        self.shop(channel=2)
        widget, records, knowledge = self.learning()
        records.consume_learnable_pairs.return_value = ([], [90])
        for key in ("missing", "official-900"):
            widget.current_shop_key = key
            with patch("ui.chat_learning_ui.QMessageBox.warning") as notice:
                widget.learn_from_records()
                notice.assert_called_once()
                self.assertIn("无法确认聊天记录对应的唯一店铺", notice.call_args.args[2])
                self.assertIn("暂未写入知识库", notice.call_args.args[2])
                self.assertNotIn("账号管理", notice.call_args.args[2])
        knowledge.batch_import_customer_service.assert_not_called()
        records.consume_learnable_pairs.assert_not_called()
        records.mark_learned.assert_not_called()

    def test_manual_learning_discards_scan_when_selected_shop_changes(self):
        self.shop()
        widget, records, knowledge = self.learning()

        def switch_shop(_):
            widget.current_shop_key = 'other-shop'
            return [], [90]

        records.consume_learnable_pairs.side_effect = switch_shop
        with patch('ui.chat_learning_ui.QMessageBox.warning') as warn:
            widget.learn_from_records()
        self.assertIn('店铺已变化', warn.call_args.args[1])
        knowledge.batch_import_customer_service.assert_not_called()
        records.mark_learned.assert_not_called()

    def test_manual_shop_lookup_failure_warns_without_writing(self):
        widget, records, knowledge = self.learning()
        knowledge.get_session.side_effect = RuntimeError("synthetic database error")
        with patch("ui.chat_learning_ui.QMessageBox.warning") as notice:
            widget.learn_from_records()
            notice.assert_called_once()
            self.assertIn("无法确认聊天记录对应的唯一店铺", notice.call_args.args[2])
            self.assertIn("暂未写入知识库", notice.call_args.args[2])
        knowledge.batch_import_customer_service.assert_not_called()
        records.mark_learned.assert_not_called()

    def test_empty_keyword_page_never_seeds_database(self):
        widget, manager = self.keywords()
        self.assertEqual(widget.keywords_data, [])
        self.assertEqual(widget.table_widget.rowCount(), 0)
        manager.add_keyword.assert_not_called()
        self.assertEqual(self.db.get_all_keywords(), [])

    def test_keyword_initial_read_failure_is_empty_and_does_not_write(self):
        manager = Mock()
        manager.get_all_keywords.side_effect = RuntimeError("synthetic read failure")
        widget, _ = self.keywords(manager)
        self.assertEqual(widget.keywords_data, [])
        self.assertIn("读取失败", widget.stats_label.text())
        manager.add_keyword.assert_not_called()
        manager.update_keyword.assert_not_called()
        manager.delete_keyword.assert_not_called()

    def test_keyword_refresh_failure_preserves_previous_list_and_database(self):
        self.db.add_keyword("Existing")
        widget, manager = self.keywords()
        manager.get_all_keywords.side_effect = RuntimeError("synthetic read failure")
        with patch("ui.keyword_ui.db_manager", manager):
            widget.reloadKeywords()
        self.assertEqual(widget.keywords_data, [{"keyword": "Existing"}])
        self.assertEqual(widget.table_widget.rowCount(), 1)
        manager.add_keyword.assert_not_called()
        self.assertEqual([row["keyword"] for row in self.db.get_all_keywords()], ["Existing"])

    def test_explicit_manual_keyword_add_edit_and_delete_still_work(self):
        widget, manager = self.keywords()
        with patch("ui.keyword_ui.db_manager", manager), \
                patch("ui.keyword_ui.QInputDialog.getText", return_value=("Manual", True)), \
                patch("ui.keyword_ui.QMessageBox.information"):
            widget.onAddKeyword()
            self.assertTrue(widget.updateKeyword("Manual", "Edited"))
            self.assertTrue(widget.removeKeyword("Edited"))
        manager.add_keyword.assert_called_once_with("Manual")
        self.assertEqual(self.db.get_all_keywords(), [])


if __name__ == "__main__":
    unittest.main()
