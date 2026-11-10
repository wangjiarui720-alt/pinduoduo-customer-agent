# -*- coding: utf-8 -*-
"""回复策略表格批量导入（OneDesk 模板对齐）测试。"""
import shutil
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook

from core.reception_reply_strategies import (
    ONEDESK_HEADERS,
    TABULAR_HEADERS,
    ReceptionReplyStrategyError,
    ReceptionReplyStrategyStore,
    parse_tabular_rules,
    read_tabular_rows,
    write_template_xlsx,
)

TEMPLATE_XLSX = Path(__file__).resolve().parents[1] / "docs" / "templates" / "回复策略导入模板.xlsx"
ONEDESK_CSV = Path(__file__).resolve().parents[1] / "temp" / "onedesk_extract" / "UniChatAI.Templates.ReplyStrategyImport.csv"


def write_csv(path, lines):
    path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")


def write_xlsx(path, rows):
    workbook = Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(list(row))
    workbook.save(path)
    workbook.close()


class TabularImportTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = ReceptionReplyStrategyStore(Path(self._tmp.name) / "rules.json")

    def test_template_xlsx_imports_three_disabled_rules(self):
        rules = self.store.import_tabular(TEMPLATE_XLSX)
        self.assertEqual(len(rules), 3)
        first = rules[0]
        self.assertEqual(first["name"], "示例_问候接待")
        self.assertFalse(first["enabled"])
        self.assertEqual(first["platform"], "all")
        self.assertEqual(first["keywords"], ["你好", "您好", "在吗"])
        self.assertFalse(first["direct_reply"])
        self.assertEqual(first["shop_id"], "")
        self.assertEqual(rules[2]["goods_ids"], ["958097618843"])
        self.assertTrue(rules[2]["direct_reply"])
        self.assertEqual(rules[2]["platform"], "pinduoduo")
        persisted = self.store.list_rules()
        self.assertEqual(len(persisted), 3)

    def test_onedesk_seven_column_csv_imports(self):
        if not ONEDESK_CSV.exists():
            self.skipTest("OneDesk 反编译模板不在本机")
        rules = self.store.import_tabular(ONEDESK_CSV)
        self.assertEqual(len(rules), 3)
        self.assertTrue(all(rule["platform"] == "all" for rule in rules))
        self.assertTrue(all(not rule["enabled"] for rule in rules))
        self.assertEqual(rules[0]["keywords"], ["你好", "您好", "在吗"])

    def test_csv_comment_and_blank_rows_are_skipped(self):
        path = Path(self._tmp.name) / "mixed.csv"
        write_csv(path, [
            "# 顶部说明行不导入",
            ",".join(TABULAR_HEADERS),
            "",
            "# 注释行",
            "问候,true,你好 在吗,您好呀,全部,,,true",
            ",,,,,,,",
        ])
        rules = self.store.import_tabular(path)
        self.assertEqual(len(rules), 1)
        self.assertTrue(rules[0]["enabled"])
        self.assertTrue(rules[0]["direct_reply"])

    def test_missing_header_rejects_whole_batch(self):
        path = Path(self._tmp.name) / "noheader.csv"
        write_csv(path, ["问候,true,你好,您好,全部,,,true"])
        with self.assertRaises(ReceptionReplyStrategyError):
            self.store.import_tabular(path)
        self.assertEqual(self.store.list_rules(), [])

    def test_invalid_row_rejects_whole_batch(self):
        path = Path(self._tmp.name) / "bad.csv"
        write_csv(path, [
            ",".join(TABULAR_HEADERS),
            "好规则,true,你好,您好呀,全部,,,true",
            "坏规则,true,,没有匹配条件,全部,,,true",
        ])
        with self.assertRaises(ReceptionReplyStrategyError) as caught:
            self.store.import_tabular(path)
        self.assertIn("整批未导入", str(caught.exception))
        self.assertEqual(self.store.list_rules(), [])

    def test_goods_ids_require_shop_id(self):
        path = Path(self._tmp.name) / "goods.csv"
        write_csv(path, [
            ",".join(TABULAR_HEADERS),
            "商品策略,false,尺码,拍L码,拼多多,,958097618843,true",
        ])
        with self.assertRaises(ReceptionReplyStrategyError):
            self.store.import_tabular(path)

    def test_multi_shop_row_explodes_into_rules(self):
        path = Path(self._tmp.name) / "multi.csv"
        write_csv(path, [
            ",".join(TABULAR_HEADERS),
            "多店,false,发货,48小时内发出,拼多多,348438542 676932746,,true",
        ])
        rules = self.store.import_tabular(path)
        self.assertEqual(len(rules), 2)
        self.assertEqual({rule["shop_id"] for rule in rules},
                         {"348438542", "676932746"})
        self.assertTrue(all(rule["name"] == "多店" for rule in rules))

    def test_onedesk_csv_with_shop_id_requires_platform_column(self):
        path = Path(self._tmp.name) / "legacy.csv"
        write_csv(path, [
            ",".join(ONEDESK_HEADERS),
            "示例,false,你好,您好,false,,,,",
            "绑店,false,你好,您好,12345,,,true",
        ])
        with self.assertRaises(ReceptionReplyStrategyError) as caught:
            self.store.import_tabular(path)
        self.assertIn("平台", str(caught.exception))

    def test_import_appends_and_never_overwrites_same_name(self):
        path = Path(self._tmp.name) / "same.csv"
        write_csv(path, [
            ",".join(TABULAR_HEADERS),
            "同名,false,你好,第一版,全部,,,true",
        ])
        self.store.import_tabular(path)
        write_csv(path, [
            ",".join(TABULAR_HEADERS),
            "同名,true,在吗,第二版,全部,,,false",
        ])
        self.store.import_tabular(path)
        rules = self.store.list_rules()
        self.assertEqual(len(rules), 2)
        self.assertEqual([rule["reply"] for rule in rules], ["第一版", "第二版"])
        self.assertEqual([rule["enabled"] for rule in rules], [False, True])

    def test_xlsx_numeric_ids_stay_exact_strings(self):
        path = Path(self._tmp.name) / "ids.xlsx"
        write_xlsx(path, [
            TABULAR_HEADERS,
            ("数字店", "false", "发货", "48小时内发出", "拼多多", 348438542, 958097618843, "false"),
        ])
        rules = self.store.import_tabular(path)
        self.assertEqual(rules[0]["shop_id"], "348438542")
        self.assertEqual(rules[0]["goods_ids"], ["958097618843"])

    def test_unsupported_suffix_rejected(self):
        path = Path(self._tmp.name) / "rules.txt"
        path.write_text("x", encoding="utf-8")
        with self.assertRaises(ReceptionReplyStrategyError):
            self.store.import_tabular(path)

    def test_parse_platform_aliases(self):
        rows = [list(TABULAR_HEADERS)]
        for platform in ("拼多多", "抖音", "全部", "pinduoduo", "douyin", "all"):
            rows.append((f"平台{platform}", "false", "你好", "您好", platform, "", "", "false"))
        rules = parse_tabular_rules(rows)
        self.assertEqual([rule["platform"] for rule in rules],
                         ["pinduoduo", "douyin", "all", "pinduoduo", "douyin", "all"])

    def test_write_template_xlsx_roundtrips_through_the_parser(self):
        target = Path(self._tmp.name) / "模板.xlsx"
        write_template_xlsx(target)
        grid = read_tabular_rows(target)
        rules = parse_tabular_rules(grid)
        self.assertEqual(len(rules), 3)
        self.assertTrue(all(not rule["enabled"] for rule in rules))
        self.assertEqual(rules[2]["goods_ids"], ["958097618843"])
        # 说明页存在且不参与解析（策略表是第一个 sheet）。
        from openpyxl import load_workbook
        workbook = load_workbook(target, read_only=True)
        try:
            self.assertEqual(workbook.sheetnames, ["回复策略", "填写说明"])
        finally:
            workbook.close()

    def test_write_template_xlsx_never_overwrites(self):
        target = Path(self._tmp.name) / "模板.xlsx"
        target.write_bytes(b"keep")
        with self.assertRaises(ReceptionReplyStrategyError) as caught:
            write_template_xlsx(target)
        self.assertIn("已存在", str(caught.exception))
        self.assertEqual(target.read_bytes(), b"keep")

    def test_read_tabular_rows_csv_roundtrip(self):
        path = Path(self._tmp.name) / "roundtrip.csv"
        write_csv(path, [",".join(TABULAR_HEADERS), "名,false,词,话术,全部,,,true"])
        grid = read_tabular_rows(path)
        self.assertEqual(grid[0], list(TABULAR_HEADERS))
        self.assertEqual(grid[1][0], "名")


if __name__ == "__main__":
    unittest.main()
