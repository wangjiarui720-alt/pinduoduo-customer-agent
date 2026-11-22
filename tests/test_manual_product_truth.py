"""The help page must not promise controls absent from product details."""
import unittest

from PyQt6.QtWidgets import QApplication, QLabel
from ui.manual_page import ManualPage, _CHAPTERS


class ManualProductTruthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Qt owns process-wide qfluentwidgets objects; keep the application
        # alive across test classes that share this interpreter.
        cls.app = QApplication.instance() or QApplication([])

    def test_product_guidance_and_reference_notice_are_visible(self):
        app = self.app
        page = ManualPage()
        self.page = page
        self.addCleanup(lambda: self.page.close())
        page.resize(1000, 700)
        page.show()
        app.processEvents()
        labels = [label.text() for label in page.findChildren(QLabel)]
        self.assertTrue(any('部分章节参考 OneDesk' in text for text in labels))
        self.assertTrue(any('当前详情没有独立的 AI 卖点提取入口' in text for text in labels))
        self.assertFalse(any('卖点已自动保存' in text for text in labels))
        page._nav_buttons[7].click()
        self.assertEqual(page._chapter_stack.currentIndex(), 7)
        self.assertTrue(page._chapter_stack.currentWidget().isVisible())

    def test_guidance_matches_current_delete_template_and_ai_boundaries(self):
        def text(index):
            chapter = _CHAPTERS[index]
            return '\n'.join(str(part) for part in chapter if part is not None)
        login, menu, ai, strategy = (text(i) for i in (0, 2, 4, 9))
        self.assertIn('客户端账号登录', login)
        self.assertNotIn('OneDesk 账号登录', login)
        self.assertIn('保留知识库和 AI 配置', menu)
        self.assertNotIn('永久移除关联店铺的商品', menu)
        self.assertIn('是否展示给买家尚未验证', ai)
        self.assertIn('是否读取这些设置尚未确认', ai)
        self.assertIn('Excel', strategy)
        self.assertIn('八列表头', strategy)
        self.assertIn('XLSX', strategy)
        self.assertNotIn('不是XLSX', strategy)

    def test_fallback_guidance_distinguishes_saved_settings_from_execution(self):
        fallback = '\n'.join(str(part) for part in _CHAPTERS[5] if part is not None)
        self.assertIn('是否读取并执行全局兜底设置尚未确认', fallback)
        self.assertIn('通过测试会话核对', fallback)
        self.assertNotIn('全局兜底只对当前账号下', fallback)
