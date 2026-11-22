# -*- coding: utf-8 -*-
"""策略编辑页 Excel 模板下载与表格导入接线测试。"""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6 import sip
from PyQt6.QtWidgets import QApplication

from core.reception_reply_strategies import (ReceptionReplyStrategyError, ReceptionReplyStrategyStore,
                                             read_tabular_rows, write_template_xlsx)
from ui.reception_strategy_editor import ReceptionStrategyEditorUI


class ExcelTemplateUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = ReceptionReplyStrategyStore(self.root / 'rules.json')
        host = SimpleNamespace(registry=SimpleNamespace(list_sessions=lambda: []))
        self.ui = ReceptionStrategyEditorUI(host, store=self.store)
        self.target = self.root / '模板.xlsx'

    def tearDown(self):
        if not sip.isdeleted(self.ui):
            self.ui.close()
            self.ui.deleteLater()
        self.app.processEvents()
        self.temp.cleanup()

    def test_download_creates_template_and_reports_success(self):
        self.assertTrue(self.ui.download_excel_template(path=self.target))
        self.assertTrue(self.target.exists())
        self.assertIn("Excel 模板已生成", self.ui.status.text())
        grid = read_tabular_rows(self.target)
        self.assertEqual(grid[0][0], "策略名称")

    def test_existing_target_is_never_overwritten(self):
        self.target.write_bytes(b"keep")
        self.assertFalse(self.ui.download_excel_template(path=self.target))
        self.assertEqual(self.target.read_bytes(), b"keep")
        self.assertIn("已存在", self.ui.status.text())

    def test_template_cannot_target_the_live_store(self):
        self.assertFalse(self.ui.download_excel_template(path=self.store.path))
        self.assertIn("不能覆盖", self.ui.status.text())

    def test_import_dialog_routing_csv_goes_through_tabular_channel(self):
        csv_path = self.root / '批量.csv'
        header = "策略名称,是否启用,匹配条件,回复内容,平台,店铺ID,商品ID,直接回复"
        csv_path.write_text(
            "\n".join([header, "问候,true,你好,您好呀,全部,,,false"]) + "\n",
            encoding='utf-8-sig')
        self.assertTrue(self.ui.import_rules(path=str(csv_path)))
        rules = self.store.list_rules()
        self.assertEqual(len(rules), 1)
        self.assertTrue(rules[0]['enabled'])
        self.assertEqual(rules[0]['keywords'], ['你好'])
        self.assertIn("启用状态按表格内容", self.ui.status.text())

    def test_import_rejects_whole_batch_on_bad_row(self):
        csv_path = self.root / '坏行.csv'
        header = "策略名称,是否启用,匹配条件,回复内容,平台,店铺ID,商品ID,直接回复"
        csv_path.write_text(
            "\n".join([header, "好规则,true,你好,您好呀,全部,,,true",
                       "坏规则,true,,缺匹配条件,全部,,,true"]) + "\n",
            encoding='utf-8-sig')
        before = self.store.path.read_bytes() if self.store.path.exists() else b""
        self.assertFalse(self.ui.import_rules(path=str(csv_path)))
        self.assertIn("整批未导入", self.ui.status.text())
        after = self.store.path.read_bytes() if self.store.path.exists() else b""
        self.assertEqual(after, before)

    def test_import_rejects_unsupported_suffix(self):
        txt = self.root / '规则.txt'
        txt.write_text("x", encoding='utf-8')
        self.assertFalse(self.ui.import_rules(path=str(txt)))
        self.assertIn("仅支持", self.ui.status.text())


    def test_read_failure_disables_both_templates_and_refresh_restores(self):
        with patch.object(self.store, "list_rules", side_effect=ReceptionReplyStrategyError("fake read failure")):
            self.assertFalse(self.ui.refresh_rules())
        self.assertFalse(self.ui.template_button.isEnabled())
        self.assertFalse(self.ui.excel_template_button.isEnabled())
        self.assertTrue(self.ui.refresh_button.isEnabled())
        self.assertTrue(self.ui.refresh_rules())
        self.assertTrue(self.ui.template_button.isEnabled())
        self.assertTrue(self.ui.excel_template_button.isEnabled())

    def test_unconfirmed_excel_write_disables_both_across_refresh(self):
        with patch("ui.reception_strategy_editor.write_template_xlsx", side_effect=ReceptionReplyStrategyError("待核验")):
            self.assertFalse(self.ui.download_excel_template(path=self.target))
        self.assertTrue(self.ui._template_write_uncertain)
        self.assertFalse(self.ui.template_button.isEnabled())
        self.assertFalse(self.ui.excel_template_button.isEnabled())
        self.assertTrue(self.ui.refresh_rules())
        self.assertFalse(self.ui.template_button.isEnabled())
        self.assertFalse(self.ui.excel_template_button.isEnabled())

    def test_known_excel_failure_can_be_retried_without_locking_buttons(self):
        with patch("ui.reception_strategy_editor.write_template_xlsx", side_effect=ReceptionReplyStrategyError("known failure")):
            self.assertFalse(self.ui.download_excel_template(path=self.target))
        self.assertFalse(self.ui._template_write_uncertain)
        self.assertTrue(self.ui.template_button.isEnabled())
        self.assertTrue(self.ui.excel_template_button.isEnabled())
        self.assertTrue(self.ui.download_excel_template(path=self.target))
        self.assertTrue(self.target.exists())

    def test_unconfirmed_rule_write_requires_refresh_for_both_templates(self):
        self.ui._require_refresh_after_write("fake unconfirmed rule write")
        self.assertFalse(self.ui.template_button.isEnabled())
        self.assertFalse(self.ui.excel_template_button.isEnabled())
        self.assertTrue(self.ui.refresh_rules())
        self.assertTrue(self.ui.template_button.isEnabled())
        self.assertTrue(self.ui.excel_template_button.isEnabled())


class CoreTemplateGuards(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_template_parses_back_to_identical_example_rows(self):
        target = self.root / '再生成.xlsx'
        write_template_xlsx(target)
        rules = __import__('core.reception_reply_strategies', fromlist=['parse_tabular_rules']) \
            .parse_tabular_rules(read_tabular_rows(target))
        self.assertEqual(rules[0]['name'], '示例_问候接待')


if __name__ == '__main__':
    unittest.main()
