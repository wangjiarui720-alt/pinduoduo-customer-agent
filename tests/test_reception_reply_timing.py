"""Reply pacing preferences and the one-shot unanswered-timeout fallback.

Pacing is off for every shop until it is saved, so the previous immediate
behaviour is preserved. The fallback is spent at most once per buyer message.
"""
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, patch

from core.reception_auto_reply import ReceptionAutoReply, ReceptionSnapshot
from core.reception_reply_timing import (DEFAULT_TIMING, ReceptionReplyTimingError,
                                         ReceptionReplyTimingStore, cached_timing,
                                         delay_seconds, earliest_send_at, fallback_due,
                                         fallback_text, human_wait_seconds, validate_timing)

FALLBACK = "抱歉让您久等，我帮您核实后马上回复。"
PLATFORM, SHOP = "pinduoduo", "shop-90001"


def timing(**overrides):
    values = dict(DEFAULT_TIMING)
    values.update(overrides)
    return values


class TimingPreferenceTests(unittest.TestCase):
    def test_defaults_are_disabled_and_preserve_immediate_sending(self):
        values = validate_timing({})
        self.assertIs(values["enabled"], False)
        self.assertEqual(earliest_send_at(values, 1000.0), 1000.0)
        self.assertEqual(fallback_text(values), "")
        self.assertEqual(human_wait_seconds(values), 0)
        self.assertEqual(delay_seconds(values), 0)

    def test_enabled_timing_adds_wait_and_delay(self):
        values = validate_timing(timing(enabled=True, human_wait_seconds=20,
                                        first_reply_delay_seconds=3,
                                        followup_reply_delay_seconds=1))
        self.assertEqual(earliest_send_at(values, 1000.0, is_first=True), 1023.0)
        self.assertEqual(earliest_send_at(values, 1000.0, is_first=False), 1021.0)

    def test_ranges_are_enforced(self):
        for bad in ({"human_wait_seconds": 5}, {"human_wait_seconds": 500},
                    {"first_reply_delay_seconds": 99}, {"timeout_fallback_seconds": 1},
                    {"timeout_fallback_seconds": 99999}):
            with self.subTest(bad=bad):
                with self.assertRaises(ReceptionReplyTimingError):
                    validate_timing(timing(**bad))

    def test_fallback_requires_its_own_sentence(self):
        with self.assertRaises(ReceptionReplyTimingError):
            validate_timing(timing(timeout_fallback_enabled=True, fallback_text=""))

    def test_fallback_due_only_after_the_timeout(self):
        values = validate_timing(timing(timeout_fallback_enabled=True,
                                        timeout_fallback_seconds=300, fallback_text=FALLBACK))
        self.assertFalse(fallback_due(values, 1000.0, 1200.0))
        self.assertTrue(fallback_due(values, 1000.0, 1300.0))
        self.assertFalse(fallback_due(values, 1000.0, 1300.0, already_used=True))

    def test_store_round_trip_and_unknown_shop_default(self):
        with tempfile.TemporaryDirectory() as folder:
            store = ReceptionReplyTimingStore(Path(folder) / "timing.json")
            store.save(PLATFORM, SHOP, timing(enabled=True, human_wait_seconds=30))
            self.assertEqual(store.get(PLATFORM, SHOP)["human_wait_seconds"], 30)
            self.assertEqual(store.get("douyin", "other"), DEFAULT_TIMING)
            self.assertTrue(store.clear(PLATFORM, SHOP))
            self.assertEqual(store.get(PLATFORM, SHOP), DEFAULT_TIMING)

    def test_cached_timing_falls_back_to_defaults_on_unreadable_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "timing.json"
            path.write_text("not json", encoding="utf-8")
            store = ReceptionReplyTimingStore(path)
            self.assertEqual(cached_timing(PLATFORM, SHOP, store=store), DEFAULT_TIMING)

    def test_unknown_platform_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            store = ReceptionReplyTimingStore(Path(folder) / "timing.json")
            with self.assertRaises(ReceptionReplyTimingError):
                store.save("taobao", SHOP, timing())


class TimeoutFallbackFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.now = 1000.0
        self.timing = validate_timing(timing(timeout_fallback_enabled=True,
                                             timeout_fallback_seconds=300,
                                             fallback_text=FALLBACK))
        self.engine = AsyncMock(return_value={"text": "草稿", "jev_available": False,
                                              "may_auto_send": False, "reason": "policy_rejected"})
        self.flow = ReceptionAutoReply(ledger_path=Path(self.folder.name) / "ledger.db",
                                       reply_engine=self.engine, clock=lambda: self.now,
                                       timing_loader=lambda platform, shop_id: self.timing)

    def snapshot(self, **changes):
        base = ReceptionSnapshot(platform=PLATFORM, session_id="session-1", shop_id=SHOP,
                                 operator_id="operator-1", customer_uid="buyer-1",
                                 conversation_id="conversation-1", message_id="baseline",
                                 source_text="原有消息", page_epoch=1, observed_at=self.now,
                                 identity_verified=True, direction="incoming", is_latest=True,
                                 is_unreplied=True, page_ready=True, observation_complete=True)
        return replace(base, **changes)

    def incoming(self, **changes):
        return self.snapshot(message_id="message-1", source_text="什么时候发货", **changes)

    def advance(self, seconds):
        self.now += seconds

    def test_fallback_appears_only_after_the_timeout_and_only_once(self):
        self.flow.set_enabled("session-1", True)
        self.assertIsNone(self.flow.observe(self.snapshot()))
        first = self.flow.observe(self.incoming())
        self.assertIsNotNone(first)
        self.assertIsNone(first.metadata)

        prepared = self.run_async(self.flow.prepare(first))
        self.assertEqual(prepared.status, "DRAFT_REVIEW")
        self.flow.reserve_send(prepared, self.incoming())

        self.advance(400)
        second = self.flow.observe(self.incoming(observed_at=self.now))
        self.assertIsNotNone(second)
        self.assertEqual(second.metadata, {"fallback_text": FALLBACK})

        prepared = self.run_async(self.flow.prepare(second))
        self.flow.reserve_send(prepared, self.incoming(observed_at=self.now))
        third = self.flow.observe(self.incoming(observed_at=self.now))
        self.assertIsNone(third.metadata if third else None)

    def test_timeout_sentence_is_consumed_at_exact_deadline_and_only_once(self):
        key = "synthetic-timeout-boundary"
        self.flow._ledger.note_first_seen(key, self.now)
        self.advance(299)
        self.assertEqual(self.flow._consume_fallback(self.incoming(), key), "")
        self.advance(1)
        self.assertEqual(self.flow._consume_fallback(self.incoming(), key), FALLBACK)
        self.advance(1)
        self.assertEqual(self.flow._consume_fallback(self.incoming(), key), "")
        self.engine.assert_not_called()

    def test_timeout_does_not_create_job_after_conversation_was_answered(self):
        self.flow.set_enabled("session-1", True)
        self.assertIsNone(self.flow.observe(self.snapshot()))
        self.assertIsNotNone(self.flow.observe(self.incoming()))
        self.advance(400)
        self.assertIsNone(self.flow.observe(self.incoming(observed_at=self.now, is_unreplied=False)))
        self.engine.assert_not_called()

    def test_disabled_fallback_never_injects_text(self):
        self.timing = validate_timing(timing())
        self.flow.set_enabled("session-1", True)
        self.assertIsNone(self.flow.observe(self.snapshot()))
        job = self.flow.observe(self.incoming())
        self.assertIsNone(job.metadata)
        self.advance(4000)

    def test_global_fallback_used_as_timeout_when_no_shop_timing(self):
        # 无单店超时兜底：回落全局 global_fallback（delay 作超时、content 作文案）。
        self.timing = validate_timing(timing())
        key = "global-timeout-key"
        self.flow._ledger.note_first_seen(key, self.now)
        gf = {"enabled": True, "start": "00:00:00", "end": "23:59:59",
              "delay": 30, "ai_fallback": True, "content": "全局兜底文案"}
        with patch("core.reception_settings.global_fallback", return_value=gf):
            self.advance(29)
            self.assertEqual(self.flow._consume_fallback(self.incoming(), key), "")
            self.advance(1)
            self.assertEqual(self.flow._consume_fallback(self.incoming(), key), "全局兜底文案")
            self.assertEqual(self.flow._consume_fallback(self.incoming(), key), "")

    def run_async(self, coroutine):
        import asyncio
        return asyncio.run(coroutine)


if __name__ == "__main__":
    unittest.main()
