"""B-42 网络诊断 + 逐店人工提醒聚合。"""
import tempfile
import unittest
from pathlib import Path

from core.logistics_tickets import LogisticsTicketStore
from core.network_diagnostics import (check_jev_api, check_llm_api, check_local_db,
                                      check_outbound_internet, run_diagnosis)
from core.reception_attention import per_shop_attention, total_attention
from core.reception_risk_review import RiskReviewStore


def probe_ok(base, **_kwargs):
    return {"reachable": True, "status_code": 200, "latency_ms": 42}


def probe_down(base, **_kwargs):
    return {"reachable": False, "error": "ConnectError", "latency_ms": 999}


def fake_config(db_path):
    values = {"llm.api_base": "https://api.example-llm.cn/v1", "db_path": str(db_path)}
    return lambda key, default=None: values.get(key, default)


class DiagnosticsTests(unittest.TestCase):
    def test_all_ok_with_fake_probe(self):
        import os
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TYPESAFE_API_KEY", None)
            db = Path(folder) / "db.sqlite3"
            import sqlite3
            sqlite3.connect(str(db)).close()
            report = run_diagnosis(config_get=fake_config(db), probe=probe_ok)
            self.assertTrue(report["healthy"])
            self.assertEqual([c["status"] for c in report["checks"]],
                             ["ok", "not_configured", "ok", "ok"])

    def test_network_down_marks_unreachable(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "db.sqlite3"
            import sqlite3
            sqlite3.connect(str(db)).close()
            report = run_diagnosis(config_get=fake_config(db), probe=probe_down)
            self.assertFalse(report["healthy"])
            statuses = {c["name"]: c["status"] for c in report["checks"]}
            self.assertEqual(statuses["llm_api"], "unreachable")
            self.assertEqual(statuses["outbound_internet"], "unreachable")
            self.assertEqual(statuses["local_db"], "ok")

    def test_missing_db_is_error(self):
        with tempfile.TemporaryDirectory() as folder:
            missing = Path(folder) / "nope.sqlite3"
            result = check_local_db(config_get=fake_config(missing))
            self.assertEqual(result["status"], "error")

    def test_jev_configured_but_down(self):
        import os
        from unittest.mock import patch
        with patch.dict(os.environ, {"TYPESAFE_API_KEY": "apikey_test"}):
            result = check_jev_api(probe=probe_down)
        self.assertEqual(result["status"], "unreachable")

    def test_llm_base_from_config(self):
        with tempfile.TemporaryDirectory() as folder:
            result = check_llm_api(config_get=fake_config(Path(folder)), probe=probe_ok)
        self.assertEqual(result["detail"], "https://api.example-llm.cn/v1")


class AttentionTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.risk_store = RiskReviewStore(Path(self.folder.name) / "risk.json")
        self.risk_store.append({"platform": "pinduoduo", "shop_id": "854014318",
                                "key": "k1", "question": "q", "reply": "r"})
        self.tickets = LogisticsTicketStore(Path(self.folder.name) / "t.sqlite3")
        self.tickets.create_ticket(platform="douyin", shop_id="158880699",
                                   ticket_type="intercept", order_id="o1")
        self.manual_rows = [{"shop_key": "854014318", "shop_name": "美姿"}]

    def test_aggregates_three_sources_per_shop(self):
        table = per_shop_attention(risk_store=self.risk_store,
                                   manual_pending=lambda limit=50: self.manual_rows,
                                   ticket_store=self.tickets)
        pdd = table["pinduoduo:854014318"]
        self.assertEqual((pdd["risk_reviews"], pdd["manual_reviews"],
                          pdd["logistics_tickets"], pdd["total"]), (1, 1, 0, 2))
        dy = table["douyin:158880699"]
        self.assertEqual(dy["logistics_tickets"], 1)
        # 排序：待办多的店在前
        keys = list(table)
        self.assertEqual(keys[0], "pinduoduo:854014318")

    def test_totals(self):
        total = total_attention(risk_store=self.risk_store,
                                manual_pending=lambda limit=50: self.manual_rows,
                                ticket_store=self.tickets)
        self.assertEqual(total, 3)

    def test_broken_source_does_not_poison_others(self):
        def broken(limit=50):
            raise RuntimeError("db down")
        table = per_shop_attention(risk_store=self.risk_store,
                                   manual_pending=broken, ticket_store=self.tickets)
        pdd = table["pinduoduo:854014318"]
        self.assertEqual((pdd["risk_reviews"], pdd["manual_reviews"]), (1, 0))

    def test_empty_stores(self):
        empty_risk = RiskReviewStore(Path(self.folder.name) / "empty.json")
        empty_tickets = LogisticsTicketStore(Path(self.folder.name) / "empty.sqlite3")
        table = per_shop_attention(risk_store=empty_risk,
                                   manual_pending=lambda limit=50: [],
                                   ticket_store=empty_tickets)
        self.assertEqual(table, {})
        self.assertEqual(total_attention(risk_store=empty_risk,
                                         manual_pending=lambda limit=50: [],
                                         ticket_store=empty_tickets), 0)


if __name__ == "__main__":
    unittest.main()
