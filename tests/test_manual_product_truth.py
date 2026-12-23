"""The help page must not promise controls absent from product details."""
import unittest

from PyQt6.QtTest import QSignalSpy
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton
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
        login, menu, ai, strategy, diagnostics = (text(i) for i in (0, 2, 4, 9, 11))
        self.assertIn('店铺授权', login)
        self.assertNotIn('立即注册', login)
        self.assertIn('保留知识库和 AI 配置', menu)
        self.assertNotIn('永久移除关联店铺的商品', menu)
        self.assertIn('是否展示给买家尚未验证', ai)
        self.assertIn('保存全局回复节奏', ai)
        self.assertIn('未启用单店节奏的抖音和拼多多店铺会采用全局值', ai)
        product = text(6)
        self.assertIn("店铺名或知识库店铺编号筛选", product)
        self.assertIn("当前店铺全部商品知识，不限于筛选结果", product)
        self.assertIn("知识库页顶部的“内容导入”", product)
        self.assertIn('Excel', strategy)
        self.assertIn('八列表头', strategy)
        self.assertIn('XLSX', strategy)
        self.assertNotIn('不是XLSX', strategy)
        self.assertIn('「查看人工跟进」', diagnostics)
        self.assertIn('「查看待登录店铺」', diagnostics)
        self.assertIn('若队列中找不到对应会话', diagnostics)
        self.assertIn('「返回网络诊断」', diagnostics)
        self.assertIn('「查看抖音待核验回执」', diagnostics)
        self.assertIn('「查看拼多多待核验回执」', diagnostics)
        self.assertIn('先在平台会话核对是否已有回复', diagnostics)

    def test_fallback_guidance_distinguishes_saved_settings_from_execution(self):
        fallback = '\n'.join(str(part) for part in _CHAPTERS[5] if part is not None)
        self.assertIn('点击“保存全局兜底”，核对页面显示的已保存设置', fallback)
        self.assertIn('通过测试会话核对', fallback)
        self.assertIn('以平台回执确认送达', fallback)
        self.assertIn('当前超时兜底使用开关、等待时长和固定文案', fallback)
        self.assertIn('时段和 AI 选项用于兼容已有配置', fallback)
        self.assertNotIn('全局兜底只对当前账号下', fallback)

    def test_chapter_links_and_selection_survive_a_narrow_window(self):
        page = ManualPage()
        self.addCleanup(page.close)
        page.resize(940, 540)
        page.show()
        self.app.processEvents()
        page._nav_buttons[10].click()
        self.assertEqual(page._chapter_stack.currentIndex(), 10)
        requested = QSignalSpy(page.navigate_requested)

        page.resize(360, 540)
        self.app.processEvents()
        self.assertLessEqual(page.width(), 370)
        self.assertTrue(page.compact_directory.isVisible())
        self.assertEqual(page.compact_directory.currentIndex(), 10)
        self.assertFalse(page._nav_buttons[10].isVisible())
        links = page._chapter_stack.currentWidget().findChildren(QPushButton, 'manualBreadcrumbLink')
        for button in links:
            button.click()
        self.assertEqual(list(requested), [['dashboard', ''], ['reply_quality', ''], ['pending_reviews', '']])

        page.compact_directory.setCurrentIndex(8)
        self.assertEqual(page._chapter_stack.currentIndex(), 8)
        page.resize(940, 540)
        self.app.processEvents()
        self.assertFalse(page.compact_directory.isVisible())
        self.assertTrue(page._nav_buttons[8].isChecked())
        self.assertTrue(page._nav_buttons[8].isVisible())
