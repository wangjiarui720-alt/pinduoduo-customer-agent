"""营业时间门禁（B-28）：默认关闭，开启 enforce 后营业时间外取消自动回复。"""
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock

from core.reception_auto_reply import ReceptionAutoReply, ReceptionSnapshot
from core.reception_business_hours import BLOCK_REASON, business_hours_block_reason, is_within_business_hours

PLATFORM, SHOP = "pinduoduo", "shop-90001"


def cfg(start, end, enforce):
    def config_get(key, default=None):
        return {
            "business_hours.start": start,
            "business_hours.end": end,
            "business_hours.enforce": enforce,
        }.get(key, default)

    return config_get


class BusinessHoursWindowTests(unittest.TestCase):
    def test_disabled_by_default_even_outside_hours(self):
        for missing in (cfg("", "18:00", True), cfg("09:00", "", True),
                        cfg("bad", "18:00", True), cfg("09:00", "18:00", False)):
            with self.subTest(missing=missing):
                self.assertIsNone(business_hours_block_reason(
                    datetime(2026, 11, 8, 23, 0), config_get=missing))

    def test_enforced_block_outside_window(self):
        config_get = cfg("09:00", "18:00", True)
        self.assertIsNone(business_hours_block_reason(
            datetime(2026, 11, 8, 10, 0), config_get=config_get))
        self.assertIsNone(business_hours_block_reason(
            datetime(2026, 11, 8, 17, 59), config_get=config_get))
        self.assertEqual(business_hours_block_reason(
            datetime(2026, 11, 8, 18, 0), config_get=config_get), BLOCK_REASON)
        self.assertEqual(business_hours_block_reason(
            datetime(2026, 11, 8, 8, 59), config_get=config_get), BLOCK_REASON)

    def test_overnight_window_wraps(self):
        config_get = cfg("22:00", "06:00", True)
        self.assertTrue(is_within_business_hours(
            datetime(2026, 11, 8, 23, 30), config_get=config_get))
        self.assertTrue(is_within_business_hours(
            datetime(2026, 11, 8, 1, 0), config_get=config_get))
        self.assertEqual(business_hours_block_reason(
            datetime(2026, 11, 8, 12, 0), config_get=config_get), BLOCK_REASON)

    def test_equal_start_end_is_never_enforced(self):
        self.assertIsNone(business_hours_block_reason(
            datetime(2026, 11, 8, 12, 0), config_get=cfg("09:00", "09:00", True)))

    def test_unreadable_config_fails_open(self):
        self.assertIsNone(business_hours_block_reason(config_get=lambda key, default=None: (_ for _ in ()).throw(
            RuntimeError("boom"))))


class PrepareGateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.engine = AsyncMock(return_value={"text": "草稿", "jev_available": False,
                                              "may_auto_send": True, "reason": "ready"})
        self.flow = ReceptionAutoReply(ledger_path=Path(self.folder.name) / "ledger.db",
                                       reply_engine=self.engine, clock=lambda: 1000.0)

    def snapshot(self, **changes):
        base = ReceptionSnapshot(platform=PLATFORM, session_id="session-1", shop_id=SHOP,
                                 operator_id="operator-1", customer_uid="buyer-1",
                                 conversation_id="conversation-1", message_id="baseline",
                                 source_text="原有消息", page_epoch=1, observed_at=1000.0,
                                 identity_verified=True, direction="incoming", is_latest=True,
                                 is_unreplied=True, page_ready=True, observation_complete=True)
        return replace(base, **changes)

    def incoming(self, **changes):
        return self.snapshot(message_id="message-1", source_text="什么时候发货", **changes)

    def run_async(self, coroutine):
        import asyncio
        return asyncio.run(coroutine)

    def test_outside_hours_cancels_before_generation(self):
        self.flow.set_enabled("session-1", True)
        self.assertIsNone(self.flow.observe(self.snapshot()))
        job = self.flow.observe(self.incoming())
        self.assertIsNotNone(job)
        with unittest.mock.patch.object(ReceptionAutoReply, "_business_hours_block_reason",
                                        staticmethod(lambda now=None: BLOCK_REASON)):
            prepared = self.run_async(self.flow.prepare(job))
        self.assertEqual(prepared.status, "CANCELLED")
        self.assertEqual(prepared.reason, BLOCK_REASON)
        self.engine.assert_not_awaited()

    def test_inside_hours_generates_normally(self):
        self.flow.set_enabled("session-1", True)
        self.flow.observe(self.snapshot())
        job = self.flow.observe(self.incoming())
        with unittest.mock.patch.object(ReceptionAutoReply, "_business_hours_block_reason",
                                        staticmethod(lambda now=None: None)):
            prepared = self.run_async(self.flow.prepare(job))
        self.assertNotEqual(prepared.status, "CANCELLED")
        self.engine.assert_awaited()


if __name__ == "__main__":
    unittest.main()
