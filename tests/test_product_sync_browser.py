"""商品知识同步走浏览器提取脚本：命令构造与输出解析。"""
import unittest

from database.product_sync import (
    KNOWLEDGE_EXTRACT_SCRIPT,
    ProductSyncService,
    SyncProgress,
    build_extract_command,
)


class TestExtractCommand(unittest.TestCase):
    def test_command_targets_script_with_shop_and_limit(self):
        command = build_extract_command(21, 50, python_executable="python")
        self.assertEqual(command[0], "python")
        self.assertEqual(command[1], "-X")
        self.assertEqual(command[2], "utf8")
        self.assertTrue(command[3].endswith("extract_product_knowledge.py"))
        self.assertEqual(command[4], "21")
        self.assertEqual(command[5], "50")
        self.assertNotIn("--all", command)
        self.assertEqual(str(KNOWLEDGE_EXTRACT_SCRIPT).split("\\")[-1],
                         "extract_product_knowledge.py")

    def test_full_sync_passes_all_flag(self):
        command = build_extract_command(10, 200, include_existing=True,
                                        python_executable="python")
        self.assertIn("--all", command)


class TestExtractOutputParsing(unittest.TestCase):
    def parse(self, line):
        return ProductSyncService.parse_extract_output_line(line)

    def test_total_line(self):
        event = self.parse("待处理 goods_id: 10 -> [994829961200, 994829763859]")
        self.assertEqual(event, {"event": "total", "total": 10})

    def test_item_line(self):
        event = self.parse("[3/10] 994829746914")
        self.assertEqual(event["event"], "item")
        self.assertEqual(event["current"], 3)
        self.assertEqual(event["total"], 10)
        self.assertEqual(event["goods_id"], "994829746914")

    def test_success_line(self):
        event = self.parse("  994829961200 OK 秋季新款波点长袖法式荷叶衬衫 知识356字")
        self.assertEqual(event["event"], "success")
        self.assertEqual(event["goods_name"], "秋季新款波点长袖法式荷叶衬衫")

    def test_failed_lines(self):
        for line in ("  994829961200 详情未就绪(len=3583)，跳过",
                     "  994829961200 LLM 返回空，跳过"):
            self.assertEqual(self.parse(line), {"event": "failed"}, line)

    def test_done_line(self):
        event = self.parse("完成: 成功 10 失败 0")
        self.assertEqual(event, {"event": "done", "success": 10, "failed": 0})

    def test_fatal_line(self):
        event = self.parse("会话失效：cookies 已过期，请先在应用内重新登录该店铺")
        self.assertEqual(event["event"], "fatal")

    def test_unrelated_line_is_ignored(self):
        self.assertIsNone(self.parse("店21(官方21) 账号152203044 cookies=9 已有商品知识=10"))


class TestProgressDataclass(unittest.TestCase):
    def test_last_error_defaults_empty(self):
        progress = SyncProgress(total=0, current=0, success=0, failed=0,
                                current_goods_name="")
        self.assertEqual(progress.last_error, "")


if __name__ == "__main__":
    unittest.main()
