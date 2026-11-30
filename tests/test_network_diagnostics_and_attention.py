"""B-42 网络诊断 + 逐店人工提醒聚合。"""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from Agent.CustomerAgent.custom.jev_client import JevClient
from core.logistics_tickets import LogisticsTicketStore
from core.network_diagnostics import (check_jev_api, check_llm_api, check_local_db,
                                      check_outbound_internet, run_diagnosis)
from core.quota_client import QuotaClient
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
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {}, clear=True):
            db = Path(folder) / "db.sqlite3"
            import sqlite3
            sqlite3.connect(str(db)).close()
            report = run_diagnosis(config_get=fake_config(db), probe=probe_ok)
            self.assertTrue(report["healthy"])
            self.assertEqual([c["status"] for c in report["checks"]],
                             ["ok", "not_configured", "ok", "ok"])

    def test_network_down_marks_unreachable(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {}, clear=True):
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
        def unreachable(request):
            raise httpx.ConnectError("private transport detail", request=request)

        client = JevClient(api_key="synthetic-key", enabled=True,
                           transport=httpx.MockTransport(unreachable))
        result = check_jev_api(client=client)
        self.assertEqual(result["status"], "unreachable")
        self.assertNotIn("private transport detail", result["detail"])

    def test_jev_diagnosis_uses_configured_decision_endpoint_and_reports_403(self):
        def forbidden(request):
            self.assertEqual(request.method, "POST")
            self.assertEqual(str(request.url), "https://jev.example.test/v1/systemone")
            self.assertEqual(request.headers["Authorization"], "Bearer synthetic-key")
            body = json.loads(request.content)
            self.assertEqual(body["model"], "synthetic-jev-model")
            self.assertEqual(body["questions"]["diagnostic"]["type"], "noul")
            return httpx.Response(403, text="provider body with private detail")

        with patch.dict(os.environ, {"TYPESAFE_API_KEY": "synthetic-key",
                                    "TYPESAFE_API_BASE": "https://wrong.example.test",
                                    "PDD_JEV_API_BASE": "https://jev.example.test",
                                    "PDD_JEV_MODEL": "synthetic-jev-model"}, clear=True):
            client = JevClient(enabled=True, transport=httpx.MockTransport(forbidden))
            result = check_jev_api(client=client)
        self.assertEqual(result["status"], "error")
        self.assertIn("403", result["detail"])
        self.assertIn("拒绝", result["detail"])
        self.assertNotIn("synthetic-key", result["detail"])
        self.assertNotIn("private detail", result["detail"])

    def test_jev_diagnosis_requires_a_valid_answer_to_its_question(self):
        cases = [({"diagnostic": {"type": "noul", "noul": 0.8}}, "ok"),
                 ({}, "error"),
                 ({"unrelated": {"type": "noul", "noul": 0.8}}, "error"),
                 ({"diagnostic": {"type": "noul"}}, "error"),
                 ({"diagnostic": {"type": "noul", "noul": 1.5}}, "error")]
        for answers, expected in cases:
            with self.subTest(answers=answers):
                transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"answers": answers}))
                client = JevClient(api_key="synthetic-key", enabled=True, transport=transport)
                self.assertEqual(check_jev_api(client=client)["status"], expected)

    def test_llm_base_from_config(self):
        with tempfile.TemporaryDirectory() as folder:
            result = check_llm_api(config_get=fake_config(Path(folder)), probe=probe_ok)
        self.assertEqual(result["detail"], "https://api.example-llm.cn/v1")

    def test_quota_diagnosis_gets_a_response_without_updating_account_or_replaying_usage(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            outbox = path / "usage.jsonl"
            existing = b'{"id":"queued-sample","count":1}\n'
            outbox.write_bytes(existing)
            with patch.multiple("core.quota_client", _CREDENTIALS=path / "credentials.json",
                                _PROFILE_CACHE=path / "profile.json", _OUTBOX=outbox), \
                 patch("core.quota_client.httpx.get", return_value=httpx.Response(200, json={"plan": "synthetic"})) as get, \
                 patch("core.quota_client.httpx.post") as post:
                client = QuotaClient()
                self.assertFalse(client.check_quota_response())
                get.assert_not_called()
                client._token = "synthetic"
                client._token_expires_at = time.time() + 60
                self.assertTrue(client.check_quota_response())
                get.assert_called_once()
                self.assertIn("/api/quota?_=", get.call_args.args[0])
                post.assert_not_called()
                self.assertIsNone(client.snapshot())
                self.assertFalse((path / "profile.json").exists())
                self.assertEqual(outbox.read_bytes(), existing)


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
