"""商品知识注入门槛：只有名称/价格的空壳商品不得进入提示词。"""
import unittest
from types import SimpleNamespace

from database.knowledge_service import KnowledgeService


def _product(pid=1, name="某商品", price="18.90", content=""):
    return SimpleNamespace(id=pid, goods_name=name, price=price,
                           extracted_content=content)


class TestProductKnowledgeInjectionGuard(unittest.TestCase):
    def setUp(self):
        self.service = KnowledgeService.__new__(KnowledgeService)  # 只用格式化，不连库

    def test_empty_content_skipped_for_fabric_question(self):
        result = {"product_knowledge": [_product()], "product_knowledge_hits": {}}
        self.assertEqual(self.service.format_search_result(result, query="什么面料的"), "")

    def test_empty_content_kept_for_price_question(self):
        result = {"product_knowledge": [_product()], "product_knowledge_hits": {}}
        text = self.service.format_search_result(result, query="多少钱")
        self.assertIn("【产品知识】", text)
        self.assertIn("18.90", text)

    def test_content_is_rendered(self):
        result = {"product_knowledge": [_product(content="面料：金丝绒")],
                  "product_knowledge_hits": {}}
        text = self.service.format_search_result(result, query="什么面料的")
        self.assertIn("金丝绒", text)

    def test_matched_slice_is_rendered_even_without_full_content(self):
        product = _product()
        result = {"product_knowledge": [product],
                  "product_knowledge_hits": {product.id: "## 尺码与库存\nS85-95斤"}}
        text = self.service.format_search_result(result, query="穿多大码")
        self.assertIn("85-95", text)

    def test_numbering_stays_dense_after_skipping(self):
        products = [_product(1, "空壳一"), _product(2, "有内容", content="面料：涤纶")]
        result = {"product_knowledge": products, "product_knowledge_hits": {}}
        text = self.service.format_search_result(result, query="什么面料的")
        self.assertIn("1. 有内容", text)
        self.assertNotIn("空壳一", text)

    def test_default_query_keeps_previous_behavior_for_price_rows(self):
        result = {"product_knowledge": [_product()], "product_knowledge_hits": {}}
        self.assertEqual(self.service.format_search_result(result), "")

    def test_full_content_not_injected_for_logistics_question(self):
        """问发货不该把整篇面料/尺码知识塞进提示词。"""
        result = {"product_knowledge": [_product(content="## 面料成分\n雪纺")],
                  "product_knowledge_hits": {}}
        self.assertEqual(self.service.format_search_result(result, query="什么时候发货"), "")

    def test_full_content_injected_for_attribute_question(self):
        result = {"product_knowledge": [_product(content="## 面料成分\n雪纺")],
                  "product_knowledge_hits": {}}
        text = self.service.format_search_result(result, query="这款面料怎么样")
        self.assertIn("雪纺", text)

    def test_full_content_injected_for_price_question(self):
        result = {"product_knowledge": [_product(content="## 尺码与库存\n拼单23.90")],
                  "product_knowledge_hits": {}}
        text = self.service.format_search_result(result, query="多少钱")
        self.assertIn("23.90", text)


if __name__ == "__main__":
    unittest.main()
