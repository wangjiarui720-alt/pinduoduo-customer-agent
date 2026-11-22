# -*- coding: utf-8 -*-
"""三模块精简 · 内容导入（core/content_import.py）测试。"""
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from core.content_import import (ImportReport, extract_pairs_from_csv,
                                 extract_pairs_from_text, import_file)


class DialogueParseTests(unittest.TestCase):
    def test_pairs_carry_scene_tags_for_retrieval(self):
        """导入对必须带「售前/售中/售后」场景标签：检索排序对无场景标签
        的行有 -35 惩罚，缺标签的导入内容 AI 永远检索不到（交付缺陷回归）。"""
        text = ("买家：这款什么面料的\n"
                "客服：涤纶面料，挺括不易变形。\n"
                "买家：什么时候发货\n"
                "客服：付款后48小时内发出。\n"
                "买家：破了怎么办\n"
                "客服：可以申请售后，帮您处理。\n")
        parsed = extract_pairs_from_text(text, 'demo.txt')
        self.assertEqual([p['tags'] for p in parsed.pairs],
                         ['售前,内容导入', '售中,内容导入', '售后,内容导入'])

    def test_buyer_seller_dialogue_pairs(self):
        text = ("买家：这条裙子会缩水吗\n"
                "客服：纯棉面料首次洗涤会有1-2cm正常缩水，建议冷水手洗自然晾干。\n"
                "买家：那什么时候发货\n"
                "客服：今天下午4点前拍下当天发出。\n")
        parsed = extract_pairs_from_text(text, 'demo.txt')
        self.assertEqual(len(parsed.pairs), 2)
        self.assertEqual(parsed.pairs[0]['title'], '这条裙子会缩水吗')
        self.assertIn('缩水', parsed.pairs[0]['content'])
        self.assertEqual(parsed.rejected, {})

    def test_alias_roles_and_fullwidth_colon(self):
        text = "客户：有货吗\n商家：有的，直接下单即可，48小时内发出。\n"
        parsed = extract_pairs_from_text(text, 'demo.txt')
        self.assertEqual(len(parsed.pairs), 1)

    def test_consecutive_seller_lines_merge_into_answer(self):
        text = ("买家：什么时候发货\n"
                "客服：今天下午4点前拍下当天发出。\n"
                "客服：默认发申通快递。\n")
        parsed = extract_pairs_from_text(text, 'demo.txt')
        self.assertEqual(len(parsed.pairs), 1)
        self.assertIn('申通', parsed.pairs[0]['content'])

    def test_unanswered_seller_line_is_rejected_not_paired(self):
        text = "客服：本店全场包邮。\n"
        parsed = extract_pairs_from_text(text, 'demo.txt')
        self.assertEqual(parsed.pairs, [])
        self.assertGreaterEqual(parsed.rejected.get('format', 0), 1)

    def test_qa_script_format(self):
        text = "Q：支持七天无理由吗\nA：支持，吊牌完好不影响二次销售即可。\n"
        parsed = extract_pairs_from_text(text, 'demo.txt')
        self.assertEqual(len(parsed.pairs), 1)
        self.assertIn('七天无理由', parsed.pairs[0]['title'])


class CsvParseTests(unittest.TestCase):
    def test_csv_with_header(self):
        text = ("title,content\n发货时间说明,现货48小时内发出，预售按页面标注时间。\n"
                "缩水吗,纯棉首次洗涤有1-2cm正常缩水。\n")
        parsed = extract_pairs_from_csv(text, 'demo.csv')
        self.assertEqual(len(parsed.pairs), 2)
        # CSV 标题是名词短语，不做问句侧门禁。
        self.assertEqual(parsed.rejected, {})

    def test_csv_skips_incomplete_rows(self):
        text = "只有一列\n发货,现货48小时内发出。\n"
        parsed = extract_pairs_from_csv(text, 'demo.csv')
        self.assertEqual(len(parsed.pairs), 1)
        self.assertGreaterEqual(parsed.rejected.get('format', 0), 1)


class GateTests(unittest.TestCase):
    def test_context_bound_question_rejected_in_dialogue(self):
        text = "买家：好的\n客服：不客气，有问题随时找我。\n"
        parsed = extract_pairs_from_text(text, 'demo.txt')
        self.assertEqual(parsed.pairs, [])
        self.assertGreaterEqual(parsed.rejected.get('question', 0), 1)

    def test_internal_instruction_answer_rejected(self):
        text = "买家：破了怎么办\n客服：先安抚并了解具体破损部位。\n"
        parsed = extract_pairs_from_text(text, 'demo.txt')
        self.assertEqual(parsed.pairs, [])
        self.assertIn('answer', parsed.rejected)


class ImportFileTests(unittest.TestCase):
    def test_import_file_uses_injected_service(self):
        class FakeService:
            def __init__(self):
                self.calls = []

            def batch_import_customer_service(self, shop_id, rows):
                self.calls.append((shop_id, rows))
                return len(rows), 0

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'chat.txt'
            path.write_text(
                "买家：什么时候发货\n客服：现货48小时内发出，默认申通快递。\n",
                encoding='utf-8')
            service = FakeService()
            report = import_file(path, 7, knowledge_service=service)
            self.assertIsInstance(report, ImportReport)
            self.assertEqual(report.parsed_pairs, 1)
            self.assertEqual(report.success, 1)
            self.assertEqual(service.calls[0][0], 7)
            self.assertEqual(len(service.calls[0][1]), 1)

    def test_import_report_summary(self):
        report = ImportReport(source='x.txt', parsed_pairs=3, rejected={'answer': 1},
                              success=1, skipped=1)
        text = report.summary()
        self.assertIn('解析出 3 组', text)
        self.assertIn('质量拦截 1 条', text)


if __name__ == '__main__':
    unittest.main()
