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

from PyQt6.QtWidgets import QApplication, QScrollArea  # noqa: E402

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
            _rule(id="b", name="本店", shop_id="123", platform="pinduoduo"),
            _rule(id="c", name="商品", goods_ids=["g1"]),
            _rule(id="d", name="其他平台", platform="douyin"),
            _rule(id="e", name="其他店铺", shop_id="456", platform="pinduoduo"),
            _rule(id="f", name="另一平台同号", shop_id="123", platform="douyin"),
            _rule(id="g", name="同平台通用商品", goods_ids=["g1"], platform="pinduoduo"),
            _rule(id="h", name="同平台普通", platform="pinduoduo"),
            _rule(id="i", name="另一平台通用商品", goods_ids=["g1"], platform="douyin"),
        ], shop_id="123", platform="pinduoduo")
        self.assertEqual([r["id"] for r in ordinary], ["a", "h"])
        self.assertEqual([r["id"] for r in bound], ["b", "c", "g"])


class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _store(self, rules):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = os.path.join(folder.name, "strategies.json")
        store = ReceptionReplyStrategyStore(path)
        for rule in rules:
            payload = dict(rule)
            payload["id"] = uuid.uuid4().hex
            store.save_rule(payload)
        return store

    def test_binding_preview_only_lists_rules_applicable_to_selected_shop(self):
        store = self._store([
            _rule(name="当前策略", shop_id="123", platform="pinduoduo", goods_ids=["101", "102"]),
            _rule(name="跨平台策略", shop_id="123", platform="douyin"),
            _rule(name="隔壁店策略", shop_id="456", platform="pinduoduo"),
            _rule(name="通用商品策略", goods_ids=["101"]),
        ])
        dialog = ShopReplyStrategyDialog(store, {"shop_id": "123", "platform": "pinduoduo"})
        self.addCleanup(dialog.deleteLater)
        from PyQt6.QtWidgets import QLabel
        labels = [w.text() for w in dialog.findChildren(QLabel)]
        self.assertIn("当前策略 · 本店 · 指定 2 项商品（未启用）", labels)
        self.assertIn("通用商品策略 · 通用 · 指定 1 项商品（未启用）", labels)
        self.assertFalse(any(name in label for name in ("跨平台策略", "隔壁店策略") for label in labels))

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
        checkbox.setChecked(True)
        checkbox.setFocus()
        for width in (420, 360, 420):
            dialog.resize(width, 520)
            self.app.processEvents()
            self.assertTrue(checkbox.hasFocus())
            self.assertTrue(checkbox.isChecked())
            self.assertIn("…", checkbox.text())
            self.assertTrue(all(area.horizontalScrollBar().maximum() == 0
                                for area in dialog.findChildren(QScrollArea)))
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
        destination = dialog.findChild(QLabel, "strategyBindingDestination")
        self.assertEqual(destination.text(), "拼多多 · 姿兰店 · 店铺 ID 末 48438542")
        self.assertIn("348438542", destination.accessibleDescription())
        self.assertIn("348438542", destination.toolTip())
        checkboxes = [w for w in dialog.findChildren(
            __import__("PyQt6.QtWidgets", fromlist=["QCheckBox"]).QCheckBox)]
        self.assertEqual(len(checkboxes), 1)          # 普通策略一行
        self.assertEqual(checkboxes[0].text(), "通用策略")
        # 空态不出现（两区都有内容）
        from PyQt6.QtWidgets import QLabel
        self.assertNotIn(ORDINARY_EMPTY,
                         [w.text() for w in dialog.findChildren(QLabel)])

    def test_initial_read_can_retry_in_place_only_for_the_original_shop(self):
        store = self._store([_rule(name="普通策略")])
        current = True
        with patch.object(store, "list_rules", side_effect=OSError("暂不可用")):
            dialog = ShopReplyStrategyDialog(store, {"shop_id": "123", "platform": "pinduoduo"},
                                             scope_is_current=lambda: current)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog._confirm_button.isEnabled())
        self.assertFalse(dialog._retry_button.isHidden())
        self.assertIn("策略读取失败", dialog.binding_notice)

        current = False
        with patch.object(store, "list_rules", wraps=store.list_rules) as read:
            dialog._retry_button.click()
            read.assert_not_called()
        self.assertFalse(dialog._confirm_button.isEnabled())
        self.assertIn("店铺身份已变化", dialog.binding_notice)

        current = True
        dialog._retry_button.click()
        self.assertTrue(dialog._retry_button.isHidden())
        self.assertTrue(dialog._confirm_button.isEnabled())
        self.assertEqual(len(dialog._checkboxes), 1)
        self.assertEqual(dialog.binding_notice, "")
        self.assertEqual(len(store.list_rules()), 1)

        _, checkbox = dialog._checkboxes[0]
        checkbox.setChecked(True)
        dialog._confirm_button.click()
        bound = [rule for rule in store.list_rules() if rule["shop_id"]]
        self.assertEqual([(rule["platform"], rule["shop_id"], rule["enabled"]) for rule in bound],
                         [("pinduoduo", "123", False)])

    def test_empty_states(self):
        foreign = [
            _rule(name="其他平台", platform="douyin"),
            _rule(name="其他店铺", shop_id="123", platform="pinduoduo"),
        ]
        from PyQt6.QtWidgets import QLabel
        for rules in ([], foreign):
            with self.subTest(has_foreign_rules=bool(rules)):
                dialog = ShopReplyStrategyDialog(
                    self._store(rules), {"display_name": "空店", "shop_id": "999",
                                         "platform": "pinduoduo"})
                self.addCleanup(dialog.deleteLater)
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
            self.assertIn("本店已有同名规则", checkbox.toolTip())

    def test_existing_copy_is_read_only_and_enabled_independently(self):
        store = self._store([
            _rule(name="发货时间"),
            _rule(name="发货时间", shop_id="123", platform="pinduoduo", enabled=True),
        ])
        dialog = ShopReplyStrategyDialog(store, {"shop_id": "123", "platform": "pinduoduo"})
        self.addCleanup(dialog.deleteLater)
        _, checkbox = dialog._checkboxes[0]
        self.assertTrue(checkbox.isChecked())
        self.assertFalse(checkbox.isEnabled())
        self.assertIn("本店已有", checkbox.accessibleName())
        self.assertIn("同内容规则", checkbox.toolTip())
        with patch.object(store, "save_rule", wraps=store.save_rule) as save:
            dialog._on_confirm()
        save.assert_not_called()
        self.assertEqual(dialog.created, 0)

    def test_same_name_different_content_needs_review_even_for_one_source(self):
        store = self._store([
            _rule(name="发货时间"),
            _rule(name="发货时间", shop_id="123", platform="pinduoduo", reply="先核对库存"),
        ])
        dialog = ShopReplyStrategyDialog(store, {"shop_id": "123", "platform": "pinduoduo"})
        self.addCleanup(dialog.deleteLater)
        _, checkbox = dialog._checkboxes[0]
        self.assertFalse(checkbox.isChecked())
        self.assertFalse(checkbox.isEnabled())
        self.assertIn("同名待核对", checkbox.accessibleName())

    def test_same_name_added_while_open_halts_entire_selection(self):
        store = self._store([_rule(name="第一条"), _rule(name="第二条")])
        dialog = ShopReplyStrategyDialog(store, {"shop_id": "123", "platform": "pinduoduo"})
        self.addCleanup(dialog.deleteLater)
        for _, checkbox in dialog._checkboxes:
            checkbox.setChecked(True)
        store.save_rule(dict(_rule(name="第二条", shop_id="123", platform="pinduoduo", reply="另外编辑的回复"),
                             id=uuid.uuid4().hex))
        before = store.list_rules()
        with patch.object(store, "save_rule", wraps=store.save_rule) as save:
            dialog._on_confirm()
        save.assert_not_called()
        self.assertEqual(store.list_rules(), before)
        self.assertNotEqual(dialog.result(), dialog.DialogCode.Accepted)
        self.assertIn("新增或修改了同名规则", dialog.binding_notice)
        self.assertTrue(all(checkbox.isChecked() for _, checkbox in dialog._checkboxes))

    def test_matching_copy_added_while_open_is_reported_without_duplicate_save(self):
        store = self._store([_rule(name="同内容策略")])
        dialog = ShopReplyStrategyDialog(store, {"shop_id": "123", "platform": "pinduoduo"})
        self.addCleanup(dialog.deleteLater)
        source, checkbox = dialog._checkboxes[0]
        checkbox.setChecked(True)
        store.save_rule(dict(source, id=uuid.uuid4().hex, shop_id="123", platform="pinduoduo"))
        with patch.object(store, "save_rule", wraps=store.save_rule) as save:
            dialog._on_confirm()
        save.assert_not_called()
        self.assertEqual(dialog.created, 0)
        self.assertEqual(dialog.result(), dialog.DialogCode.Accepted)
        self.assertIn("已有的同内容规则", dialog.binding_notice)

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

    def test_batch_stops_when_an_unwritten_source_changes_after_first_write(self):
        store = self._store([_rule(name="第一条"), _rule(name="第二条")])
        dialog = ShopReplyStrategyDialog(store, {"shop_id": "123", "platform": "pinduoduo"})
        self.addCleanup(dialog.deleteLater)
        for _, checkbox in dialog._checkboxes:
            checkbox.setChecked(True)
        second_rule = dialog._checkboxes[1][0]
        persist = store.save_rule

        def change_following_source(payload):
            saved = persist(payload)
            if payload["name"] == "第一条":
                persist(dict(second_rule, reply="重新编辑的内容"))
            return saved

        with patch.object(store, "save_rule", side_effect=change_following_source) as save:
            dialog._on_confirm()
        save.assert_called_once()
        self.assertEqual(dialog.created, 1)
        self.assertIn("源策略已变化", dialog._save_status.text())
        self.assertTrue(dialog._checkboxes[1][1].isChecked())
        self.assertEqual([row["name"] for row in store.list_rules() if row["shop_id"]], ["第一条"])

    def test_new_name_conflict_between_writes_preserves_other_edit(self):
        store = self._store([_rule(name="第一条"), _rule(name="第二条")])
        dialog = ShopReplyStrategyDialog(store, {"shop_id": "123", "platform": "pinduoduo"})
        self.addCleanup(dialog.deleteLater)
        for _, checkbox in dialog._checkboxes:
            checkbox.setChecked(True)
        external = dict(dialog._checkboxes[1][0], id=uuid.uuid4().hex, shop_id="123",
                        platform="pinduoduo", reply="另一窗口保存的口径")
        persist = store.save_rule

        def save_then_change_target(payload):
            saved = persist(payload)
            persist(external)
            return saved

        with patch.object(store, "save_rule", side_effect=save_then_change_target) as save:
            dialog._on_confirm()
        save.assert_called_once()
        matches = [rule for rule in store.list_rules()
                   if rule["shop_id"] == "123" and rule["name"] == "第二条"]
        self.assertEqual(matches, [external])
        self.assertEqual(dialog.created, 1)
        self.assertIn("同名规则「第二条」已变化", dialog.binding_notice)
        self.assertTrue(dialog._checkboxes[1][1].isChecked())

    def test_successful_return_without_written_row_is_not_confirmed(self):
        store = self._store([_rule(name="待绑定")])
        dialog = ShopReplyStrategyDialog(store, {"shop_id": "123", "platform": "pinduoduo"})
        self.addCleanup(dialog.deleteLater)
        dialog._checkboxes[0][1].setChecked(True)
        with patch.object(store, "save_rule", side_effect=lambda payload: payload) as save:
            dialog._on_confirm()
        save.assert_called_once()
        self.assertEqual(dialog.created, 0)
        self.assertEqual(dialog.result(), dialog.DialogCode.Rejected)
        self.assertIn("未查到", dialog._save_status.text())
        self.assertTrue(dialog._checkboxes[0][1].isChecked())

    def test_lost_response_and_first_read_are_reconciled_without_duplicate_write(self):
        store = self._store([_rule(name="待绑定")])
        dialog = ShopReplyStrategyDialog(store, {"shop_id": "123", "platform": "pinduoduo"})
        self.addCleanup(dialog.deleteLater)
        dialog._checkboxes[0][1].setChecked(True)
        persist = store.save_rule
        read = store.list_rules
        attempt_started = False

        def write_then_lose_response(payload):
            nonlocal attempt_started
            persist(payload)
            attempt_started = True
            raise OSError("synthetic response loss")

        def read_then_lose_result():
            if attempt_started:
                raise OSError("synthetic read failure")
            return read()

        with patch.object(store, "save_rule", side_effect=write_then_lose_response), \
             patch.object(store, "list_rules", side_effect=read_then_lose_result):
            dialog._on_confirm()
        self.assertEqual(dialog.created, 0)
        self.assertIn("待核验", dialog._save_status.text())
        with patch.object(store, "save_rule", wraps=persist) as save:
            dialog._on_confirm()
        save.assert_not_called()
        self.assertEqual(dialog.created, 1)
        self.assertEqual(dialog.result(), dialog.DialogCode.Accepted)
        self.assertEqual(sum(row["shop_id"] == "123" for row in store.list_rules()), 1)

    def test_changed_readback_is_neither_confirmed_nor_overwritten_on_retry(self):
        store = self._store([_rule(name="待绑定")])
        dialog = ShopReplyStrategyDialog(store, {"shop_id": "123", "platform": "pinduoduo"})
        self.addCleanup(dialog.deleteLater)
        dialog._checkboxes[0][1].setChecked(True)
        persist = store.save_rule

        def change_saved_scope(payload):
            return persist(dict(payload, shop_id="456"))

        with patch.object(store, "save_rule", side_effect=change_saved_scope):
            dialog._on_confirm()
        self.assertIn("待核验", dialog._save_status.text())
        with patch.object(store, "save_rule", wraps=persist) as save:
            dialog._on_confirm()
        save.assert_not_called()
        self.assertEqual(dialog.created, 0)
        self.assertEqual([row["shop_id"] for row in store.list_rules() if row["shop_id"]], ["456"])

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
