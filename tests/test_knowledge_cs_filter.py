"""案例库列表的过滤与截断（ui.Knowledge_ui.filter_cs_rows）。"""
import unittest
from types import SimpleNamespace

from ui.Knowledge_ui import CS_TABLE_ROW_LIMIT, filter_cs_rows


def _rows(*pairs):
    return [SimpleNamespace(title=title, content=content) for title, content in pairs]


class FilterCsRowsTests(unittest.TestCase):
    def test_no_keyword_keeps_order(self):
        rows = _rows(("什么时候发货", "48小时内发出"), ("掉色了怎么办", "申请售后"))
        shown, total, truncated = filter_cs_rows(rows, "")
        self.assertEqual([r.title for r in shown], ["什么时候发货", "掉色了怎么办"])
        self.assertEqual(total, 2)
        self.assertFalse(truncated)

    def test_matches_title(self):
        rows = _rows(("什么时候发货", "48小时内"), ("掉色了怎么办", "申请售后"))
        shown, total, _ = filter_cs_rows(rows, "发货")
        self.assertEqual(total, 1)
        self.assertEqual(shown[0].title, "什么时候发货")

    def test_matches_content_case_insensitive(self):
        rows = _rows(("A", "顺丰 SF 快递"), ("B", "申通快递"))
        shown, total, _ = filter_cs_rows(rows, "sf")
        self.assertEqual(total, 1)
        self.assertEqual(shown[0].title, "A")

    def test_truncates_and_reports_filtered_total(self):
        rows = _rows(*[(f"问题{i}", f"回答{i}") for i in range(12)])
        shown, total, truncated = filter_cs_rows(rows, "", limit=5)
        self.assertEqual(len(shown), 5)
        self.assertEqual(total, 12)
        self.assertTrue(truncated)

    def test_truncation_applies_after_filter(self):
        rows = _rows(*[(f"发货{i}", "x") for i in range(3)],
                     *[(f"面料{i}", "y") for i in range(9)])
        shown, total, truncated = filter_cs_rows(rows, "发货", limit=5)
        self.assertEqual(len(shown), 3)
        self.assertEqual(total, 3)
        self.assertFalse(truncated)

    def test_empty_result(self):
        shown, total, truncated = filter_cs_rows(_rows(("发货", "48小时")), "退款")
        self.assertEqual(shown, [])
        self.assertEqual(total, 0)
        self.assertFalse(truncated)

    def test_default_limit_is_ui_constant(self):
        rows = _rows(*[(f"q{i}", "a") for i in range(CS_TABLE_ROW_LIMIT + 3)])
        shown, total, truncated = filter_cs_rows(rows)
        self.assertEqual(len(shown), CS_TABLE_ROW_LIMIT)
        self.assertEqual(total, CS_TABLE_ROW_LIMIT + 3)
        self.assertTrue(truncated)


if __name__ == "__main__":
    unittest.main()
