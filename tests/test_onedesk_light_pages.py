# -*- coding: utf-8 -*-
"""OneDesk 三个轻页面 1:1 单元测试（aipowerusage/invitereward/contactus）。"""
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWidgets import QApplication, QLabel, QTableWidget  # noqa: E402

from ui.onedesk_light_pages import (  # noqa: E402
    ContactUsView, InviteRewardView, PowerUsageView,
)


class LightPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_power_usage_structure(self):
        view = PowerUsageView()
        labels = [w.text() for w in view.findChildren(QLabel)]
        self.assertIn("算力消耗明细", labels)
        self.assertIn("本页展示当前电脑记录；AI 回复发送成功扣费，卖点生成成功扣费。", labels)
        self.assertIn("暂无算力明细", " ".join(labels))
        table = view.findChildren(QTableWidget)[0]
        headers = [table.horizontalHeaderItem(i).text() for i in range(7)]
        self.assertEqual(headers, ["时间", "结果", "用途", "说明", "来源", "变动", "结余"])
        self.assertEqual([view.filter_combo.itemText(i) for i in range(6)],
                         ["全部用途", "回复成功", "发送失败", "商品学习",
                          "算力退回", "商品卖点美化"])

    def test_invite_reward_structure(self):
        view = InviteRewardView()
        labels = [w.text() for w in view.findChildren(QLabel)]
        self.assertIn("邀请有奖", labels)
        self.assertIn("奖励规则", labels)
        withdraw = view.withdraw_table
        headers = [withdraw.horizontalHeaderItem(i).text() for i in range(5)]
        self.assertEqual(headers, ["申请时间", "金额", "微信账号", "状态", "审核说明"])
        self.assertFalse(view.invite_link.isReadOnly() is False)

    def test_contact_us_structure(self):
        view = ContactUsView()
        labels = [w.text() for w in view.findChildren(QLabel)]
        self.assertIn("联系我们", labels)
        for card in ("商务咨询", "技术支持", "客户成功"):
            self.assertIn(card, labels)
        self.assertIn("联系方式", labels)
        self.assertIn("观潮客服助手面向电商客服场景", " ".join(labels))


if __name__ == "__main__":
    unittest.main()
