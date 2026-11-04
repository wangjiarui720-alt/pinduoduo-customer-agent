"""Offscreen editor contracts: isolated values only, no service or account access."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from types import SimpleNamespace
import unittest
from PyQt6.QtWidgets import QApplication, QDialogButtonBox, QDialog
from PyQt6.QtCore import QPoint
from ui.Knowledge_ui import (CsAddEditDialog, ProductDetailDialog,
                             BaseRuleEditDialog, SceneKnowledgeEditDialog)


class KnowledgeDialogVisualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make_case(self):
        return CsAddEditDialog(7, SimpleNamespace(
            title="同标题案例", content="<b>请保留原文</b>\n第二行", tags="物流,自定义", enabled=False))

    def test_case_preserves_literal_text_tags_and_disabled_state(self):
        dialog = self.make_case()
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.get_data(), dict(title="同标题案例",
            content="<b>请保留原文</b>\n第二行", tags="物流,自定义", enabled=False))
        self.assertFalse(dialog.content_edit.acceptRichText())

    def test_tag_rows_and_footer_fit_compact_case_editor(self):
        dialog = self.make_case()
        self.addCleanup(dialog.close)
        dialog.resize(560, 500)
        dialog.show()
        self.app.processEvents()
        self.assertEqual(dialog.width(), 560)
        positions = [cb.mapTo(dialog, QPoint()) for cb in dialog.tag_checkboxes]
        self.assertEqual(len({p.y() for p in positions}), 2)
        for cb, position in zip(dialog.tag_checkboxes, positions):
            self.assertLessEqual(position.x() + cb.width(), dialog.width())
        box = dialog.findChild(QDialogButtonBox)
        self.assertLessEqual(box.mapTo(dialog, QPoint()).y() + box.height(), dialog.height())

    def test_all_editor_buttons_keep_accept_cancel_semantics(self):
        for dialog in (
            self.make_case(),
            ProductDetailDialog(SimpleNamespace(goods_name="演示商品", extracted_content="原始知识")),
            BaseRuleEditDialog(SimpleNamespace(section_title="场景", scenario="场景",
                aliases="问法A|问法B", answer="原始口径", enabled=False)),
            SceneKnowledgeEditDialog(dict(section_title="分类", sub_intent="意图",
                aliases="问法A/问法B", answer="原始答案", priority=17, enabled=False)),
        ):
            with self.subTest(dialog=type(dialog).__name__):
                before = dialog.get_data()
                box = dialog.findChild(QDialogButtonBox)
                save = box.button(QDialogButtonBox.StandardButton.Ok)
                cancel = box.button(QDialogButtonBox.StandardButton.Cancel)
                self.assertEqual(save.text(), "保存")
                self.assertEqual(cancel.text(), "取消")
                cancel.click()
                self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
                self.assertEqual(dialog.get_data(), before)
                save.click()
                self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
                self.assertEqual(dialog.get_data(), before)
                dialog.close()
