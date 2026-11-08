# -*- coding: utf-8 -*-
"""退款执行器：状态机（提交≠完成，独立状态读才算证明）。"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, Path(__file__).resolve().parents[1].as_posix())

from core.aftersale_executor import (AftersaleTransportError,
                                     PlaceholderAftersaleTransport,
                                     RefundExecutor)


class FakeTransport:
    """可控传输层：按脚本返回/抛错。"""

    def __init__(self, refund_id="r-1", status_after="AGREE",
                 submit_error=None, status_error=None, found=True):
        self.refund_id = refund_id
        self.status_after = status_after
        self.submit_error = submit_error
        self.status_error = status_error
        self.found = found
        self.submissions = []

    def find_refund(self, *, platform, shop_id, order_id):
        return self.refund_id if (self.found and order_id) else None

    def submit_refund_decision(self, *, refund_id, decision):
        if self.submit_error:
            raise self.submit_error
        self.submissions.append((refund_id, decision))
        return {"ok": True, "refund_id": refund_id}

    def refund_status(self, *, refund_id):
        if self.status_error:
            raise self.status_error
        return {"status": self.status_after, "refund_id": refund_id}


class ExecutorTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "exec.sqlite3"

    def test_happy_path_approve_confirmed_with_evidence(self):
        executor = RefundExecutor(FakeTransport(status_after="AGREE"),
                                  path=self.path)
        result = executor.execute(decision="auto_approve", order_id="o-1",
                                  shop_id="s-1")
        self.assertEqual(result["status"], "confirmed")
        record = executor.list_actions()[0]
        self.assertEqual(record["decision"], "approve")
        self.assertIn("official", record["evidence"])
        self.assertIn("submission", record["evidence"])
        self.assertIsNotNone(record["confirmed_at"])

    def test_reject_confirmed(self):
        executor = RefundExecutor(FakeTransport(status_after="REJECT"),
                                  path=self.path)
        result = executor.execute(decision="auto_reject", order_id="o-2")
        self.assertEqual(result["status"], "confirmed")

    def test_status_mismatch_stays_unverified(self):
        executor = RefundExecutor(FakeTransport(status_after="PENDING"),
                                  path=self.path)
        result = executor.execute(decision="auto_approve", order_id="o-3")
        self.assertEqual(result["status"], "submitted_unverified")
        self.assertEqual(executor.list_actions()[0]["status"],
                         "submitted_unverified")

    def test_submit_transport_error_records_failed(self):
        executor = RefundExecutor(FakeTransport(
            submit_error=AftersaleTransportError("端点未接入")), path=self.path)
        result = executor.execute(decision="auto_approve", order_id="o-4")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(executor.list_actions()[0]["status"], "failed")

    def test_status_read_error_keeps_unverified(self):
        executor = RefundExecutor(FakeTransport(
            status_error=AftersaleTransportError("读失败")), path=self.path)
        result = executor.execute(decision="auto_approve", order_id="o-5")
        self.assertEqual(result["status"], "submitted_unverified")

    def test_placeholder_transport_refuses_and_records_failed(self):
        executor = RefundExecutor(path=self.path)  # 占位传输层：绝不伪造提交
        result = executor.execute(decision="auto_approve", order_id="o-7")
        self.assertEqual(result["status"], "failed")
        self.assertIn("未接入", result["error"])
        self.assertEqual(executor.list_actions()[0]["status"], "failed")

    def test_human_decision_rejected(self):
        executor = RefundExecutor(FakeTransport(), path=self.path)
        with self.assertRaises(ValueError):
            executor.execute(decision="human", order_id="o-8")
        with self.assertRaises(ValueError):
            executor.execute(decision="", order_id="o-8")
        self.assertEqual(executor.list_actions(), [])

    def test_refund_not_found_fails_without_submission(self):
        executor = RefundExecutor(FakeTransport(found=False), path=self.path)
        result = executor.execute(decision="auto_approve", order_id="")
        self.assertEqual(result["status"], "failed")
        self.assertIn("未定位到售后单", result["error"])


if __name__ == "__main__":
    unittest.main()
