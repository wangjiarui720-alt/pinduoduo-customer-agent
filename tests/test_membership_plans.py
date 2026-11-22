# -*- coding: utf-8 -*-
"""套餐选择页（OneDesk 套餐页 1:1，50% 价 + 自定义额度）单元测试。"""
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWidgets import QApplication, QScrollArea  # noqa: E402

from ui.membership_plans import (  # noqa: E402
    CUSTOM_UNIT_PRICE, CUSTOM_MAX_UNITS, PLANS, PLAN_FEATURES,
    MembershipPlansView,
)


class MembershipPlansTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_four_columns(self):
        """3 个会员 + 1 个自定义额度，共四列（内置导航页，不弹窗）。"""
        self.assertEqual(len(PLANS), 3)
        view = MembershipPlansView()
        cards = [w for w in view.findChildren(object)
                 if w.__class__.__name__ == "_PlanCard"]
        self.assertEqual(len(cards), 3)
        customs = [w for w in view.findChildren(object)
                   if w.__class__.__name__ == "_CustomQuotaCard"]
        self.assertEqual(len(customs), 1)

    def test_narrow_window_can_scroll_to_all_plan_cards(self):
        view = MembershipPlansView()
        try:
            view.resize(500, 700)
            view.show()
            self.app.processEvents()
            scroll = view.findChild(QScrollArea, 'membership-plans-scroll')
            self.assertEqual(view.width(), 500)
            self.assertGreater(scroll.horizontalScrollBar().maximum(), 0)
            scroll.horizontalScrollBar().setValue(scroll.horizontalScrollBar().maximum())
            self.app.processEvents()
            custom = next(w for w in view.findChildren(object)
                          if w.__class__.__name__ == '_CustomQuotaCard')
            self.assertTrue(scroll.viewport().rect().intersects(
                custom.rect().translated(custom.mapTo(scroll.viewport(), custom.rect().topLeft()))))
        finally:
            view.close()
            view.deleteLater()

    def test_half_price(self):
        """折后价为原版 50%：99/1699/3399。"""
        prices = [p for _, _, p, _, _ in PLANS]
        self.assertEqual(prices, ["¥99 /月", "¥1699 /年", "¥3399 /年"])

    def test_recommended_is_pro(self):
        self.assertEqual([k for k, _, _, _, r in PLANS if r], ["pro"])

    def test_feature_lists_match_original(self):
        """功能清单：删深度驻场后 15/16/16 条；轻享版仅高级配置师未勾。"""
        self.assertEqual(len(PLAN_FEATURES["light"]), 15)
        self.assertEqual(len(PLAN_FEATURES["pro"]), 16)
        self.assertEqual(len(PLAN_FEATURES["enterprise"]), 16)
        for key, features in PLAN_FEATURES.items():
            self.assertFalse(any(t == "深度驻场" for _, t in features),
                             "%s 不应再展示深度驻场" % key)
        # 轻享版：仅高级配置师未勾选，其余全勾（含自动转接客服）；店铺 10 个
        self.assertTrue(all(ok for ok, t in PLAN_FEATURES["light"]
                            if t != "高级配置师"))
        self.assertFalse(any(ok for ok, t in PLAN_FEATURES["light"]
                             if t == "高级配置师"))
        self.assertTrue(any(ok for ok, t in PLAN_FEATURES["light"]
                            if t == "自动转接客服"))
        self.assertTrue(any(t == "店铺数量：10 个"
                            for _, t in PLAN_FEATURES["light"]))
        # 企业版高级配置师为勾选；专业版有该条目但为灰 ✗（原程序同款）
        self.assertTrue(any(ok for ok, t in PLAN_FEATURES["enterprise"]
                            if t == "高级配置师"))
        self.assertFalse(any(ok for ok, t in PLAN_FEATURES["pro"]
                             if t == "高级配置师"))

    def test_custom_quota_pricing(self):
        view = MembershipPlansView()
        customs = [w for w in view.findChildren(object)
                   if w.__class__.__name__ == "_CustomQuotaCard"]
        card = customs[0]
        self.assertEqual(CUSTOM_UNIT_PRICE, 50)
        self.assertEqual(CUSTOM_MAX_UNITS, 1000)
        card._units.setValue(3)
        self.assertEqual(card._order_summary(),
                         ("自定义额度 3 万次回复", "¥150",
                          {"kind": "custom_quota", "units_wan": 3,
                           "unit_price": 50}))
        self.assertIn("¥150", card._total_label.text())


if __name__ == "__main__":
    unittest.main()
