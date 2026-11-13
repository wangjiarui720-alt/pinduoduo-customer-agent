"""OneDesk 1:1（E10）回复质检检查器单元测试。"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.reply_quality_check import (  # noqa: E402
    check_reply, dedupe_terms, quality_markdown_label,
)
from core.reception_risk_review import RiskReviewStore  # noqa: E402


class RiskReviewUpdateReplyTests(unittest.TestCase):
    """编辑复核转存语义（OneDesk ReplyQuality EditAsync）。"""

    def _store(self):
        path = os.path.join(tempfile.mkdtemp(), "risk_review.json")
        store = RiskReviewStore(path)
        store.append({"key": "k1", "platform": "douyin", "shop_id": "s",
                      "source_text": "买家消息", "reply_text": "用保证有效",
                      "sent_at": 1234567890})
        return store

    def test_update_reply_edits_and_closes(self):
        store = self._store()
        self.assertTrue(store.update_reply("k1", "多数情况下有效", mark_done=True))
        item = store.list_items()[0]
        self.assertEqual(item["reply_text"], "多数情况下有效")
        self.assertTrue(item["edited_reply"])
        self.assertEqual(item["status"], "done")

    def test_update_reply_without_close(self):
        store = self._store()
        self.assertTrue(store.update_reply("k1", "修正文本"))
        item = store.list_items()[0]
        self.assertEqual(item["reply_text"], "修正文本")
        self.assertEqual(item["status"], "pending")

    def test_update_reply_rejects_empty_and_unknown(self):
        store = self._store()
        self.assertFalse(store.update_reply("k1", "   "))
        self.assertFalse(store.update_reply("nope", "文本"))




class ReplyQualityCheckTests(unittest.TestCase):
    def test_clean_reply_has_no_issues(self):
        self.assertEqual(check_reply("您好，这款麝香壮骨膏很适合日常使用哦～"), [])
        self.assertEqual(check_reply(""), [])
        self.assertEqual(check_reply(None), [])
        self.assertEqual(check_reply("   "), [])

    def test_ad_law_terms_flagged(self):
        issues = check_reply("这是我们全网最好的产品，销量第一")
        kinds = {i["kind"] for i in issues}
        self.assertIn("ad_law", kinds)
        terms = {i["term"] for i in issues}
        self.assertIn("最好", terms)
        self.assertIn("销量第一", terms)

    def test_promise_terms_flagged(self):
        issues = check_reply("您放心，用了保证有效，绝对不会复发")
        kinds = {i["kind"] for i in issues}
        self.assertIn("promise", kinds)
        self.assertTrue(any(i["term"] == "保证" for i in issues))

    def test_exaggerate_terms_flagged(self):
        issues = check_reply("这个神器效果神奇，立竿见影")
        self.assertTrue(any(i["kind"] == "exaggerate" for i in issues))

    def test_length_issues(self):
        self.assertTrue(any(i["kind"] == "length" for i in check_reply("嗯")))
        self.assertTrue(any(i["kind"] == "length"
                            for i in check_reply("长" * 600)))

    def test_issue_has_advice_and_label(self):
        issues = check_reply("最好的选择")
        self.assertTrue(all("kind_label" in i and "advice" in i for i in issues))
        self.assertEqual(issues[0]["kind_label"], "广告法极限词")

    def test_dedupe_terms_keeps_first(self):
        issues = check_reply("最好的最好的")
        unique = dedupe_terms(issues)
        self.assertEqual(len(unique), len(issues))  # 同词只命中一次
        dup = issues + issues
        self.assertEqual(len(dedupe_terms(dup)), len(issues))

    def test_markdown_label(self):
        self.assertEqual(quality_markdown_label("正常回复"), "")
        self.assertIn("广告法极限词", quality_markdown_label("最好的"))


if __name__ == "__main__":
    unittest.main()
