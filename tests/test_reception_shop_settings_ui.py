import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QSignalSpy, QTest
from PyQt6.QtWidgets import QApplication, QMenu, QMessageBox

from core.embedded_sessions import EmbeddedSessionRegistry
from core.reception_shop_settings import ReceptionShopSettingsError, ReceptionShopSettingsStore
from tests.test_reception_shop_settings import settings
from ui.reception_shop_settings import ReceptionShopSettingsUI


class ReceptionShopSettingsUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["shop-ai-settings-tests"])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.a = self.registry.create("douyin", "shop A")
        self.b = self.registry.create("pinduoduo", "shop B")
        self.unverified = self.registry.create("douyin", "unverified", legacy_account={"shop_id": "legacy-shop"})
        for session in (self.a, self.b):
            self.registry.bind_verified_identity(session["session_id"], {"success": True, "platform": session["platform"],
                "shop_id": "same-official-id", "user_id": "official-operator"})
        self.host = SimpleNamespace(registry=self.registry, current_session_id="", open_session=Mock(),
                                    auto_controller=Mock(), _disposed=False)
        self.path = Path(self.folder.name) / "reception_shop_settings.json"
        self.store = ReceptionShopSettingsStore(self.path)
        self.ui = ReceptionShopSettingsUI(self.host, store=self.store)
        self.changed = []
        self.ui.changed.connect(lambda *args: self.changed.append(args))
        self.registry_before = self.registry.path.read_bytes()

    def tearDown(self):
        self.ui.deleteLater()
        self.app.processEvents()

    def select(self, session):
        index = next((i for i in range(self.ui.shop_combo.count())
                      if self.ui.shop_combo.itemData(i) == (session["platform"], "same-official-id")), -1)
        self.assertGreater(index, 0)
        self.ui.shop_combo.setCurrentIndex(index)

    def target(self, session):
        index = next((i for i in range(self.ui.target_combo.count())
                      if self.ui.target_combo.itemData(i) == (session["platform"], "same-official-id")), -1)
        self.assertGreater(index, 0)
        self.ui.target_combo.setCurrentIndex(index)

    def test_only_verified_shops_are_selectable_and_no_selection_does_not_write_or_arm(self):
        self.assertEqual(self.ui.shop_combo.count(), 3)
        self.assertFalse(self.ui.save_button.isEnabled())
        self.assertFalse(self.ui.save_settings())
        self.assertFalse(self.path.exists())
        self.assertEqual(self.changed, [])
        self.host.open_session.assert_not_called()
        self.host.auto_controller.set_enabled.assert_not_called()
        self.assertEqual(self.registry.path.read_bytes(), self.registry_before)

    def test_open_shop_reception_targets_platform_and_official_scope_without_saving_a_draft(self):
        requested = QSignalSpy(self.ui.shop_reception_requested)
        self.assertFalse(self.ui.open_reception_button.isEnabled())
        self.select(self.b)
        self.ui.instructions_edit.setPlainText("拼多多草稿")
        self.select(self.a)
        self.ui.instructions_edit.setPlainText("飞鸽草稿")
        self.assertIn('抖音', self.ui.scope_label.text())
        self.assertIn('same-official-id', self.ui.scope_label.text())
        self.host.current_session_id = self.b["session_id"]
        self.ui.open_reception_button.click()
        self.assertEqual(len(requested), 1)
        sid, guard = requested[0]
        self.assertEqual(sid, self.a["session_id"])
        self.assertTrue(guard())
        self.select(self.b)
        self.assertFalse(guard())
        self.assertIn('拼多多', self.ui.scope_label.text())
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "拼多多草稿")
        self.select(self.a)
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "飞鸽草稿")
        self.assertFalse(guard())
        self.assertEqual(self.changed, [])
        self.assertFalse(self.path.exists())
        self.assertEqual(self.registry.path.read_bytes(), self.registry_before)
        self.host.auto_controller.set_enabled.assert_not_called()

    def test_shop_selector_reports_all_verified_shops_beyond_visible_popup_rows(self):
        combo = self.ui.shop_combo
        combo.setMaxVisibleItems(3)
        for index in range(3):
            session = self.registry.create("pinduoduo", f"shop {index}")
            self.registry.bind_verified_identity(session["session_id"], {
                "success": True, "platform": "pinduoduo",
                "shop_id": f"extra-{index}", "user_id": "official-operator",
            })
        self.assertTrue(self.ui.refresh_sessions())
        self.assertEqual(combo.count(), 6)
        self.assertEqual(combo.itemText(0), "请选择已核验官方店铺（5 家）")
        self.assertEqual(combo.accessibleDescription(), "可配置的已核验店铺：5 家")
        self.assertEqual(self.ui.refresh_button.text(), "刷新已核验店铺（5 家）")
        combo.setCurrentIndex(1)
        self.assertEqual(self.ui.refresh_button.text(), "刷新已核验店铺（5 家）")
        expected = {("douyin", "same-official-id"), ("pinduoduo", "same-official-id")}
        expected.update(("pinduoduo", f"extra-{index}") for index in range(3))
        self.assertEqual({combo.itemData(index) for index in range(1, combo.count())}, expected)
        with patch.object(self.ui, '_verified_sessions', side_effect=RuntimeError('read error')):
            self.assertFalse(self.ui.refresh_sessions())
        self.assertEqual(self.ui.refresh_button.text(), "刷新已核验店铺")
        self.assertEqual(combo.accessibleDescription(), "已核验店铺数量暂不可用")
        self.assertTrue(self.ui.refresh_sessions())
        self.assertEqual(self.ui.refresh_button.text(), "刷新已核验店铺（5 家）")

    def test_open_shop_candidates_passes_verified_platform_and_keeps_draft(self):
        requested = QSignalSpy(self.ui.shop_candidates_requested)
        self.assertFalse(self.ui.open_candidates_button.isEnabled())
        self.select(self.a)
        self.ui.instructions_edit.setPlainText("未保存的抖音草稿")
        self.ui.open_candidates_button.click()
        self.assertEqual(len(requested), 1)
        scope, current = requested[0]
        self.assertEqual(scope, ("douyin", "same-official-id"))
        self.assertTrue(current())
        self.select(self.b)
        self.assertFalse(current())
        self.select(self.a)
        self.assertFalse(current())
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "未保存的抖音草稿")
        self.assertEqual(self.changed, [])
        self.host.open_session.assert_not_called()

    def test_open_shop_reception_uses_explicit_choice_for_multiple_operators(self):
        alternate = self.registry.create("douyin", "shop A second account")
        self.registry.bind_verified_identity(alternate["session_id"], {
            "success": True, "platform": "douyin", "shop_id": "same-official-id", "user_id": "second-operator",
        })
        self.ui.refresh_sessions()
        self.select(self.a)
        requested = QSignalSpy(self.ui.shop_reception_requested)

        def choose(menu, _anchor):
            actions = menu.actions()
            self.assertEqual(len(actions), 2)
            return next(action for action in actions if "second-operator" in action.text())

        with patch.object(QMenu, "exec", choose):
            self.ui.open_reception_button.click()
        self.assertEqual(len(requested), 1)
        sid, guard = requested[0]
        self.assertEqual(sid, alternate["session_id"])
        self.assertTrue(guard())
        fresh = self.registry.get(sid)
        with patch.object(self.registry, "get", return_value={**fresh, "profile_dir": "another-profile"}):
            self.assertFalse(guard())
        self.assertEqual(self.changed, [])

    def test_account_menu_cannot_open_after_settings_shop_changes(self):
        alternate = self.registry.create("douyin", "shop A second account")
        self.registry.bind_verified_identity(alternate["session_id"], {
            "success": True, "platform": "douyin", "shop_id": "same-official-id", "user_id": "second-operator",
        })
        self.ui.refresh_sessions()
        self.select(self.a)
        requested = QSignalSpy(self.ui.shop_reception_requested)

        def choose_after_switch(menu, _anchor):
            self.select(self.b)
            self.select(self.a)
            return menu.actions()[1]

        with patch.object(QMenu, "exec", choose_after_switch):
            self.ui.open_reception_button.click()
        self.assertEqual(len(requested), 0)

    def test_open_case_source_uses_saved_selection_and_keeps_draft(self):
        self.ui._knowledge_source_loader = lambda: [
            {"internal_id": 11, "platform": "douyin", "shop_id": "same-official-id", "display_name": "本店案例"},
            {"internal_id": 12, "platform": "pinduoduo", "shop_id": "same-official-id", "display_name": "共享案例"},
        ]
        self.ui.refresh_sessions()
        self.select(self.a)
        self.ui.knowledge_source_combo.setCurrentIndex(2)
        self.assertIn("本店案例", self.ui.saved_source_label.text())
        self.assertIn("当前选择待保存", self.ui.saved_source_label.text())
        opened = QSignalSpy(self.ui.knowledge_source_requested)
        self.ui.open_source_button.click()
        self.assertEqual(opened[0][0][3], (11, "douyin", "same-official-id"))
        self.assertEqual(self.ui.knowledge_source_combo.currentData()["internal_shop_id"], 12)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.changed, [])
        self.assertTrue(self.ui.save_settings())
        self.assertIn("共享案例", self.ui.saved_source_label.text())
        self.ui.open_source_button.click()
        self.assertEqual(opened[1][0][3], (12, "pinduoduo", "same-official-id"))
        self.assertEqual(self.changed, [("douyin", "same-official-id")])

    def test_missing_or_ambiguous_case_source_has_no_default_route(self):
        reference = {"internal_shop_id": 19, "channel_name": "pinduoduo", "official_shop_id": "former-source"}
        self.store.save("douyin", "same-official-id", settings(knowledge_source=reference))
        self.ui._knowledge_source_loader = lambda: [
            {"internal_id": 11, "platform": "douyin", "shop_id": "same-official-id", "display_name": "同名甲"},
            {"internal_id": 12, "platform": "pinduoduo", "shop_id": "same-official-id", "display_name": "同名乙"},
            {"internal_id": 13, "platform": "pinduoduo", "shop_id": "same-official-id", "display_name": "同名丙"},
        ]
        self.ui.refresh_sessions()
        opened = QSignalSpy(self.ui.knowledge_source_requested)
        self.select(self.a)
        self.assertIn("来源待核验", self.ui.saved_source_label.text())
        self.ui.open_source_button.click()
        self.select(self.b)
        self.assertIn("多条本店记录", self.ui.saved_source_label.text())
        self.assertIn("需核对店铺归属", self.ui.knowledge_source_note.text())
        self.assertFalse(self.ui.open_products_button.isEnabled())
        self.assertTrue(self.ui.create_knowledge_button.isHidden())
        self.ui.open_source_button.click()
        self.assertEqual(len(opened), 0)

    def test_shop_products_use_own_verified_scope_when_cases_are_shared(self):
        rows = [
            {"internal_id": 11, "platform": "douyin", "shop_id": "same-official-id", "display_name": "同名店"},
            {"internal_id": 12, "platform": "pinduoduo", "shop_id": "same-official-id", "display_name": "同名店"},
        ]
        shared = {"internal_shop_id": 12, "channel_name": "pinduoduo", "official_shop_id": "same-official-id"}
        self.store.save("douyin", "same-official-id", settings(knowledge_source=shared))
        before = self.path.read_bytes()
        self.ui._knowledge_source_loader = lambda: rows
        self.ui.refresh_sessions()
        self.assertFalse(self.ui.open_products_button.isEnabled())
        self.select(self.a)
        self.ui.instructions_edit.setPlainText("未保存的本店草稿")
        products, cases = QSignalSpy(self.ui.shop_products_requested), QSignalSpy(self.ui.knowledge_source_requested)
        self.ui.open_products_button.click()
        self.ui.open_source_button.click()
        self.assertEqual(len(products), 1)
        self.assertEqual(len(cases), 1)
        request = products[0][0]
        self.assertEqual(request[3], (11, "douyin", "same-official-id"))
        self.assertEqual(cases[0][0][3], (12, "pinduoduo", "same-official-id"))
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "未保存的本店草稿")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.changed, [])

        rows.append({**rows[0], "internal_id": 13})
        self.ui.refresh_sessions()
        self.assertFalse(self.ui.open_products_button.isEnabled())
        self.assertFalse(self.ui.knowledge_source_route_is_current(request, product=True))

    def test_create_shop_knowledge_connects_both_case_entry_and_native_retrieval(self):
        from core.reception_reply_engine import _read_local_knowledge, list_shared_knowledge_sources
        from database.db_manager import DatabaseManager
        from database.knowledge_service import KnowledgeService
        from database.models import Account

        database = DatabaseManager(str(Path(self.folder.name) / "original.sqlite3"))
        self.addCleanup(database.engine.dispose)
        self.assertTrue(database.add_shop("pinduoduo", "same-official-id", "shop A", ""))
        self.ui._knowledge_source_loader = lambda: list_shared_knowledge_sources(session_factory=database.Session)
        self.ui.refresh_sessions()
        self.select(self.a)
        self.host.account_states = {self.a["session_id"]: "verified", self.b["session_id"]: "verified"}
        self.ui.instructions_edit.setPlainText("本店尚未保存的指令")
        self.ui.knowledge_source_combo.setCurrentIndex(1)
        shared_draft = self.ui.knowledge_source_combo.currentData()
        self.ui.resize(340, 535)
        self.ui.show()
        self.ui.settings_scroll.ensureWidgetVisible(self.ui.create_knowledge_button)
        self.app.processEvents()
        self.assertTrue(self.ui.create_knowledge_button.isVisible())
        self.assertEqual(self.ui.settings_scroll.horizontalScrollBar().maximum(), 0)
        self.assertIn("会建立空库", self.ui.saved_source_label.text())
        opened = QSignalSpy(self.ui.knowledge_source_requested)
        def resolve_during_creation(_service_type):
            button = self.ui.create_knowledge_button
            self.assertFalse(button.isEnabled())
            self.assertIn("正在创建本店知识库", button.accessibleDescription())
            return database

        with patch("ui.shop_knowledge_binding.container.get", side_effect=resolve_during_creation) as resolve:
            create_button = self.ui.create_knowledge_button
            create_button.setFocus(Qt.FocusReason.TabFocusReason)
            self.assertTrue(create_button.hasFocus())
            QTest.keyClick(create_button, Qt.Key.Key_Space)
            resolve.assert_called_once_with(DatabaseManager)
        shop = database.get_shop("douyin", "same-official-id")
        self.assertIsNotNone(shop)
        self.assertNotEqual(shop["id"], database.get_shop("pinduoduo", "same-official-id")["id"])
        self.assertIn("已建立本店知识库", self.ui.product_knowledge_status.text())
        self.assertIn("当前选择待保存", self.ui.saved_source_label.text())
        self.assertTrue(self.ui.create_knowledge_button.isHidden())
        self.assertTrue(self.ui.open_products_button.isEnabled())
        self.assertTrue(self.ui.open_products_button.hasFocus())
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "本店尚未保存的指令")
        self.assertEqual(self.ui.knowledge_source_combo.currentData(), shared_draft)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.changed, [])
        self.host.auto_controller.set_enabled.assert_not_called()
        self.ui.open_source_button.click()
        self.assertEqual(opened[0][0][3], (shop["id"], "douyin", "same-official-id"))
        with database.get_session() as session:
            self.assertEqual(session.query(Account).count(), 0)
        knowledge = KnowledgeService.__new__(KnowledgeService)
        knowledge.session_factory = database.Session
        knowledge.vector_retriever = None
        prompt = "这款衣服的面料是什么？"
        answer = "这款衣服的外层面料为纯棉斜纹布。"
        knowledge.add_customer_service(shop["id"], prompt, answer)
        self.assertIn(answer, _read_local_knowledge("douyin", "same-official-id", "", prompt,
                                                   session_factory=database.Session))
        self.assertNotIn(answer, _read_local_knowledge("pinduoduo", "same-official-id", "", prompt,
                                                      session_factory=database.Session))

        from ui.Knowledge_ui import KnowledgeUI
        from ui.product_knowledge_entry import ProductEntryDialog

        self.ui.open_products_button.click()
        with patch("ui.Knowledge_ui.container.get", return_value=knowledge), \
                patch("ui.Knowledge_ui.ProductSyncService"):
            products = KnowledgeUI()
        self.addCleanup(products.deleteLater)
        products._show_message = Mock()
        self.assertTrue(products.show_shop_products(opened[-1][0][3], request_current=lambda: True))
        self.assertEqual(products.current_shop_id, shop["id"])
        self.assertEqual(products.product_table.rowCount(), 0)
        goods_id = 7823123445012345678

        def enter_product(dialog):
            dialog.goods_id.setText(str(goods_id))
            dialog.goods_name.setText("纯棉斜纹衬衫")
            dialog.knowledge.setPlainText(answer)
            dialog.save_button.click()
            return dialog.result()

        with patch.object(ProductEntryDialog, "exec", enter_product):
            products.product_entry_btn.click()
        self.assertEqual(knowledge.get_product_by_goods_id(shop["id"], goods_id).extracted_content, answer)
        other_shop = database.get_shop("pinduoduo", "same-official-id")
        self.assertIsNone(knowledge.get_product_by_goods_id(other_shop["id"], goods_id))

    def test_saved_shared_cases_and_new_own_product_library_keep_independent_routes(self):
        from core.reception_reply_engine import list_shared_knowledge_sources
        from database.db_manager import DatabaseManager
        from database.models import Account, ProductKnowledge, Shop

        database = DatabaseManager(str(Path(self.folder.name) / "shared-and-product.sqlite3"))
        self.addCleanup(database.engine.dispose)
        self.assertTrue(database.add_shop("pinduoduo", "same-official-id", "共享案例店", ""))
        shared = database.get_shop("pinduoduo", "same-official-id")["id"]
        reference = {"internal_shop_id": shared, "channel_name": "pinduoduo",
                     "official_shop_id": "same-official-id"}
        self.store.save("douyin", "same-official-id", settings(knowledge_source=reference))
        saved_config = self.path.read_bytes()
        self.ui._knowledge_source_loader = lambda: list_shared_knowledge_sources(session_factory=database.Session)
        self.host.account_states = {self.a["session_id"]: "verified"}
        self.ui.refresh_sessions()
        self.select(self.a)
        self.ui.instructions_edit.setPlainText("未保存的商家指令")
        self.ui.knowledge_source_combo.setCurrentIndex(0)
        self.ui.resize(340, 540)
        self.ui.show()
        self.ui.settings_scroll.ensureWidgetVisible(self.ui.create_knowledge_button)
        self.app.processEvents()
        self.assertTrue(self.ui.create_knowledge_button.isVisible())
        self.assertTrue(self.ui.open_source_button.isVisible())
        self.assertTrue(self.ui.open_source_button.isEnabled())
        self.assertIn("已保存共享来源", self.ui.saved_source_label.text())
        self.assertIn("尚未建立", self.ui.product_knowledge_status.text())
        self.assertIn(self.ui.create_knowledge_button.text(), self.ui.product_knowledge_status.text())
        self.assertIn("案例继续使用已保存的共享来源", self.ui.product_knowledge_status.text())
        self.assertEqual(self.ui.settings_scroll.horizontalScrollBar().maximum(), 0)
        cases = QSignalSpy(self.ui.knowledge_source_requested)
        products = QSignalSpy(self.ui.shop_products_requested)
        self.ui.open_source_button.click()
        with patch("ui.shop_knowledge_binding.container.get", return_value=database) as resolve:
            self.ui.create_knowledge_button.click()
            resolve.assert_called_once_with(DatabaseManager)

        own = database.get_shop("douyin", "same-official-id")
        self.assertIsNotNone(own)
        self.assertNotEqual(own["id"], shared)
        self.assertIn("已建立本店知识库", self.ui.product_knowledge_status.text())
        self.assertTrue(self.ui.refresh_knowledge_sources())
        self.assertIn("本店产品知识库已关联", self.ui.product_knowledge_status.text())
        self.assertIn("案例仍使用已保存的共享来源", self.ui.product_knowledge_status.text())
        self.assertIn("共享案例店", self.ui.saved_source_label.text())
        self.assertIn("当前选择待保存", self.ui.saved_source_label.text())
        self.assertTrue(self.ui.create_knowledge_button.isHidden())
        self.assertTrue(self.ui.open_products_button.isVisible())
        self.ui.open_products_button.click()
        self.ui.open_source_button.click()
        self.assertEqual([entry[0][3] for entry in cases],
                         [(shared, "pinduoduo", "same-official-id")] * 2)
        self.assertEqual([entry[0][3] for entry in products],
                         [(own["id"], "douyin", "same-official-id")])
        self.assertEqual(self.path.read_bytes(), saved_config)
        self.assertEqual(self.registry.path.read_bytes(), self.registry_before)
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "未保存的商家指令")
        self.assertIsNone(self.ui.knowledge_source_combo.currentData())
        self.assertEqual(self.changed, [])
        self.host.auto_controller.set_enabled.assert_not_called()
        with database.get_session() as session:
            self.assertEqual(session.query(Shop).count(), 2)
            self.assertEqual(session.query(ProductKnowledge).count(), 0)
            self.assertEqual(session.query(Account).count(), 0)

    def test_create_product_library_blocks_if_saved_source_was_changed_elsewhere(self):
        reference = {"internal_shop_id": 12, "channel_name": "pinduoduo",
                     "official_shop_id": "same-official-id"}
        self.store.save("douyin", "same-official-id", settings(knowledge_source=reference))
        self.ui._knowledge_source_loader = lambda: [
            {"internal_id": 12, "platform": "pinduoduo", "shop_id": "same-official-id", "display_name": "共享案例"}
        ]
        self.host.account_states = {self.a["session_id"]: "verified"}
        self.ui.refresh_sessions()
        self.select(self.a)
        self.assertTrue(self.ui.create_knowledge_button.isEnabled())
        self.store.save("douyin", "same-official-id", settings(knowledge_source=None))
        self.ui.instructions_edit.setPlainText("仍在编辑")
        with patch("ui.reception_shop_settings.ensure_shop_knowledge") as create:
            self.assertFalse(self.ui.create_shop_knowledge())
        create.assert_not_called()
        self.assertIn("来源已变化", self.ui.product_knowledge_status.text())
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "仍在编辑")
        self.assertEqual(self.changed, [])

    def test_create_shop_knowledge_requires_live_verified_account(self):
        self.host.account_states = {self.a["session_id"]: "login_required"}
        self.ui._knowledge_source_loader = lambda: []
        self.ui.refresh_sessions()
        self.select(self.a)
        with patch("ui.reception_shop_settings.ensure_shop_knowledge") as create:
            self.assertFalse(self.ui.create_shop_knowledge())
            create.assert_not_called()
        self.assertIn("核验本店登录", self.ui.product_knowledge_status.text())

    def test_provisioning_rolls_back_changed_identity_and_deduplicates_concurrent_clicks(self):
        from database.db_manager import DatabaseManager
        from ui.shop_knowledge_binding import ensure_shop_knowledge

        database = DatabaseManager(str(Path(self.folder.name) / "provision.sqlite3"))
        self.addCleanup(database.engine.dispose)
        checks = iter((True, True, False))
        with patch("ui.shop_knowledge_binding.container.get", return_value=database):
            with self.assertRaisesRegex(ValueError, "knowledge shop changed"):
                ensure_shop_knowledge("douyin", "shop-official", "本店", scope_current=lambda: next(checks))
            self.assertIsNone(database.get_channel("douyin"))

            def provision():
                return ensure_shop_knowledge("douyin", "shop-official", "本店", scope_current=lambda: True)

            with ThreadPoolExecutor(max_workers=2) as pool:
                results = [pool.submit(provision) for _ in range(2)]
                left, right = (result.result(8) for result in results)
            self.assertEqual(left[0], right[0])
            self.assertEqual(sorted((left[1], right[1])), [False, True])
        self.assertEqual(len(database.get_shops_by_channel("douyin")), 1)

    def test_source_readback_rejects_an_externally_changed_setting(self):
        self.ui._knowledge_source_loader = lambda: [
            {"internal_id": 11, "platform": "douyin", "shop_id": "same-official-id", "display_name": "本店案例"},
        ]
        self.ui.refresh_sessions()
        self.select(self.a)
        self.assertTrue(self.ui.open_source_button.isEnabled())
        self.store.save("douyin", "same-official-id", settings(knowledge_source={
            "internal_shop_id": 12, "channel_name": "pinduoduo", "official_shop_id": "another-shop",
        }))
        opened = QSignalSpy(self.ui.knowledge_source_requested)
        self.ui.open_source_button.click()
        self.assertEqual(len(opened), 0)
        self.assertFalse(self.ui.open_source_button.isEnabled())
        self.assertIn("来源待核验", self.ui.saved_source_label.text())
        self.assertIn("来源待核验", self.ui.open_source_button.accessibleDescription())
        self.assertEqual(self.changed, [])

    def test_discard_confirmation_cannot_drop_same_numbered_store_draft_after_switch(self):
        self.select(self.b)
        self.ui.instructions_edit.setPlainText("拼多多草稿")
        self.select(self.a)
        self.ui.instructions_edit.setPlainText("抖音草稿")

        def confirm_after_switch(_parent, _title, message, *_buttons):
            self.assertIn('抖音', message)
            self.assertIn('same-official-id', message)
            self.select(self.b)
            return QMessageBox.StandardButton.Yes

        with patch('ui.reception_shop_settings.QMessageBox.question', side_effect=confirm_after_switch):
            self.ui._confirm_discard_current_draft()
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "拼多多草稿")
        self.select(self.a)
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "抖音草稿")
        self.assertFalse(self.path.exists())
        self.assertEqual(self.changed, [])

    def test_refresh_preserves_existing_copy_target_and_draft(self):
        self.select(self.a)
        self.target(self.b)
        self.ui.instructions_edit.setPlainText('尚未保存的指令')
        revision = self.ui._sessions_refresh_revision
        self.ui.refresh_button.click()
        self.assertEqual(self.ui._sessions_refresh_revision, revision + 1)
        self.assertEqual(self.ui.shop_combo.currentData(), ('douyin', 'same-official-id'))
        self.assertEqual(self.ui.target_combo.currentData(), ('pinduoduo', 'same-official-id'))
        self.assertEqual(self.ui.instructions_edit.toPlainText(), '尚未保存的指令')
        self.assertFalse(self.path.exists())
        self.assertEqual(self.changed, [])

    def test_reference_return_restores_the_original_platform_draft_and_scroll(self):
        self.ui.resize(360, 410)
        self.ui.show()
        self.select(self.b)
        self.ui.instructions_edit.setPlainText("拼多多草稿")
        self.select(self.a)
        self.ui.instructions_edit.setPlainText("抖音草稿")
        self.app.processEvents()
        scroll = self.ui.settings_scroll.verticalScrollBar()
        self.assertGreater(scroll.maximum(), 100)
        scroll.setValue(100)
        scope = ("douyin", "same-official-id")
        location = self.ui.prepare_reference_return(scope)
        self.assertEqual(location[:2], (scope, 100))
        self.assertIn("shop A", location[2])
        self.host.current_session_id = self.b["session_id"]
        scroll.setValue(0)

        self.assertTrue(self.ui.restore_reference_return(location, request_current=lambda: True))
        self.app.processEvents()
        self.assertEqual(self.ui.shop_combo.currentData(), scope)
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "抖音草稿")
        self.assertEqual(scroll.value(), 100)
        self.select(self.b)
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "拼多多草稿")
        self.assertFalse(self.path.exists())
        self.assertEqual(self.changed, [])

    def test_reference_return_keeps_the_draft_of_a_shop_that_lost_its_binding(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText("等待恢复的草稿")
        scope = ("douyin", "same-official-id")
        location = self.ui.prepare_reference_return(scope)
        self.registry.remove(self.a["session_id"])

        self.assertFalse(self.ui.restore_reference_return(location, request_current=lambda: True))
        self.assertIsNone(self.ui.shop_combo.currentData())
        self.assertFalse(self.ui.save_button.isEnabled())
        self.assertIn("保留原店铺草稿", self.ui.status_label.text())
        self.assertEqual(self.ui._drafts[scope]["instructions"], "等待恢复的草稿")
        self.assertFalse(self.path.exists())
        self.assertEqual(self.changed, [])

    def test_reference_return_does_not_overwrite_a_newer_shop_selection(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText("原店草稿")
        location = self.ui.prepare_reference_return(("douyin", "same-official-id"))
        self.select(self.b)
        self.ui.instructions_edit.setPlainText("当前店草稿")

        with patch.object(self.ui, "refresh_sessions", wraps=self.ui.refresh_sessions) as refresh:
            self.assertFalse(self.ui.restore_reference_return(location, request_current=lambda: True))
            refresh.assert_not_called()
        self.assertEqual(self.ui.shop_combo.currentData(), ("pinduoduo", "same-official-id"))
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "当前店草稿")
        self.select(self.a)
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "原店草稿")
        self.assertFalse(self.path.exists())

    def test_refresh_clears_copy_target_that_is_no_longer_verified(self):
        self.select(self.a)
        self.target(self.b)
        self.registry.remove(self.b['session_id'])
        self.ui.refresh_sessions()
        self.assertIsNone(self.ui.target_combo.currentData())
        self.assertFalse(self.ui.copy_button.isEnabled())
        self.assertFalse(self.path.exists())

    def test_refresh_keeps_target_changed_while_verified_list_is_read(self):
        self.select(self.a)
        self.target(self.b)
        original = self.ui._verified_sessions
        changed = []
        def read():
            if not changed:
                changed.append(True)
                self.target(self.a)
            return original()
        with patch.object(self.ui, '_verified_sessions', side_effect=read):
            self.ui.refresh_sessions()
        self.assertTrue(changed)
        self.assertEqual(self.ui.target_combo.currentData(), ('douyin', 'same-official-id'))
        self.assertFalse(self.ui.copy_button.isEnabled())
        self.assertFalse(self.path.exists())

    def test_refresh_keeps_shop_changed_during_list_read_and_both_drafts(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText('店 A 草稿')
        original = self.ui._verified_sessions
        changed = []
        def read():
            if not changed:
                changed.append(True)
                self.select(self.b)
                self.ui.instructions_edit.setPlainText('店 B 草稿')
            return original()
        with patch.object(self.ui, '_verified_sessions', side_effect=read):
            self.ui.refresh_sessions()
        self.assertEqual(self.ui.shop_combo.currentData(), ('pinduoduo', 'same-official-id'))
        self.assertEqual(self.ui.instructions_edit.toPlainText(), '店 B 草稿')
        self.select(self.a)
        self.assertEqual(self.ui.instructions_edit.toPlainText(), '店 A 草稿')
        self.assertFalse(self.path.exists())

    def test_newer_refresh_is_not_overwritten_by_older_list_result(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText('店 A 草稿')
        original = self.ui._verified_sessions
        entered = []
        def read():
            snapshot = original()
            if not entered:
                entered.append(True)
                third = self.registry.create('douyin', 'shop C')
                self.registry.bind_verified_identity(third['session_id'], {
                    'success': True, 'platform': 'douyin', 'shop_id': 'third-shop', 'user_id': 'operator'})
                self.ui.refresh_sessions()
            return snapshot
        with patch.object(self.ui, '_verified_sessions', side_effect=read):
            self.ui.refresh_sessions()
        scopes = [self.ui.shop_combo.itemData(i) for i in range(self.ui.shop_combo.count())]
        self.assertIn(('douyin', 'third-shop'), scopes)
        self.assertEqual(self.ui.instructions_edit.toPlainText(), '店 A 草稿')
        self.assertFalse(self.path.exists())

    def test_old_refresh_error_does_not_override_newer_success(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText('店 A 草稿')
        original = self.ui._verified_sessions
        entered = []
        def read():
            if not entered:
                entered.append(True)
                self.ui.refresh_sessions()
                raise RuntimeError('old read failed')
            return original()
        with patch.object(self.ui, '_verified_sessions', side_effect=read):
            self.ui.refresh_sessions()
        self.assertFalse(self.ui._load_failed)
        self.assertNotIn('列表读取失败', self.ui.status_label.text())
        self.assertEqual(self.ui.instructions_edit.toPlainText(), '店 A 草稿')
        self.assertFalse(self.path.exists())

    def test_locate_current_shop_does_not_switch_after_list_read_failure(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText('店 A 草稿')
        self.host.current_session_id = self.b['session_id']
        original = self.ui._verified_sessions
        calls = []
        def read():
            calls.append(True)
            if len(calls) == 1:
                raise RuntimeError('list unavailable')
            return original()
        with patch.object(self.ui, '_verified_sessions', side_effect=read):
            self.assertFalse(self.ui.select_current_shop())
        self.assertEqual(self.ui.shop_combo.currentData(), ('douyin', 'same-official-id'))
        self.assertEqual(self.ui.instructions_edit.toPlainText(), '店 A 草稿')
        self.assertTrue(self.ui._load_failed)
        self.assertFalse(self.ui.save_button.isEnabled())
        self.assertFalse(self.path.exists())

    def test_locate_current_shop_distinguishes_second_read_error_from_unverified(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText('店 A 草稿')
        self.host.current_session_id = self.b['session_id']
        with patch.object(self.ui, 'refresh_sessions', return_value=True), \
             patch.object(self.ui, '_verified_sessions', side_effect=RuntimeError('read error')):
            self.assertFalse(self.ui.select_current_shop())
        self.assertEqual(self.ui.shop_combo.currentData(), ('douyin', 'same-official-id'))
        self.assertEqual(self.ui.instructions_edit.toPlainText(), '店 A 草稿')
        self.assertIn('读取失败', self.ui.status_label.text())
        self.assertFalse(self.ui.save_button.isEnabled())

    def test_locate_does_not_override_new_selection_during_identity_read(self):
        self.select(self.a)
        original = self.ui._verified_sessions
        entered = []
        def read():
            if not entered:
                entered.append(True)
                self.select(self.b)
                self.ui.instructions_edit.setPlainText('店 B 草稿')
            return original()
        with patch.object(self.ui, 'refresh_sessions', return_value=True), \
             patch.object(self.ui, '_verified_sessions', side_effect=read):
            self.assertFalse(self.ui.select_current_shop(self.a['session_id']))
        self.assertEqual(self.ui.shop_combo.currentData(), ('pinduoduo', 'same-official-id'))
        self.assertEqual(self.ui.instructions_edit.toPlainText(), '店 B 草稿')
        self.assertFalse(self.path.exists())

    def test_explicit_shop_guard_prevents_old_selection_after_refresh(self):
        self.select(self.b)
        self.ui.instructions_edit.setPlainText('店 B 草稿')
        self.host.current_session_id = self.a['session_id']
        def refresh_and_switch(**_options):
            self.host.current_session_id = self.b['session_id']
            return True
        with patch.object(self.ui, 'refresh_sessions', side_effect=refresh_and_switch):
            self.assertFalse(self.ui.select_current_shop(
                self.a['session_id'], scope_guard=lambda: self.host.current_session_id == self.a['session_id']))
        self.assertEqual(self.ui.shop_combo.currentData(), ('pinduoduo', 'same-official-id'))
        self.assertEqual(self.ui.instructions_edit.toPlainText(), '店 B 草稿')
        self.assertFalse(self.path.exists())

    def test_locate_requires_current_identity_to_exist_in_displayed_list(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText('店 A 草稿')
        self.host.current_session_id = 'new-session'
        session = {'session_id': 'new-session', 'platform': 'douyin', 'shop_id': 'new-shop'}
        with patch.object(self.ui, 'refresh_sessions', return_value=True), \
             patch.object(self.ui, '_verified_sessions', return_value=[session]):
            self.assertFalse(self.ui.select_current_shop())
        self.assertEqual(self.ui.shop_combo.currentData(), ('douyin', 'same-official-id'))
        self.assertEqual(self.ui.instructions_edit.toPlainText(), '店 A 草稿')
        self.assertIn('刷新', self.ui.status_label.text())
        self.assertFalse(self.path.exists())

    def test_locate_does_not_report_success_if_target_settings_fail_to_load(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText('店 A 草稿')
        self.host.current_session_id = self.b['session_id']
        with patch.object(self.ui, 'refresh_sessions', return_value=True), \
             patch.object(self.store, 'get', side_effect=RuntimeError('read error')):
            self.assertFalse(self.ui.select_current_shop())
        self.assertTrue(self.ui._load_failed)
        self.assertFalse(self.ui.save_button.isEnabled())
        self.select(self.a)
        self.assertEqual(self.ui.instructions_edit.toPlainText(), '店 A 草稿')

    def test_compact_form_can_scroll_without_saving_or_losing_draft(self):
        self.select(self.a)
        self.ui.resize(480, 525)
        self.ui.show()
        self.ui.instructions_edit.setPlainText("尚未保存的店铺指令")
        self.app.processEvents()
        scroll = self.ui.settings_scroll
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        viewport = scroll.viewport()
        setup = self.ui.setup_button
        self.assertTrue(viewport.rect().contains(setup.mapTo(viewport, setup.rect().topLeft())))
        self.assertTrue(viewport.rect().contains(setup.mapTo(viewport, setup.rect().bottomRight())))
        self.assertFalse(scroll.isAncestorOf(self.ui.save_button))
        self.assertFalse(scroll.isAncestorOf(self.ui.status_label))
        selected = self.ui.shop_combo.currentData()
        for width in (320, 360, 480, 540, 720, 540):
            with self.subTest(width=width):
                self.ui.resize(width, 525)
                self.app.processEvents()
                self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
                self.assertEqual(self.ui.shop_combo.currentData(), selected)
                refresh = self.ui.refresh_button
                self.assertGreater(refresh.width(), refresh.fontMetrics().horizontalAdvance(refresh.text()))
                if width == 540:
                    combo = self.ui.shop_combo
                    self.assertIn('same-official-id', combo.currentText())
                    self.assertGreater(combo.width(), combo.fontMetrics().horizontalAdvance(combo.currentText()) + 35)
                button = self.ui.save_button
                self.assertGreaterEqual(button.height(), button.fontMetrics().height() + 8)
                self.assertTrue(self.ui.rect().contains(button.mapTo(self.ui, button.rect().bottomRight())))
        scroll.ensureWidgetVisible(self.ui.copy_button)
        self.app.processEvents()
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "尚未保存的店铺指令")
        self.assertFalse(self.path.exists())
        self.assertEqual(self.changed, [])
        self.host.auto_controller.set_enabled.assert_not_called()
        self.ui.hide()

    def test_compact_footer_keeps_wrapped_save_status_and_button_visible(self):
        self.select(self.a)
        self.ui.resize(460, 525)
        self.ui.show()
        status = self.ui.status_label
        status.setText("本店上次配置操作结果未确认；草稿保留，请先核对配置和接待状态，再选择放弃草稿并重读。")
        self.app.processEvents()
        self.assertGreaterEqual(status.height(), status.heightForWidth(status.width()))
        button = self.ui.save_button
        self.assertTrue(self.ui.rect().contains(button.mapTo(self.ui, button.rect().bottomRight())))

    def test_basic_copy_preserves_other_shop_data_and_emits_only_target_scope(self):
        from core.reception_service_profile import DEFAULT_PROFILE
        self.select(self.a)
        self.ui._service_profile = {**DEFAULT_PROFILE, "origins": ["广东仓"]}
        self.assertTrue(self.ui.save_settings())
        self.changed.clear()
        self.store.save("pinduoduo", "same-official-id", settings(knowledge_context="目标商品事实"))
        dialog = self.ui.build_basic_copy_dialog()
        self.addCleanup(dialog.deleteLater)
        dialog._select_all(True)
        self.assertTrue(dialog.copy())
        target = self.store.get("pinduoduo", "same-official-id")
        self.assertEqual(target["knowledge_context"], "目标商品事实")
        self.assertEqual(target["service_profile"]["origins"], ["广东仓"])
        self.assertEqual(self.changed, [("pinduoduo", "same-official-id")])
        self.assertEqual(self.registry.path.read_bytes(), self.registry_before)
        self.host.open_session.assert_not_called()
        self.host.auto_controller.set_enabled.assert_not_called()

    def test_basic_copy_rechecks_removed_target_and_unsaved_source(self):
        from core.reception_service_profile import DEFAULT_PROFILE
        self.select(self.a)
        self.ui._service_profile = {**DEFAULT_PROFILE}
        self.ui.save_settings()
        self.changed.clear()
        self.ui.instructions_edit.setPlainText("未保存指令")
        with self.assertRaises(ReceptionShopSettingsError):
            self.ui.build_basic_copy_dialog()
        self.ui.save_settings()
        self.changed.clear()
        dialog = self.ui.build_basic_copy_dialog()
        self.addCleanup(dialog.deleteLater)
        dialog._select_all(True)
        before = self.path.read_bytes()
        self.registry.remove(self.b["session_id"])
        self.assertFalse(dialog.copy())
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.changed, [])

    def test_basic_copy_rechecks_new_target_draft_before_writing(self):
        from core.reception_service_profile import DEFAULT_PROFILE
        self.select(self.a)
        self.ui._service_profile = {**DEFAULT_PROFILE}
        self.ui.save_settings()
        self.changed.clear()
        dialog = self.ui.build_basic_copy_dialog()
        self.addCleanup(dialog.deleteLater)
        dialog._select_all(True)
        before = self.path.read_bytes()
        self.ui._drafts[("pinduoduo", "same-official-id")] = settings(instructions="目标新草稿")
        self.assertFalse(dialog.copy())
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.changed, [])

    def test_wizard_copy_requires_saving_edited_fields_first(self):
        self.select(self.a)
        dialog = self.ui.build_setup_wizard()
        self.addCleanup(dialog.deleteLater)
        dialog.copy_callback = Mock(return_value=True)
        dialog.controls["origins"].setPlainText("新增仓库")
        self.assertFalse(dialog.copy_settings())
        dialog.copy_callback.assert_not_called()
        self.assertIn("先保存", dialog.status.text())
        self.assertFalse(self.path.exists())

    def test_six_step_cancel_and_save_preserve_drafts_and_target_scope(self):
        self.select(self.a)
        self.ui.knowledge_edit.setPlainText("原知识草稿")
        dialog = self.ui.build_setup_wizard()
        dialog.controls["origins"].setPlainText("广东仓")
        dialog.reject()
        dialog.deleteLater()
        self.assertFalse(self.path.exists())
        self.assertEqual(self.ui.knowledge_edit.toPlainText(), "原知识草稿")
        dialog = self.ui.build_setup_wizard()
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.pages.count(), 6)
        dialog.controls["origins"].setPlainText("浙江仓")
        dialog.controls["couriers"].setPlainText("中通\n顺丰")
        dialog.controls["shipping_time"].setCurrentText("48小时内")
        dialog.controls["insurance"].setCurrentIndex(2)
        dialog.set_step(5)
        self.assertIn("48小时内", dialog.summary.toPlainText())
        self.assertTrue(dialog.save())
        saved = self.store.get("douyin", "same-official-id")
        self.assertEqual(saved["service_profile"]["origins"], ["浙江仓"])
        self.assertFalse(saved["service_profile"]["insurance"])
        self.assertEqual(saved["knowledge_context"], "原知识草稿")
        self.assertEqual(self.changed, [("douyin", "same-official-id")])
        self.assertEqual(self.store.get("pinduoduo", "same-official-id"), {})
        self.select(self.b)
        self.select(self.a)
        self.assertTrue(self.ui.save_settings())
        self.assertEqual(self.store.get("douyin", "same-official-id")["service_profile"], saved["service_profile"])
        self.assertEqual(self.registry.path.read_bytes(), self.registry_before)
        self.host.auto_controller.set_enabled.assert_not_called()

    def test_setup_does_not_save_to_changed_scope_and_failure_keeps_form(self):
        self.select(self.a)
        dialog = self.ui.build_setup_wizard()
        self.addCleanup(dialog.deleteLater)
        dialog.controls["origins"].setPlainText("广东仓")
        dialog.set_step(5)
        self.select(self.b)
        self.assertFalse(dialog.save())
        self.assertFalse(self.path.exists())
        self.assertEqual(dialog.controls["origins"].toPlainText(), "广东仓")
        self.select(self.a)
        with patch.object(self.store, "save", side_effect=ReceptionShopSettingsError("disk")):
            self.assertFalse(dialog.save())
        self.assertFalse(self.path.exists())
        self.assertEqual(self.changed, [])

    def test_setup_conditional_fields_and_compact_navigation_remain_available(self):
        self.select(self.a)
        dialog = self.ui.build_setup_wizard()
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.controls["allowed_couriers"].isEnabled())
        dialog.controls["custom_courier"].setCurrentIndex(1)
        self.assertTrue(dialog.controls["allowed_couriers"].isEnabled())
        dialog.set_step(2)
        dialog.set_step(5)
        self.assertEqual(dialog.pages.currentIndex(), 2)
        self.assertIn("快递", dialog.status.text())
        dialog.controls["allowed_couriers"].setPlainText("顺丰")
        dialog.set_step(5)
        self.assertEqual(dialog.pages.currentIndex(), 5)
        self.assertIn("顺丰", dialog.summary.toPlainText())
        dialog.resize(720, 480)
        dialog.set_step(4)
        dialog.show()
        self.app.processEvents()
        self.assertGreater(dialog.pages.currentWidget().verticalScrollBar().maximum(), 0)
        self.assertLessEqual(dialog.next_button.geometry().bottom(), dialog.height())
        self.assertTrue(dialog.next_button.isVisible())
        dialog.reject()
        self.assertFalse(self.path.exists())

    def test_wizard_top_steps_fit_and_preserve_draft_on_navigation_and_cancel(self):
        from PyQt6.QtCore import QPoint, Qt
        from PyQt6.QtTest import QTest
        self.select(self.a)
        dialog = self.ui.build_setup_wizard()
        self.addCleanup(dialog.deleteLater)
        callback = Mock(return_value=True)
        dialog.save_callback = callback
        dialog.resize(720, 480)
        dialog.show()
        self.app.processEvents()
        dialog.controls['origins'].setPlainText('演示仓库')
        positions = [button.mapTo(dialog, QPoint()) for button in dialog.step_buttons]
        self.assertEqual(len({point.y() for point in positions}), 1)
        for i, (button, point) in enumerate(zip(dialog.step_buttons, positions)):
            self.assertGreaterEqual(point.x(), 0)
            self.assertLessEqual(point.x() + button.width(), dialog.width())
            self.assertTrue(button.isVisible())
            self.assertIn(str(i + 1), button.accessibleName())
            button.click()
            self.assertEqual(dialog.pages.currentIndex(), i)
            self.assertTrue(button.isChecked())
            self.assertEqual(dialog.controls['origins'].toPlainText(), '演示仓库')
        self.assertTrue(dialog.save_button.isVisible())
        self.assertLessEqual(dialog.save_button.mapTo(dialog, QPoint()).y() + dialog.save_button.height(), dialog.height())
        self.assertGreaterEqual(dialog.summary_card.width(), 350)
        self.assertTrue(dialog.summary.isReadOnly())
        self.assertIn('演示仓库', dialog.summary.toPlainText())
        dialog.step_buttons[1].setFocus()
        QTest.keyClick(dialog.step_buttons[1], Qt.Key.Key_Space)
        self.assertEqual(dialog.pages.currentIndex(), 1)
        dialog.reject()
        callback.assert_not_called()
        self.assertFalse(self.path.exists())
        self.assertEqual(self.changed, [])

    def test_finish_summary_card_displays_long_draft_without_saving(self):
        self.select(self.a)
        dialog = self.ui.build_setup_wizard()
        self.addCleanup(dialog.deleteLater)
        dialog.resize(720, 480)
        dialog.show()
        dialog.controls['origins'].setPlainText('\n'.join(
            f'演示仓库{i:02}' + '路' * 70 for i in range(20)))
        dialog.set_step(5)
        self.app.processEvents()
        self.assertEqual(dialog.pages.currentIndex(), 5)
        self.assertTrue(dialog.summary.isReadOnly())
        self.assertIn('演示仓库19', dialog.summary.toPlainText())
        self.assertGreater(dialog.summary.verticalScrollBar().maximum(), 0)
        self.assertTrue(dialog.save_button.isVisible())
        dialog.reject()
        self.assertFalse(self.path.exists())
        self.assertEqual(self.changed, [])

    def test_finish_background_is_decorative_and_missing_asset_falls_back(self):
        self.select(self.a)
        save = Mock(return_value=True)
        dialog = self.ui.build_setup_wizard()
        self.addCleanup(dialog.deleteLater)
        dialog.save_callback = save
        dialog.controls['origins'].setPlainText('演示仓库')
        dialog.set_step(5)
        page = dialog.pages.widget(5).widget()
        self.assertFalse(page._background.isNull())
        for width, height in ((720, 480), (1100, 780)):
            dialog.resize(width, height)
            dialog.show()
            self.app.processEvents()
            pixel = page.grab().toImage().pixelColor(5, page.height() - 5)
            self.assertLess(pixel.red(), 255)
            self.assertGreaterEqual(pixel.blue(), pixel.red())
            self.assertIn('演示仓库', dialog.summary.toPlainText())
            self.assertTrue(dialog.save_button.isVisible())
        dialog.reject()
        save.assert_not_called()
        self.assertFalse(self.path.exists())
        with patch('ui.reception_shop_setup.get_resource_path', return_value=self.path / 'missing.png'):
            fallback = self.ui.build_setup_wizard()
            self.addCleanup(fallback.deleteLater)
            fallback_save = Mock(return_value=True)
            fallback.save_callback = fallback_save
            fallback.controls['origins'].setPlainText('回退背景演示仓库')
            fallback.set_step(5)
            for width, height in ((720, 480), (1100, 780)):
                fallback.resize(width, height)
                fallback.show()
                self.app.processEvents()
                page = fallback.pages.widget(5).widget()
                self.assertTrue(page._background.isNull())
                pixel = page.grab().toImage().pixelColor(5, page.height() - 5)
                self.assertLess(pixel.red(), 255)
                self.assertGreater(pixel.blue(), pixel.red())
                self.assertIn('回退背景演示仓库', fallback.summary.toPlainText())
                self.assertTrue(fallback.save_button.isVisible())
            fallback.reject()
            fallback_save.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_style_cards_preview_locally_and_cancel_preserves_parent_draft(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText("未保存的商家草稿")
        dialog = self.ui.build_setup_wizard()
        self.addCleanup(dialog.deleteLater)
        dialog.set_step(1)
        replies = set()
        for style, button in dialog.style_buttons.items():
            button.click()
            self.assertEqual(dialog.style_combo.currentText(), style)
            self.assertEqual([name for name, item in dialog.style_buttons.items() if item.isChecked()], [style])
            replies.add(dialog.style_preview_reply.text())
            self.assertIn(style, dialog.style_preview_reply.accessibleName())
        self.assertEqual(len(replies), 13)
        self.assertEqual(dialog.style_preview_question.text(), "这个有货吗？")
        self.assertIn("不会发送", dialog.style_preview_note.text())
        self.assertFalse(self.path.exists())
        self.assertEqual(self.changed, [])
        dialog.reject()
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "未保存的商家草稿")
        self.assertEqual(self.ui.style_combo.currentText(), "简短自然")
        self.assertEqual(self.registry.path.read_bytes(), self.registry_before)
        self.host.open_session.assert_not_called()
        self.host.auto_controller.set_enabled.assert_not_called()

    def test_style_preview_preserves_length_and_saves_existing_fields_only(self):
        self.select(self.a)
        dialog = self.ui.build_setup_wizard()
        self.addCleanup(dialog.deleteLater)
        length = dialog.controls["reply_length"]
        self.assertEqual([length.itemData(i) for i in range(length.count())], ["", "精简", "适中", "自由"])
        for index in range(length.count()):
            length.setCurrentIndex(index)
            dialog.style_buttons["温柔型"].click()
            preview = dialog.style_preview_reply.text()
            dialog.set_step(2)
            dialog.set_step(1)
            self.assertEqual(length.currentIndex(), index)
            self.assertEqual(dialog.style_preview_reply.text(), preview)
        dialog.set_step(5)
        self.assertTrue(dialog.save())
        saved = self.store.get("douyin", "same-official-id")
        self.assertEqual(saved["reply_style"], "温柔型")
        self.assertEqual(saved["service_profile"]["reply_length"], "自由")
        self.assertNotIn("preview", saved)
        self.assertEqual(self.changed, [("douyin", "same-official-id")])
        self.assertEqual(self.store.get("pinduoduo", "same-official-id"), {})

    def test_style_preview_reflows_without_horizontal_scroll_or_saving(self):
        from PyQt6.QtWidgets import QBoxLayout
        self.select(self.a)
        dialog = self.ui.build_setup_wizard()
        self.addCleanup(dialog.deleteLater)
        dialog.set_step(1)
        dialog.show()
        for width, height, direction in (
                (960, 680, QBoxLayout.Direction.LeftToRight),
                (720, 480, QBoxLayout.Direction.TopToBottom)):
            dialog.resize(width, height)
            self.app.processEvents()
            scroll = dialog.pages.currentWidget()
            self.assertEqual(dialog.style_step.columns.direction(), direction)
            self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
            scroll.ensureWidgetVisible(dialog.style_preview_reply)
            self.app.processEvents()
            self.assertTrue(dialog.style_preview_reply.isVisible())
            self.assertTrue(dialog.next_button.isVisible())
            self.assertLessEqual(dialog.next_button.geometry().bottom(), dialog.height())
        dialog.reject()
        self.assertFalse(self.path.exists())
        self.assertEqual(self.changed, [])

    def test_length_slider_has_verified_three_stops_without_converting_unknown(self):
        self.select(self.a)
        dialog = self.ui.build_setup_wizard()
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.length_unconfigured.isChecked())
        self.assertFalse(dialog.length_slider.isEnabled())
        self.assertEqual(dialog.values()["reply_length"], "")
        self.assertEqual((dialog.length_slider.minimum(), dialog.length_slider.maximum()), (0, 2))
        dialog.length_unconfigured.setChecked(False)
        for index, expected in enumerate(("精简", "适中", "自由")):
            dialog.length_slider.setValue(index)
            self.assertEqual(dialog.values()["reply_length"], expected)
            self.assertEqual(dialog.length_value.text(), expected)
        dialog.length_unconfigured.setChecked(True)
        self.assertEqual(dialog.values()["reply_length"], "")
        self.assertFalse(dialog.length_slider.isEnabled())
        dialog.set_step(5)
        self.assertTrue(dialog.save())
        saved = self.store.get("douyin", "same-official-id")
        self.assertEqual(saved["service_profile"]["reply_length"], "")
        self.assertEqual(saved["reply_style"], "简短自然")

    def test_legacy_style_is_compatible_only_when_current_and_not_rewritten(self):
        from core.reception_shop_settings import LEGACY_REPLY_STYLES, REPLY_STYLES
        for style in LEGACY_REPLY_STYLES:
            with self.subTest(style=style):
                self.select(self.b)
                self.store.save("douyin", "same-official-id", settings(reply_style=style))
                self.ui._drafts.pop(("douyin", "same-official-id"), None)
                self.select(self.a)
                before = self.path.read_bytes()
                offered = [self.ui.style_combo.itemText(i) for i in range(self.ui.style_combo.count())]
                self.assertEqual(offered, [*REPLY_STYLES, style])
                dialog = self.ui.build_setup_wizard()
                self.addCleanup(dialog.deleteLater)
                self.assertEqual(tuple(dialog.style_buttons), REPLY_STYLES)
                self.assertEqual(dialog.style_combo.currentText(), style)
                self.assertTrue(dialog.legacy_style_button.isChecked())
                self.assertFalse(any(button.isChecked() for button in dialog.style_buttons.values()))
                dialog.style_buttons["专业型"].click()
                dialog.legacy_style_button.click()
                self.assertEqual(dialog.style_combo.currentText(), style)
                dialog.reject()
                self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.changed, [])

    def test_original_style_has_no_legacy_choice_and_preview_is_not_saved(self):
        from core.reception_shop_settings import REPLY_STYLES
        self.store.save("douyin", "same-official-id", settings(reply_style="专业型"))
        self.select(self.a)
        dialog = self.ui.build_setup_wizard()
        self.addCleanup(dialog.deleteLater)
        self.assertIsNone(dialog.legacy_style_button)
        self.assertEqual(dialog.style_combo.count(), 13)
        self.assertEqual(tuple(self.ui.style_combo.itemText(i) for i in range(self.ui.style_combo.count())), REPLY_STYLES)
        dialog.style_buttons["热情型"].click()
        self.assertIn("现货充足", dialog.style_preview_reply.text())
        dialog.set_step(5)
        self.assertNotIn("现货充足", dialog.summary.toPlainText())
        self.assertTrue(dialog.save())
        self.assertNotIn("现货充足", self.path.read_text(encoding="utf-8"))
        self.assertEqual(self.store.get("douyin", "same-official-id")["reply_style"], "热情型")

    def test_save_restores_exact_scope_values_and_emits_official_scope_without_changing_registry(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText("A instructions")
        self.ui.knowledge_edit.setPlainText("A verified fact")
        self.ui.style_combo.setCurrentText("温柔型")
        self.ui.prefix_edit.setText("您好，")
        self.assertTrue(self.ui.save_settings())
        self.assertEqual(self.changed, [("douyin", "same-official-id")])
        self.assertEqual(self.store.get("douyin", "same-official-id")["knowledge_context"], "A verified fact")
        self.assertEqual(self.store.get("douyin", "same-official-id")["reply_style"], "温柔型")
        self.assertEqual(self.store.get("pinduoduo", "same-official-id"), {})
        self.assertEqual(self.registry.path.read_bytes(), self.registry_before)
        self.host.open_session.assert_not_called()
        self.host.auto_controller.set_enabled.assert_not_called()

    def test_switching_and_native_current_scope_restore_unsaved_drafts_without_opening_a_page(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText("A unsaved draft")
        self.select(self.b)
        self.ui.instructions_edit.setPlainText("B unsaved draft")
        self.host.current_session_id = self.a["session_id"]
        self.assertTrue(self.ui.select_current_shop())
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "A unsaved draft")
        self.assertIn("未保存", self.ui.status_label.text())
        self.select(self.b)
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "B unsaved draft")
        self.assertFalse(self.path.exists())
        self.host.open_session.assert_not_called()

    def test_explicit_shop_route_superseded_during_read_keeps_current_draft(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText("原店草稿")
        selection_epoch = self.ui._selection_epoch
        current = True
        read = self.registry.list_sessions

        def read_after_route_changed():
            nonlocal current
            current = False
            return read()

        with patch.object(self.registry, "list_sessions", side_effect=read_after_route_changed):
            self.assertFalse(self.ui.select_current_shop(self.b["session_id"], scope_guard=lambda: current))
        self.assertEqual(self.ui.shop_combo.currentData(), ("douyin", "same-official-id"))
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "原店草稿")
        self.assertEqual(self.ui._selection_epoch, selection_epoch)
        self.assertFalse(self.path.exists())

    def test_copy_requires_explicit_verified_target_and_keeps_its_facts(self):
        self.store.save("douyin", "same-official-id", settings(instructions="source instruction", knowledge_context="source fact",
                                                             reply_prefix="您好，", reply_style="专业简洁"))
        self.store.save("pinduoduo", "same-official-id", settings(knowledge_context="target fact"))
        self.select(self.a)
        self.assertFalse(self.ui.copy_button.isEnabled())
        self.assertFalse(self.ui.copy_preferences())
        self.target(self.b)
        self.assertTrue(self.ui.copy_preferences())
        target = self.store.get("pinduoduo", "same-official-id")
        self.assertEqual(target["knowledge_context"], "target fact")
        self.assertEqual(target["instructions"], "source instruction")
        self.assertEqual(target["reply_prefix"], "您好，")
        self.assertEqual(self.changed, [("pinduoduo", "same-official-id")])
        self.assertEqual(self.registry.path.read_bytes(), self.registry_before)

    def test_copy_refuses_unsaved_source_or_target_instead_of_silently_overwriting_drafts(self):
        self.store.save("pinduoduo", "same-official-id", settings(instructions="B saved"))
        self.select(self.a)
        self.ui.instructions_edit.setPlainText("A unsaved")
        self.target(self.b)
        self.assertFalse(self.ui.copy_preferences())
        self.select(self.b)
        self.target(self.a)
        before = self.path.read_bytes()
        self.assertFalse(self.ui.copy_preferences())
        self.assertIn("目标店铺有未保存草稿", self.ui.status_label.text())
        self.assertEqual(self.path.read_bytes(), before)
        self.select(self.a)
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "A unsaved")
        self.assertEqual(self.changed, [])

    def test_registry_identity_revocation_rejects_save_and_current_unverified_does_not_fallback(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText("unsaved")
        self.host.current_session_id = self.unverified["session_id"]
        self.assertFalse(self.ui.select_current_shop())
        self.assertFalse(self.ui.save_button.isEnabled())
        self.select(self.a)
        with patch.object(self.registry, "list_sessions", return_value=[]):
            self.assertFalse(self.ui.save_settings())
        self.assertFalse(self.path.exists())
        self.assertEqual(self.changed, [])

    def test_store_failure_preserves_current_draft_and_never_emits_changed(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText("keep draft")
        with patch.object(self.store, "save", side_effect=ReceptionShopSettingsError("synthetic")):
            self.assertFalse(self.ui.save_settings())
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "keep draft")
        self.assertEqual(self.changed, [])
        self.assertFalse(self.path.exists())

    def test_failed_other_shop_load_does_not_cache_prior_shops_fields_as_its_draft(self):
        self.store.save("pinduoduo", "same-official-id", settings(instructions="B saved", knowledge_context="B fact"))
        self.select(self.a)
        self.ui.instructions_edit.setPlainText("A private draft")
        original_get = self.store.get

        def failed(platform, shop):
            if platform == "pinduoduo":
                raise ReceptionShopSettingsError("synthetic")
            return original_get(platform, shop)

        with patch.object(self.store, "get", side_effect=failed):
            self.select(self.b)
            self.assertFalse(self.ui.save_button.isEnabled())
            self.assertEqual(self.ui.instructions_edit.toPlainText(), "")
            self.select(self.a)
            self.assertEqual(self.ui.instructions_edit.toPlainText(), "A private draft")
        self.select(self.b)
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "B saved")
        self.assertEqual(self.ui.knowledge_edit.toPlainText(), "B fact")
        self.assertEqual(self.changed, [])
