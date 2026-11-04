"""通用基础规则的读取与编辑（KnowledgeService.list_base_rules / update_base_rule）。"""
import tempfile
import unittest
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database.knowledge_service import KnowledgeService
from database.models import Base, KnowledgeMetaEntry


class BaseRuleAdminTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db_path = Path(self.tmp.name) / "base_rules.db"
        self.engine = create_engine(f"sqlite:///{db_path}")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)

        self.service = KnowledgeService.__new__(KnowledgeService)  # 不连生产库
        self.service.session_factory = self.Session

        with self.Session() as session:
            session.add(KnowledgeMetaEntry(
                shop_id=0, source_type="customer_service", source_id=0,
                scenario="质量问题", section_title="售后-质量问题",
                aliases="掉色|破损", answer="先致歉，引导申请售后。",
                enabled=True, priority=10,
            ))
            session.add(KnowledgeMetaEntry(
                shop_id=5, source_type="customer_service", source_id=0,
                scenario="本店专属", section_title="店铺规则",
                aliases="本店", answer="只属于这家店。",
                enabled=True, priority=10,
            ))
            session.commit()

    def tearDown(self):
        self.engine.dispose()
        self.tmp.cleanup()

    def _rule(self, shop_id):
        with self.Session() as session:
            return session.query(KnowledgeMetaEntry).filter_by(shop_id=shop_id).one()

    def test_list_returns_only_global_rules(self):
        rules = self.service.list_base_rules()
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0].shop_id, 0)
        self.assertEqual(rules[0].section_title, "售后-质量问题")

    def test_update_changes_fields(self):
        rule = self._rule(0)
        ok = self.service.update_base_rule(
            rule.id, scenario="质量缺陷", aliases="掉色|起球",
            answer="先致歉并引导退货退款。", enabled=False)
        self.assertTrue(ok)
        updated = self._rule(0)
        self.assertEqual(updated.scenario, "质量缺陷")
        self.assertEqual(updated.aliases, "掉色|起球")
        self.assertEqual(updated.answer, "先致歉并引导退货退款。")
        self.assertFalse(updated.enabled)

    def test_partial_update_keeps_other_fields(self):
        rule = self._rule(0)
        self.assertTrue(self.service.update_base_rule(rule.id, enabled=False))
        updated = self._rule(0)
        self.assertFalse(updated.enabled)
        self.assertEqual(updated.aliases, "掉色|破损")
        self.assertEqual(updated.answer, "先致歉，引导申请售后。")

    def test_blank_answer_rejected(self):
        rule = self._rule(0)
        with self.assertRaises(ValueError):
            self.service.update_base_rule(rule.id, answer="   ")
        self.assertEqual(self._rule(0).answer, "先致歉，引导申请售后。")

    def test_shop_rule_cannot_be_edited_as_global(self):
        shop_rule = self._rule(5)
        self.assertFalse(self.service.update_base_rule(shop_rule.id, answer="改掉"))
        self.assertEqual(self._rule(5).answer, "只属于这家店。")

    def test_missing_id_returns_false(self):
        self.assertFalse(self.service.update_base_rule(9999, enabled=False))


if __name__ == "__main__":
    unittest.main()
