"""商品知识切片：买家口语问句要能命中商品字段行。"""
import unittest

from database.knowledge_service import KnowledgeService


SAMPLE = (
    "商品名称：金丝绒长袖衬衫\n"
    "面料：金丝绒，主要成分为聚酯纤维\n"
    "可选颜色：图片色\n"
    "可选尺码：S85-95斤、M95-105斤、L105-115斤\n"
    "尺码建议：这款为正常版型，建议按对应体重选择"
)


class TestProductKnowledgeRanking(unittest.TestCase):
    def test_colloquial_size_question_hits_size_lines(self):
        """「穿多大码」必须命中「可选尺码/尺码建议」行（无同义词时零命中）。"""
        out = KnowledgeService._keyword_product_content(SAMPLE, "穿多大码", limit=5)
        self.assertIn("尺码", out)
        self.assertIn("95-105", out)

    def test_colloquial_variants_also_hit(self):
        for query in ("多大码", "几码", "码数", "穿几码", "尺码"):
            out = KnowledgeService._keyword_product_content(SAMPLE, query, limit=5)
            self.assertIn("尺码", out, query)

    def test_fabric_and_color_and_price_questions(self):
        self.assertIn("聚酯纤维",
                      KnowledgeService._keyword_product_content(SAMPLE, "什么料子", limit=5))
        self.assertIn("图片色",
                      KnowledgeService._keyword_product_content(SAMPLE, "有什么颜色", limit=5))
        priced = SAMPLE + "\n价格：拼单22.90"
        self.assertIn("22.90",
                      KnowledgeService._keyword_product_content(priced, "多少钱", limit=5))

    def test_unrelated_query_not_polluted(self):
        """同义词扩展不能让无关问句命中规格行。"""
        out = KnowledgeService._keyword_product_content(SAMPLE, "什么时候发货", limit=5)
        self.assertEqual("", out)


if __name__ == "__main__":
    unittest.main()
