# -*- coding: utf-8 -*-
"""店铺绑定策略对话框（OneDesk 1:1 ShopReplyStrategyDialogWindow）单元测试。"""
import os
import sys
import tempfile
import unittest
import uuid
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWidgets import QApplication  # noqa: E402

from core.reception_reply_strategies import (  # noqa: E402
    ReceptionReplyStrategyStore,
)
from ui.shop_strategy_binding import (  # noqa: E402
    BOUND_EMPTY, BOUND_HEADER, FOOTER_NOTE, ORDINARY_EMPTY, ORDINARY_HEADER,
    ShopReplyStrategyDialog, split_ordinary_and_bound,
)


def _rule(**kwargs):
    base = {"id": str(uuid.uuid4()), "name": "策略", "enabled": False, "platform": "all",
            "shop_id": "", "keywords": ["发货"], "excluded_keywords": [],
            "priority": 0, "reply": "48小时内发出", "direct_reply": True,
            "goods_ids": [], "match_mode": "contains", "turn_scope": "any",
            "handoff": False}
    base.update(kwargs)
    return base


class SplitTests(unittest.TestCase):
    def test_ordinary_and_bound_split(self):
        ordinary, bound = split_ordinary_and_bound([
            _rule(id="a", name="通用"),
            _rule(id="b", name="本店", shop_id="123"),
            _rule(id="c", name="商品", goods_ids="g1"),
            _rule(id="d", name="其他平台", platform="douyin"),
        ], shop_id="123", platform="pinduoduo")
        self.assertEqual([r["id"] for r in ordinary], ["a"])
        self.assertEqual([r["id"] for r in bound], ["b", "c", "d"])


class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _store(self, rules):
        path = os.path.join(tempfile.mkdtemp(), "strategies.json")
        store = ReceptionReplyStrategyStore(path)
        for rule in rules:
            payload = dict(rule)
            payload["id"] = uuid.uuid4().hex
            store.save_rule(payload)
        return store

    def test_binding_preview_distinguishes_same_shop_id_on_other_platform(self):
        store = self._store([
            _rule(name="当前策略", shop_id="123", platform="pinduoduo", goods_ids=["101", "102"]),
            _rule(name="跨平台策略", shop_id="123", platform="douyin"),
        ])
        dialog = ShopReplyStrategyDialog(store, {"shop_id": "123", "platform": "pinduoduo"})
        self.addCleanup(dialog.deleteLater)
        from PyQt6.QtWidgets import QLabel
        labels = [w.text() for w in dialog.findChildren(QLabel)]
        self.assertIn("当前策略 · 本店 · 指定 2 项商品（未启用）", labels)
        self.assertIn("跨平台策略 · 其他平台（douyin） · 不限定商品（未启用）", labels)

    def test_long_strategy_name_is_available_without_expanding_dialog(self):
        name = "发货策略" * 15 + " <样例> & 物流"
        store = self._store([_rule(name=name)])
        dialog = ShopReplyStrategyDialog(store, {"shop_id": "123", "platform": "pinduoduo"})
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.app.processEvents()
        checkbox = dialog._checkboxes[0][1]
        self.assertEqual(dialog.width(), 420)
        self.assertEqual(checkbox.accessibleName(), name)
        self.assertIn("&lt;样例&gt; &amp; 物流", checkbox.toolTip())
        dialog.close()

    def test_lists_and_texts(self):
        store = self._store([_rule(id="a", name="通用策略"),
                             _rule(id="b", name="本店绑定", shop_id="348438542",
                                   platform="pinduoduo")])
        dialog = ShopReplyStrategyDialog(
            store, {"display_name": "姿兰店", "shop_id": "348438542",
                    "platform": "pinduoduo"})
        self.assertEqual(dialog.windowTitle(), "自动回复策略")
        from PyQt6.QtWidgets import QLabel
        labels = [w.text() for w in dialog.findChildren(QLabel)]
        self.assertIn(ORDINARY_HEADER, labels)
        self.assertIn(BOUND_HEADER, labels)
        self.assertIn(FOOTER_NOTE, labels)
        self.assertIn("姿兰店", labels)
        checkboxes = [w for w in dialog.findChildren(
            __import__("PyQt6.QtWidgets", fromlist=["QCheckBox"]).QCheckBox)]
        self.assertEqual(len(checkboxes), 1)          # 普通策略一行
        self.assertEqual(checkboxes[0].text(), "通用策略")
        # 空态不出现（两区都有内容）
        from PyQt6.QtWidgets import QLabel
        self.assertNotIn(ORDINARY_EMPTY,
                         [w.text() for w in dialog.findChildren(QLabel)])

    def test_empty_states(self):
        store = self._store([])
        dialog = ShopReplyStrategyDialog(
            store, {"display_name": "空店", "shop_id": "999",
                    "platform": "pinduoduo"})
        from PyQt6.QtWidgets import QLabel
        labels = [w.text() for w in dialog.findChildren(QLabel)]
        self.assertIn(ORDINARY_EMPTY, labels)
        self.assertIn(BOUND_EMPTY, labels)

    def test_same_name_binding_on_other_platform_does_not_block_current_shop(self):
        store = self._store([
            _rule(name="发货策略"),
            _rule(name="发货策略", shop_id="123", platform="douyin"),
        ])
        dialog = ShopReplyStrategyDialog(store, {"shop_id": "123", "platform": "pinduoduo"})
        self.addCleanup(dialog.deleteLater)
        _, checkbox = dialog._checkboxes[0]
        self.assertFalse(checkbox.isChecked())
        checkbox.setChecked(True)
        dialog._on_confirm()
        self.assertEqual(dialog.created, 1)
        platforms = {row["platform"] for row in store.list_rules() if row["shop_id"] == "123"}
        self.assertEqual(platforms, {"douyin", "pinduoduo"})

    def test_product_scoped_binding_does_not_count_as_whole_shop_binding(self):
        store = self._store([
            _rule(name="发货策略"),
            _rule(name="发货策略", shop_id="123", platform="pinduoduo", goods_ids=["101"]),
        ])
        dialog = ShopReplyStrategyDialog(store, {"shop_id": "123", "platform": "pinduoduo"})
        self.addCleanup(dialog.deleteLater)
        _, checkbox = dialog._checkboxes[0]
        self.assertFalse(checkbox.isChecked())
        checkbox.setChecked(True)
        dialog._on_confirm()
        self.assertEqual(dialog.created, 1)
        self.assertCountEqual(
            [row["goods_ids"] for row in store.list_rules() if row["shop_id"] == "123"],
            [[], ["101"]],
        )

    def test_confirm_creates_shop_binding(self):
        store = self._store([_rule(id="a", name="通用策略")])
        dialog = ShopReplyStrategyDialog(
            store, {"display_name": "姿兰店", "shop_id": "348438542",
                    "platform": "pinduoduo"})
        from PyQt6.QtWidgets import QCheckBox
        for box in dialog.findChildren(QCheckBox):
            box.setChecked(True)
        dialog._on_confirm()
        self.assertEqual(dialog.created, 1)
        names = [r["name"] for r in store.list_rules()]
        self.assertEqual(names.count("通用策略"), 2)
        binding = [r for r in store.list_rules() if r.get("shop_id") == "348438542"]
        self.assertEqual(len(binding), 1)
        self.assertFalse(binding[0]["enabled"])   # 绑定不等于生效

    def test_existing_binding_does_not_claim_both_same_named_sources(self):
        store = self._store([
            _rule(name="发货"),
            _rule(name="发货", reply="次日发出"),
            _rule(name="发货", shop_id="123", platform="pinduoduo"),
        ])
        dialog = ShopReplyStrategyDialog(store, {"shop_id": "123", "platform": "pinduoduo"})
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(len(dialog._checkboxes), 2)
        for _, checkbox in dialog._checkboxes:
            self.assertFalse(checkbox.isChecked())
            self.assertFalse(checkbox.isEnabled())
            self.assertIn("本店已有同名绑定", checkbox.toolTip())

    def test_two_new_same_named_sources_require_explicit_selection(self):
        store = self._store([_rule(name="发货"), _rule(name="发货", reply="次日发出")])
        dialog = ShopReplyStrategyDialog(store, {"shop_id": "123", "platform": "pinduoduo"})
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(len({checkbox.text() for _, checkbox in dialog._checkboxes}), 2)
        for rule, checkbox in dialog._checkboxes:
            self.assertIn(rule["id"], checkbox.toolTip())
            self.assertIn(rule["reply"], checkbox.toolTip())
        for _, checkbox in dialog._checkboxes:
            checkbox.setChecked(True)
        with patch.object(store, "save_rule") as save:
            dialog._on_confirm()
        save.assert_not_called()
        self.assertIn("同名策略", dialog._save_status.text())
        dialog._checkboxes[0][1].setChecked(False)
        dialog._on_confirm()
        binding = next(row for row in store.list_rules() if row["shop_id"] == "123")
        self.assertEqual(binding["reply"], dialog._checkboxes[1][0]["reply"])

    def test_partial_save_keeps_dialog_open_and_retry_skips_confirmed_binding(self):
        store = self._store([_rule(name="第一条"), _rule(name="第二条")])
        dialog = ShopReplyStrategyDialog(store, {"shop_id": "123", "platform": "pinduoduo"})
        self.addCleanup(dialog.deleteLater)
        for _, checkbox in dialog._checkboxes:
            checkbox.setChecked(True)
        real_save = store.save_rule
        first, second = [rule["name"] for rule, _ in dialog._checkboxes]

        def fail_second(payload):
            if payload["name"] == second:
                raise OSError("synthetic failure")
            return real_save(payload)

        with patch.object(store, "save_rule", side_effect=fail_second):
            dialog._on_confirm()
        self.assertEqual(dialog.created, 1)
        self.assertIn(second, dialog._save_status.text())
        with patch.object(store, "save_rule", wraps=real_save) as save:
            dialog._on_confirm()
        self.assertEqual(save.call_count, 1)
        self.assertEqual(save.call_args.args[0]["name"], second)
        self.assertEqual(dialog.created, 2)
        self.assertCountEqual([row["name"] for row in store.list_rules() if row["shop_id"] == "123"],
                              [first, second])

    def test_changed_shop_blocks_saving_checked_strategy(self):
        store = self._store([_rule(name="普通策略")])
        dialog = ShopReplyStrategyDialog(store, {"shop_id": "123", "platform": "pinduoduo"},
                                         scope_is_current=lambda: False)
        self.addCleanup(dialog.deleteLater)
        _, checkbox = dialog._checkboxes[0]
        checkbox.setChecked(True)
        with patch.object(store, "save_rule") as save:
            dialog._on_confirm()
        save.assert_not_called()
        self.assertTrue(checkbox.isChecked())
        self.assertIn("店铺身份已变化", dialog._save_status.text())

    def test_changed_source_blocks_all_new_bindings(self):
        store = self._store([_rule(name="第一条"), _rule(name="第二条")])
        dialog = ShopReplyStrategyDialog(store, {"shop_id": "123", "platform": "pinduoduo"})
        self.addCleanup(dialog.deleteLater)
        for _, checkbox in dialog._checkboxes:
            checkbox.setChecked(True)
        changed = dict(dialog._checkboxes[-1][0], reply="新内容")
        store.save_rule(changed)
        with patch.object(store, "save_rule") as save:
            dialog._on_confirm()
        save.assert_not_called()
        self.assertIn("源策略已变化", dialog._save_status.text())
        self.assertTrue(all(checkbox.isChecked() for _, checkbox in dialog._checkboxes))

    def test_confirm_preserves_checked_selection_when_read_fails(self):
        store = self._store([_rule(name="普通策略")])
        dialog = ShopReplyStrategyDialog(store, {"shop_id": "123", "platform": "pinduoduo"})
        self.addCleanup(dialog.deleteLater)
        _, checkbox = dialog._checkboxes[0]
        checkbox.setChecked(True)
        with patch.object(store, "list_rules", side_effect=OSError), patch.object(store, "save_rule") as save:
            dialog._on_confirm()
            save.assert_not_called()
        self.assertTrue(checkbox.isChecked())
        self.assertIn("无法重新读取", dialog._save_status.text())
        dialog._on_confirm()
        self.assertEqual(dialog.created, 1)

    def test_binding_an_enabled_source_creates_disabled_copy(self):
        store = self._store([_rule(name="已启用的普通策略", enabled=True)])
        dialog = ShopReplyStrategyDialog(store, {"shop_id": "123", "platform": "pinduoduo"})
        self.addCleanup(dialog.deleteLater)
        _, checkbox = dialog._checkboxes[0]
        checkbox.setChecked(True)
        dialog._on_confirm()
        by_shop = {row["shop_id"]: row for row in store.list_rules()}
        self.assertTrue(by_shop[""]["enabled"])
        self.assertFalse(by_shop["123"]["enabled"])

    def test_confirm_idempotent(self):
        store = self._store([_rule(id="a", name="通用策略")])
        dialog = ShopReplyStrategyDialog(
            store, {"display_name": "姿兰店", "shop_id": "348438542",
                    "platform": "pinduoduo"})
        for box in dialog._checkboxes:
            box[1].setChecked(True)
        dialog._on_confirm()
        self.assertEqual(dialog.created, 1)
        dialog2 = ShopReplyStrategyDialog(
            store, {"display_name": "姿兰店", "shop_id": "348438542",
                    "platform": "pinduoduo"})
        dialog2._on_confirm()
        self.assertEqual(dialog2.created, 0)      # 已存在同名绑定不重复创建
        self.assertEqual(len(store.list_rules()), 2)


if __name__ == "__main__":
    unittest.main()
