# -*- coding: utf-8 -*-
"""店铺绑定策略对话框（OneDesk 1:1 ShopReplyStrategyDialogWindow）单元测试。"""
import os
import sys
import tempfile
import unittest
import uuid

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
