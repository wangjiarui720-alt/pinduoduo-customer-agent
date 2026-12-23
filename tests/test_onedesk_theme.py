# -*- coding: utf-8 -*-
"""OneDesk 视觉令牌模块单元测试（BAML 证据提取的色板/文本/尺寸）。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ui.onedesk_theme import (  # noqa: E402
    BG_PRIMARY, BG_SIDEBAR, BRAND, BORDER_DIVIDER, BUTTON_HEIGHT,
    COLORS, CONTROL_HEIGHT, FONT_FAMILY, POPOVER_WIDTH, RADIUS_LG,
    RADIUS_MD, RADIUS_SM, SIDEBAR_WIDTH, SIZE_BODY, SIZE_CAPTION,
    SIZE_SUBTITLE, SIZE_TITLE, STATUS_ERROR, STATUS_ONLINE, TEXT_MUTED,
    TEXT_PRIMARY, TEXT_SECONDARY, TOPBAR_HEIGHT, build_qss,
)


class OneDeskThemeTests(unittest.TestCase):
    def test_brand_colors_from_baml(self):
        """品牌三色来自 colorresources BAML（BrandColor 顺序映射）。"""
        self.assertEqual(BRAND, "#4E6EF2")
        self.assertEqual(BG_PRIMARY, "#F5F7FA")
        self.assertEqual(BG_SIDEBAR, "#ECF5FF")

    def test_color_palette_complete(self):
        """18 个颜色资源键全部落地（colorresources 证据）。"""
        self.assertEqual(len(COLORS), 18)
        for name, value in COLORS.items():
            self.assertRegex(value, r"^#[0-9A-Fa-f]{6}$", name)

    def test_text_scale_from_textstyles(self):
        """textstyles 四级字号：Title 16 / Subtitle 14 / Body 13 / Caption 12。"""
        self.assertEqual((SIZE_TITLE, SIZE_SUBTITLE, SIZE_BODY, SIZE_CAPTION),
                         (16, 14, 13, 12))

    def test_control_metrics_from_shellstyles(self):
        """shellstyles/formstyles 尺寸：侧栏 190 / 顶栏 48 / 控件 34 / 按钮 38。"""
        self.assertEqual(SIDEBAR_WIDTH, 190)
        self.assertEqual(TOPBAR_HEIGHT, 48)
        self.assertEqual(CONTROL_HEIGHT, 34)
        self.assertEqual(BUTTON_HEIGHT, 38)
        self.assertEqual(POPOVER_WIDTH, 230)

    def test_radius_scale(self):
        self.assertEqual((RADIUS_SM, RADIUS_MD, RADIUS_LG), (3, 6, 8))

    def test_font_family(self):
        self.assertIn("Microsoft YaHei UI", FONT_FAMILY)

    @unittest.skipUnless(sys.platform == "win32", "requires Windows Chinese system fonts")
    def test_application_theme_keeps_chinese_confirmation_text_readable(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtGui import QFontMetrics
        from PyQt6.QtWidgets import QApplication, QMessageBox
        from ui.onedesk_theme import apply_onedesk_theme

        app = QApplication.instance() or QApplication([])
        self.addCleanup(app.setStyleSheet, app.styleSheet())
        self.addCleanup(app.setFont, app.font())
        apply_onedesk_theme(app)
        dialog = QMessageBox()
        self.addCleanup(dialog.close)
        dialog.setText("确认清空商品知识")
        dialog.ensurePolished()
        self.assertTrue(all(QFontMetrics(dialog.font()).inFont(char) for char in dialog.text()))

    def test_qss_covers_bases(self):
        """QSS 覆盖 QMessageBox/提示/滚动条并引用令牌色。"""
        qss = build_qss()
        for token in ("QMessageBox", "QToolTip", "QScrollBar"):
            self.assertIn(token, qss)
        self.assertIn(BRAND, qss)
        self.assertIn(TEXT_PRIMARY, qss)
        self.assertIn(BORDER_DIVIDER, qss)


if __name__ == "__main__":
    unittest.main()
