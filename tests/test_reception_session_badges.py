import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QFont, QFontDatabase, QFontMetrics
from PyQt6.QtTest import QTest, QSignalSpy
from PyQt6.QtWidgets import QApplication, QStyleFactory, QToolButton

from ui.native_reception import _SessionFilterTabs


class SessionBadgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        # 像素墨迹测试必须固定 QStyle：windowsvista 的选中 tab 渐变背景
        # （#84B8E1 一带的浅蓝）会落入 label 的像素判定带（r<200 且
        # b-r>35），把选中页的形状背景误判成文字墨迹、破坏「label 与
        # badge 分离 ≥2px」断言（offscreen 无此渐变故通过）。Fusion 的
        # 选中 tab 无渐变背景，跨平台渲染一致。
        cls._previous_style = QApplication.style().objectName()
        QApplication.setStyle(QStyleFactory.create("Fusion"))
        if os.path.exists("C:/Windows/Fonts/msyh.ttc"):
            QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc")

    @classmethod
    def tearDownClass(cls):
        QApplication.setStyle(QStyleFactory.create(cls._previous_style))

    def setUp(self):
        self.tabs = _SessionFilterTabs()
        self.tabs.setExpanding(True)
        self.tabs.setFont(QFont("Microsoft YaHei", 9))
        self.tabs.setStyleSheet("""
            QTabBar::tab { color:#7F8C8D; background:transparent; padding:8px 4px;
                border-bottom:2px solid transparent; font-size:12px; }
            QTabBar::tab:selected { color:#4E6EF2; border-bottom:2px solid #4E6EF2; }
        """)
        for key, title in (("duty", "值班中"), ("verified", "已登录"), ("pending", "未通过核验")):
            index = self.tabs.addTab(title + " 0")
            self.tabs.setTabData(index, key)
            self.tabs.set_count(index, 0)
        self.tabs.resize(264, 40)
        self.tabs.show()
        self.app.processEvents()

    def tearDown(self):
        self.tabs.close()
        self.tabs.deleteLater()
        self.app.processEvents()

    def colored_pixels(self, index, target):
        image = self.tabs.grab().toImage()
        scale = image.devicePixelRatio()
        rect = self.tabs.tabRect(index)
        rgb = QColor(target)
        return sum(1 for x in range(round(rect.left() * scale), round((rect.right() + 1) * scale))
                   for y in range(round(rect.top() * scale), round((rect.bottom() + 1) * scale))
                   if image.pixelColor(x, y).red() == rgb.red()
                   and image.pixelColor(x, y).green() == rgb.green()
                   and image.pixelColor(x, y).blue() == rgb.blue())

    def test_badges_update_without_losing_full_accessible_count(self):
        self.assertEqual(self.colored_pixels(0, "#35BC78"), 0)
        for index, count in enumerate((1, 99, 1234)):
            title = ("值班中", "已登录", "未通过核验")[index]
            self.tabs.setTabText(index, f"{title} {count}")
            self.tabs.set_count(index, count)
        self.app.processEvents()
        self.assertGreater(self.colored_pixels(0, "#35BC78"), 0)
        self.assertGreater(self.colored_pixels(1, "#35BC78"), 0)
        self.assertGreater(self.colored_pixels(2, "#8493A4"), 0)
        self.assertEqual(self.tabs.tabText(2), "未通过核验 1234")
        self.assertEqual(self.tabs.accessibleTabName(2), "未通过核验 1234")
        self.assertEqual(self.tabs.tabData(2), "pending")
        self.tabs.setTabText(1, "已登录 0")
        self.tabs.set_count(1, 0)
        self.app.processEvents()
        self.assertEqual(self.colored_pixels(1, "#35BC78"), 0)
        self.assertEqual(self.tabs.tabText(1), "已登录 0")
        self.assertEqual(self.tabs.accessibleTabName(1), "已登录 0")

    def test_mouse_and_keyboard_still_select_original_tabs(self):
        self.tabs.setTabText(1, "已登录 2")
        self.tabs.set_count(1, 2)
        QTest.mouseClick(self.tabs, Qt.MouseButton.LeftButton, pos=self.tabs.tabRect(1).center())
        self.assertEqual(self.tabs.tabData(self.tabs.currentIndex()), "verified")
        self.tabs.setFocus()
        QTest.keyClick(self.tabs, Qt.Key.Key_Right)
        self.assertEqual(self.tabs.tabData(self.tabs.currentIndex()), "pending")

    def test_badge_and_label_have_separate_ink_at_scaled_sizes(self):
        self.tabs.setCurrentIndex(2)
        self.tabs.clearFocus()
        for index, count in enumerate((1, 99, 1234)):
            label = ("值班中", "已登录", "未通过核验")[index]
            self.tabs.setTabText(index, f"{label} {count}")
            self.tabs.set_count(index, count)
        self.app.processEvents()
        image = self.tabs.grab().toImage()
        scale = image.devicePixelRatio()
        for index in range(3):
            rect = self.tabs.tabRect(index)
            badge_color = QColor("#8493A4" if index == 2 else "#35BC78")
            badge_x, label_x = [], []
            for x in range(round(rect.left() * scale), round((rect.right() + 1) * scale)):
                for y in range(round(rect.top() * scale), round((rect.bottom() - 4) * scale)):
                    pixel = image.pixelColor(x, y)
                    r, g, b = pixel.red(), pixel.green(), pixel.blue()
                    if (r, g, b) == (badge_color.red(), badge_color.green(), badge_color.blue()):
                        badge_x.append(x)
                    elif index == 2 and r < 200 and b - r > 35:
                        label_x.append(x)
                    elif index != 2 and max(r, g, b) < 215 and max(r, g, b) - min(r, g, b) < 45:
                        label_x.append(x)
            self.assertTrue(badge_x, f"missing badge {index}")
            self.assertTrue(label_x, f"missing label {index}")
            self.assertGreaterEqual(min(badge_x) - max(label_x), round(2 * scale), index)

    def test_keyboard_focus_has_distinct_outline(self):
        self.tabs.setCurrentIndex(1)
        self.tabs.clearFocus()
        self.app.processEvents()
        before = self.colored_pixels(1, "#3D5BD6")
        self.tabs.setFocus(Qt.FocusReason.TabFocusReason)
        self.app.processEvents()
        self.assertTrue(self.tabs.hasFocus())
        self.assertGreater(self.colored_pixels(1, "#3D5BD6"), before)

    def test_long_pending_label_and_badge_fit_all_tabs_in_sidebar(self):
        for index, (title, count) in enumerate((("值班中", 1), ("已登录", 99), ("未通过核验", 1234))):
            self.tabs.setTabText(index, f"{title} {count}")
            self.tabs.set_count(index, count)
        self.app.processEvents()
        for index in range(3):
            title = self.tabs.tabText(index).rsplit(' ', 1)[0]
            count = self.tabs._counts[index]
            badge = '99+' if count > 99 else str(count)
            badge_font = QFont(self.tabs.font()); badge_font.setPixelSize(10); badge_font.setBold(True)
            badge_width = max(14, QFontMetrics(badge_font).horizontalAdvance(badge) + 4)
            required = self.tabs.fontMetrics().horizontalAdvance(title) + 8 + badge_width
            self.assertGreaterEqual(self.tabs.tabRect(index).width(), required)
            self.assertTrue(self.tabs.rect().contains(self.tabs.tabRect(index)))


    def test_large_counts_fit_and_keep_complete_accessibility(self):
        for count in (0,1,99,100,999,999999):
            for index,title in enumerate(("值班中","已登录","未通过核验")):
                self.tabs.setTabText(index, f"{title} {count}")
                self.tabs.set_count(index,count)
            self.app.processEvents()
            for index,title in enumerate(("值班中","已登录","未通过核验")):
                badge = "" if count == 0 else str(count) if count < 100 else "99+"
                badge_font=QFont(self.tabs.font());badge_font.setPixelSize(10);badge_font.setBold(True)
                width=max(14,QFontMetrics(badge_font).horizontalAdvance(badge)+4) if badge else 0
                self.assertEqual(self.tabs.accessibleTabName(index),f"{title} {count}")
                rect=self.tabs.tabRect(index)
                self.assertTrue(self.tabs.rect().contains(rect), (count,index,rect,self.tabs.rect()))
                self.assertGreaterEqual(rect.width(),self.tabs.fontMetrics().horizontalAdvance(title)+(8 if badge else 0)+width)
            self.tabs.setCurrentIndex(1)
            self.assertEqual(self.tabs.tabData(self.tabs.currentIndex()),"verified")

    def test_count_alone_redraws_and_fits(self):
        self.tabs.setCurrentIndex(1)
        spy=QSignalSpy(self.tabs.currentChanged)
        self.tabs.set_count(2,999)
        self.app.processEvents()
        badge_font=QFont(self.tabs.font());badge_font.setPixelSize(10);badge_font.setBold(True)
        width=max(14,QFontMetrics(badge_font).horizontalAdvance("99+")+4)
        required=self.tabs.fontMetrics().horizontalAdvance("未通过核验")+8+width
        self.assertGreaterEqual(self.tabs.tabRect(2).width(),required)
        self.assertEqual(self.tabs.currentIndex(),1)
        self.assertEqual(len(spy),0)

    def test_same_count_keeps_user_scroll_and_current_selection(self):
        self.tabs.resize(120,40)
        titles=("值班中","已登录","未通过核验")
        for index,title in enumerate(titles):
            self.tabs.setTabText(index,f"{title} 999")
            self.tabs.set_count(index,999)
        self.tabs.setCurrentIndex(0);self.app.processEvents()
        right=self.tabs.findChild(QToolButton,"ScrollRightButton")
        self.assertIsNotNone(right);self.assertTrue(right.isVisible())
        for _ in range(5): right.click();self.app.processEvents()
        before=[self.tabs.tabRect(i) for i in range(3)]
        self.assertLess(before[0].x(),0)
        spy=QSignalSpy(self.tabs.currentChanged)
        for index in range(3): self.tabs.set_count(index,999)
        self.app.processEvents()
        self.assertEqual([self.tabs.tabRect(i) for i in range(3)],before)
        self.assertEqual(self.tabs.currentIndex(),0);self.assertEqual(len(spy),0)
        for index,title in enumerate(titles):
            self.assertEqual(self.tabs.tabText(index),f"{title} 999")
            self.assertEqual(self.tabs.accessibleTabName(index),f"{title} 999")
        self.tabs.setTabText(2,"未通过核验 1000");self.tabs.set_count(2,1000)
        self.app.processEvents()
        self.assertEqual(self.tabs.tabText(2),"未通过核验 1000")
        self.assertEqual(self.tabs.accessibleTabName(2),"未通过核验 1000")
        self.assertEqual(self.tabs._counts[2],1000)
        self.assertEqual(self.tabs.tabData(self.tabs.currentIndex()),"duty")
        self.assertEqual(len(spy),0)

    def test_narrow_scroll_preserves_selection_and_full_count(self):
        self.tabs.resize(120,40)
        for index,title in enumerate(("值班中","已登录","未通过核验")):
            self.tabs.setTabText(index,f"{title} 999")
            self.tabs.set_count(index,999)
        self.tabs.setCurrentIndex(0);self.tabs.setFocus();self.app.processEvents()
        QTest.keyClick(self.tabs,Qt.Key.Key_Right)
        self.assertEqual(self.tabs.tabData(self.tabs.currentIndex()),"verified")
        QTest.keyClick(self.tabs,Qt.Key.Key_Right)
        self.assertEqual(self.tabs.tabData(self.tabs.currentIndex()),"pending")
        self.assertEqual(self.tabs.accessibleTabName(2),"未通过核验 999")
        self.assertTrue(self.tabs.rect().intersects(self.tabs.tabRect(2)))


if __name__ == "__main__":
    unittest.main()
