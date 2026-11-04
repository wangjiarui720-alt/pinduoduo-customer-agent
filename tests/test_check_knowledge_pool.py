"""案例池巡检（scripts/check_knowledge_pool.scan_pool）的分类与明细。"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from database.knowledge_service import KnowledgeService
from database.models import Base, CustomerServiceKnowledge
from scripts.check_knowledge_pool import scan_pool


class ScanPoolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        engine = create_engine(f"sqlite:///{Path(self.tmp.name) / 'pool.db'}")
        Base.metadata.create_all(engine)
        self.service = KnowledgeService.__new__(KnowledgeService)
        self.service.session_factory = sessionmaker(bind=engine)
        self.engine = engine

        rows = [
            CustomerServiceKnowledge(shop_id=1, title="什么时候发货",
                                     content="现货48小时内发出，广州发申通。", enabled=True),
            CustomerServiceKnowledge(shop_id=1, title="什么布料",
                                     content="这款页面没标退货包运费服务，就是没有。", enabled=True),
            CustomerServiceKnowledge(shop_id=1, title="人工",
                                     content="裙子安全裤这块我帮您看。", enabled=True),
            CustomerServiceKnowledge(shop_id=1, title="停用的坏案例",
                                     content="引导买家申请仅退款", enabled=False),
        ]
        with self.service.session_factory() as session:
            session.add_all(rows)
            session.commit()

    def tearDown(self):
        self.engine.dispose()
        self.tmp.cleanup()

    def test_scan_only_enabled_and_classifies(self):
        result = scan_pool(self.service)
        self.assertEqual(result["total"], 3)  # 停用条目不计
        self.assertEqual(result["breakdown"]["跑题"], 1)
        self.assertEqual(result["breakdown"]["承接型"], 1)
        self.assertEqual(result["breakdown"]["答案不合格"], 0)
        reasons = {item["id"]: item["reason"] for item in result["bad"]}
        self.assertEqual(len(reasons), 2)
        for item in result["bad"]:
            self.assertIn(item["reason"], ("跑题", "承接型"))
            self.assertIn("title", item)
            self.assertIn("shop_id", item)

    def test_clean_pool_passes(self):
        with self.service.session_factory() as session:
            for row in session.scalars(select(CustomerServiceKnowledge)):
                if row.title != "什么时候发货":
                    row.enabled = False
            session.commit()
        result = scan_pool(self.service)
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["bad"], [])


if __name__ == "__main__":
    unittest.main()
