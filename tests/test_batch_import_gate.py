"""批量导入客服知识的答案侧门禁（KnowledgeService.batch_import_customer_service）。"""
import tempfile
import unittest
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from database.knowledge_service import KnowledgeService
from database.models import Base, CustomerServiceKnowledge


class BatchImportGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db_path = Path(self.tmp.name) / "batch_gate.db"
        self.engine = create_engine(f"sqlite:///{db_path}")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)

        self.service = KnowledgeService.__new__(KnowledgeService)  # 不连生产库
        self.service.session_factory = self.Session

    def tearDown(self):
        self.engine.dispose()
        self.tmp.cleanup()

    def _titles(self):
        with self.Session() as session:
            return [row.title for row in session.scalars(
                select(CustomerServiceKnowledge))]

    def test_normal_rows_imported(self):
        rows = [
            {"title": "什么时候发货", "content": "现货48小时内发出，广州发申通。", "tags": "售前"},
            {"title": "掉色了怎么办", "content": "先致歉，请在订单页申请售后并拍下瑕疵照片。", "tags": "售后"},
        ]
        success, skipped = self.service.batch_import_customer_service(3, rows)
        self.assertEqual((success, skipped), (2, 0))
        self.assertEqual(len(self._titles()), 2)

    def test_internal_wording_skipped(self):
        rows = [
            {"title": "未发货怎么退款", "content": "未发货订单可以引导买家申请仅退款", "tags": "售后"},
            {"title": "正常", "content": "现货48小时内发出，广州发申通。", "tags": "售前"},
        ]
        success, skipped = self.service.batch_import_customer_service(3, rows)
        self.assertEqual((success, skipped), (1, 1))
        self.assertEqual(self._titles(), ["正常"])

    def test_generic_probing_answer_skipped(self):
        rows = [
            {"title": "万金油", "content": "亲，您想了解的是哪方面呢？比如 ①尺码建议 ②发货时间。", "tags": ""},
        ]
        success, skipped = self.service.batch_import_customer_service(3, rows)
        self.assertEqual((success, skipped), (0, 1))
        self.assertEqual(self._titles(), [])

    def test_noun_phrase_title_allowed(self):
        """「话术标题」常是名词短语，不是问句，不能按问句标准误杀。"""
        rows = [
            {"title": "发货时间说明", "content": "现货48小时内发出，广州发申通。", "tags": "售前"},
        ]
        success, skipped = self.service.batch_import_customer_service(3, rows)
        self.assertEqual((success, skipped), (1, 0))

    def test_duplicate_still_skipped(self):
        rows = [
            {"title": "什么时候发货", "content": "现货48小时内发出，广州发申通。", "tags": "售前"},
        ]
        self.service.batch_import_customer_service(3, rows)
        success, skipped = self.service.batch_import_customer_service(3, rows)
        self.assertEqual((success, skipped), (0, 1))



    def test_same_content_different_title_skipped(self):
        """Same content with a different title is also skipped.

        Auto-learning stores by question title; one shared answer with
        many titles used to accumulate up to 23 copies per group.
        Retrieval scores by title but injects content, so duplicates
        add no information.
        """
        first = [{"title": "T1", "content": "现货48小时内发出。", "tags": ""}]
        second = [{"title": "T2", "content": "现货48小时内发出。", "tags": ""}]
        self.service.batch_import_customer_service(3, first)
        success, skipped = self.service.batch_import_customer_service(3, second)
        self.assertEqual((success, skipped), (0, 1))
        self.assertEqual(self._titles(), ["T1"])
        third = [{"title": "T2", "content": "预售商品按商品页标注时间发货。", "tags": ""}]
        success, _ = self.service.batch_import_customer_service(3, third)
        self.assertEqual(success, 1)

    def test_disabled_case_does_not_block_import(self):
        """A disabled duplicate does not block re-import."""
        rows = [{"title": "T1", "content": "现货48小时内发出。", "tags": ""}]
        self.service.batch_import_customer_service(3, rows)
        with self.Session() as session:
            row = session.scalars(select(CustomerServiceKnowledge)).first()
            row.enabled = False
            session.commit()
        success, skipped = self.service.batch_import_customer_service(3, rows)
        self.assertEqual((success, skipped), (1, 0))


if __name__ == "__main__":
    unittest.main()
