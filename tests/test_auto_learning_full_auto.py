# -*- coding: utf-8 -*-
"""自主学习全自动链路：默认开启、静默入库、人工回复经门禁可学习。

覆盖三件事：
1. 偏好文件缺失时默认开启，显式关闭持久化后重建仍关闭；
2. auto_learn_all_shops 全自动入库（consume 门禁 → batch_import → 标记），
   全程不得弹任何确认对话框；
3. 人工客服回复（human_replies 桥写入 assistant 行）与 AI 回复一样可被
   收割学习。
"""
import os
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QMessageBox

import ui.chat_learning_ui as module
from database.models import ChatRecord


def _make_service(session_factory):
    service = module.ChatRecordService.__new__(module.ChatRecordService)
    service.session_factory = session_factory
    return service


class AutoLearningFullAutoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        import sqlalchemy
        from sqlalchemy.orm import sessionmaker
        from sqlalchemy.pool import NullPool
        from database.models import Base

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.engine = sqlalchemy.create_engine(
            f"sqlite:///{Path(tmp.name) / 'db.sqlite3'}", poolclass=NullPool)
        Base.metadata.create_all(self.engine)
        self.session_factory = sessionmaker(bind=self.engine)
        self.addCleanup(self.engine.dispose)

        self.pref_path = Path(tmp.name) / "chat_learning_prefs.json"
        prefs = patch.object(module, "_AUTO_PREF_PATH", self.pref_path)
        prefs.start()
        self.addCleanup(prefs.stop)
        # 任何弹窗都意味着「自动」路径不再全自动。
        guard = patch.object(QMessageBox, "warning",
                             side_effect=AssertionError("auto path must stay silent"))
        guard.start()
        self.addCleanup(guard.stop)

    def _seed(self, rows, shop="955573324", platform="pinduoduo"):
        from database.models import Base  # noqa: F401
        with self.session_factory() as session:
            for role, text in rows:
                session.add(ChatRecord(shop_key=shop, shop_name="测试店",
                                       customer_uid="buyer-1", role=role,
                                       content=text, platform=platform,
                                       is_learned=False))
            session.commit()

    def test_pref_missing_defaults_to_enabled(self):
        self.assertFalse(self.pref_path.exists())
        self.assertTrue(module.ChatLearningUI._load_auto_pref(object()))

    def test_explicit_off_persists_across_rebuild(self):
        self.assertTrue(module.ChatLearningUI._save_auto_pref(object(), False))
        self.assertFalse(module.ChatLearningUI._load_auto_pref(object()))

    def _preference_page(self):
        with patch.object(module, "ChatRecordService") as records, \
             patch.object(module.container, "is_registered", return_value=False), \
             patch.object(module, "KnowledgeService"), \
             patch.object(module.QTimer, "singleShot"):
            records.return_value.get_shop_keys.return_value = []
            page = module.ChatLearningUI()
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.auto_learn_timer.stop)
        return page

    def test_failed_enable_keeps_learning_paused_until_retry_confirms(self):
        self.pref_path.write_text('{"auto_enabled": false}', encoding="utf-8")
        page = self._preference_page()
        before = self.pref_path.read_bytes()
        with patch.object(Path, "replace", side_effect=PermissionError("fixture")):
            page.auto_learn_switch.setChecked(True)

        self.assertFalse(page.auto_learn_switch.isChecked())
        self.assertFalse(page.auto_learn_timer.isActive())
        self.assertFalse(page.auto_pref_feedback.isHidden())
        self.assertIn("开启设置待核验", page.auto_pref_status.text())
        self.assertEqual(self.pref_path.read_bytes(), before)
        self.assertEqual(list(self.pref_path.parent.glob("*.tmp")), [])

        page.auto_pref_retry_btn.click()
        self.assertTrue(module.ChatLearningUI._load_auto_pref(object()))
        self.assertTrue(page.auto_learn_timer.isActive())
        self.assertTrue(page.auto_learn_switch.isChecked())
        self.assertTrue(page.auto_pref_feedback.isHidden())

    def test_failed_disable_stops_current_timer_and_can_persist_without_enabling(self):
        self.pref_path.write_text('{\n  "auto_enabled": true\n}\n', encoding="utf-8")
        before = self.pref_path.read_bytes()
        page = self._preference_page()
        self.assertEqual(self.pref_path.read_bytes(), before)
        self.assertTrue(page.auto_learn_timer.isActive())

        with patch.object(Path, "replace", side_effect=PermissionError("fixture")):
            page.auto_learn_switch.setChecked(False)
        self.assertFalse(page.auto_learn_switch.isChecked())
        self.assertFalse(page.auto_learn_timer.isActive())
        self.assertIn("关闭设置待核验", page.auto_pref_status.text())
        self.assertEqual(self.pref_path.read_bytes(), before)
        page.service.get_shop_keys.reset_mock()
        page._first_auto_learn()
        page.auto_learn_all_shops()
        page.service.get_shop_keys.assert_not_called()

        page.auto_pref_retry_btn.click()
        self.assertFalse(module.ChatLearningUI._load_auto_pref(object()))
        self.assertFalse(self._preference_page().auto_learn_timer.isActive())
        self.assertTrue(page.auto_pref_feedback.isHidden())

    def test_invalid_saved_preference_can_be_repaired_without_starting_learning(self):
        self.pref_path.write_text('{"auto_enabled": "false"}', encoding="utf-8")
        page = self._preference_page()
        self.assertFalse(page.auto_learn_switch.isChecked())
        self.assertFalse(page.auto_learn_timer.isActive())
        self.assertIn("读取自动学习设置失败", page.auto_pref_status.text())
        self.assertEqual(page.auto_pref_retry_btn.text(), "保存关闭")

        page.auto_pref_retry_btn.click()
        self.assertFalse(module.ChatLearningUI._load_auto_pref(object()))
        self.assertTrue(page.auto_pref_feedback.isHidden())

    def test_write_without_readback_does_not_start_automatic_learning(self):
        self.pref_path.write_text('{"auto_enabled": false}', encoding="utf-8")
        page = self._preference_page()
        with patch.object(module, "_read_saved_auto_pref", side_effect=PermissionError("fixture")):
            page.auto_learn_switch.setChecked(True)
        self.assertFalse(page.auto_learn_timer.isActive())
        self.assertFalse(page.auto_learn_switch.isChecked())
        self.assertIn("开启设置待核验", page.auto_pref_status.text())

    def test_auto_learn_silently_imports_and_marks_processed(self):
        self._seed([("customer", "这款什么面料"), ("assistant", "这款是涤纶面料，挺括不易变形。")])
        service = _make_service(self.session_factory)
        imported = {}

        class FakeKnowledge:
            def batch_import_customer_service(self, shop_id, rows):
                imported["shop_id"] = shop_id
                imported["rows"] = rows
                return len(rows), 0

        shop = type("ShopRow", (), {"id": 42})()
        ui = SimpleNamespace()
        ui.logger = module.get_logger("AutoLearnTest")
        ui.service = service
        ui.knowledge_service = FakeKnowledge()
        ui.current_shop_key = None
        ui._auto_learn_enabled = True
        ui.load_records = lambda: None  # UI 刷新不在本测试范围
        ui._find_shop_by_platform_id = lambda platform_id: shop
        ui._mark_fully_imported_pairs = (
            lambda pairs, row_count, success, skipped:
            module.ChatLearningUI._mark_fully_imported_pairs(
                ui, pairs, row_count, success, skipped))
        module.ChatLearningUI.auto_learn_all_shops(ui)

        self.assertEqual(imported["shop_id"], 42)
        self.assertEqual(len(imported["rows"]), 1)
        self.assertEqual(imported["rows"][0]["tags"], "自动学习")
        self.assertIn("什么面料", imported["rows"][0]["title"])
        # 消费过的行必须被标记，否则扫描窗口永远停在老记录上。
        remaining = service.get_learnable_pairs("955573324", limit=50)
        self.assertEqual(remaining, [])

    def test_auto_learn_skips_legacy_placeholder_shop_key(self):
        self._seed([("customer", "这款什么面料"), ("assistant", "涤纶。")], shop="shop")
        service = _make_service(self.session_factory)
        ui = SimpleNamespace()
        ui.logger = module.get_logger("AutoLearnTest")
        ui.service = service
        ui.knowledge_service = type("FakeKnowledge", (), {
            "batch_import_customer_service": lambda self, *a, **k: (_ for _ in ()).throw(
                AssertionError("placeholder shop must be skipped"))})()
        ui.current_shop_key = None
        ui._auto_learn_enabled = True
        module.ChatLearningUI.auto_learn_all_shops(ui)
        # 占位键 'shop' 显式跳过，记录保持未学习。
        self.assertEqual(len(service.get_learnable_pairs("shop", limit=10)), 1)

    def test_human_reply_rows_learn_as_assistant_pairs(self):
        """人工客服回复（human_replies 桥写入 assistant 行）与 AI 回复同权学习。"""
        self._seed([("customer", "可以发货吗"),
                    ("assistant", "人工客服回复：稍后为您安排。")])
        service = _make_service(self.session_factory)
        pairs, processed = service.consume_learnable_pairs("955573324", limit=10)
        self.assertEqual(len(pairs), 1)
        self.assertIn("人工客服回复", pairs[0]["answer"])
        self.assertEqual(processed, [])


if __name__ == "__main__":
    unittest.main()
