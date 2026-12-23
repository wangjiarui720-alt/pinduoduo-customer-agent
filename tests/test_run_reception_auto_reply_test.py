import asyncio
import copy
import io
import json
import os
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.embedded_sessions import EmbeddedSessionRegistry
from core.reception_auto_reply import ReceptionAutoReply, ReceptionSnapshot, SendAdapterResult, SendReservation
from scripts.run_reception_auto_reply_test import (EXPECTED_SOURCE, ArmOnceWhenReady, OneShotAcceptance, OneShotEngine,
    add_qa_review, build_parser, choose_existing_douyin, consume_permit, main, make_controller_factory,
    permit_available, permit_path, read_candidate)


SID = "12345678123442348234123456789abc"
PERMIT = "87654321876543218765432187654321"
CANDIDATE = "在的，有什么问题直接说。"


def snapshot(**changes):
    source = ReceptionSnapshot(platform="douyin", session_id=SID, shop_id="private-official-shop",
        operator_id="private-official-operator", customer_uid="private-official-customer",
        conversation_id="private-official-conversation", message_id="private-official-message",
        source_text=EXPECTED_SOURCE, page_epoch="owned-page-epoch", observed_at=1000.0,
        identity_verified=True, direction="incoming", is_latest=True, is_unreplied=True,
        page_ready=True, observation_complete=True, platform_label="抖音", shop_name="private-local-name",
        history=({"role": "user", "content": "private-earlier-message"},), ai_enabled=False,
        auto_reply_enabled=True)
    return replace(source, **changes)


class QaInputTests(unittest.TestCase):
    def test_sdk_rejects_startup_auto_arm_before_environment_or_evidence_changes(self):
        with patch("scripts.run_reception_auto_reply_test.configure_environment") as environment, \
             patch("scripts.run_reception_auto_reply_test.permit_available") as permit, \
             patch("sys.stdout", new=io.StringIO()) as output:
            self.assertEqual(main(["--session-id", SID, "--candidate-file", "reviewed.txt", "--permit-id", PERMIT,
                                   "--send-protocol", "native_sdk_v1", "--arm-once"]), 2)
        environment.assert_not_called()
        permit.assert_not_called()
        self.assertIn("qa_sdk_requires_current_conversation_lock", output.getvalue())
    def test_parser_requires_exact_existing_uuid_and_candidate_file(self):
        args = build_parser().parse_args(["--session-id", "12345678-1234-4234-8234-123456789abc",
                                          "--candidate-file", "reviewed.txt", "--permit-id", PERMIT])
        self.assertEqual(args.session_id, SID)
        self.assertEqual(args.candidate_file, Path("reviewed.txt"))
        self.assertFalse(args.arm_once)
        self.assertEqual(args.permit_id, PERMIT)
        armed = build_parser().parse_args(["--session-id", SID, "--candidate-file", "reviewed.txt",
                                          "--permit-id", PERMIT, "--arm-once"])
        self.assertTrue(armed.arm_once)
        with patch("sys.stderr", new=io.StringIO()), self.assertRaises(SystemExit):
            build_parser().parse_args(["--candidate-file", "reviewed.txt"])
        with patch("sys.stderr", new=io.StringIO()), self.assertRaises(SystemExit):
            build_parser().parse_args(["--session-id", "not-a-uuid", "--candidate-file", "reviewed.txt"])
        with patch("sys.stderr", new=io.StringIO()), self.assertRaises(SystemExit):
            build_parser().parse_args(["--session-id", SID, "--candidate-file", "reviewed.txt"])

    def test_existing_session_lookup_never_creates_or_falls_back_to_another_shop(self):
        with tempfile.TemporaryDirectory() as folder:
            registry = EmbeddedSessionRegistry(Path(folder) / "sessions.json")
            douyin, pdd = registry.create("douyin"), registry.create("pinduoduo")
            self.assertEqual(choose_existing_douyin(registry, douyin["session_id"])["session_id"], douyin["session_id"])
            before = registry.path.read_bytes()
            for sid in (SID, pdd["session_id"]):
                with self.subTest(sid=sid), self.assertRaises(ValueError):
                    choose_existing_douyin(registry, sid)
            self.assertEqual(registry.path.read_bytes(), before)

    def test_sdk_protocol_is_explicit_and_does_not_imply_arming_or_a_permit(self):
        args = build_parser().parse_args(["--session-id", SID, "--candidate-file", "reviewed.txt",
                                          "--permit-id", PERMIT, "--send-protocol", "native_sdk_v1"])
        self.assertEqual(args.send_protocol, "native_sdk_v1")
        self.assertFalse(args.arm_once)
        with patch("sys.stderr", new=io.StringIO()), self.assertRaises(SystemExit):
            build_parser().parse_args(["--session-id", SID, "--candidate-file", "reviewed.txt",
                                       "--permit-id", PERMIT, "--send-protocol", "unreviewed"])

    def test_candidate_is_bounded_plain_utf8_and_preserves_displayed_reply(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "reply.txt"
            path.write_bytes(("\ufeff" + CANDIDATE + "\r\n").encode("utf-8"))
            self.assertEqual(read_candidate(path), CANDIDATE)
            for value in (b"", b"\x00bad", b"\xff", b"x" * 801, b"x" * 4097):
                path.write_bytes(value)
                with self.subTest(size=len(value)), self.assertRaises((ValueError, UnicodeError)):
                    read_candidate(path)

    def test_used_or_partial_permit_refuses_startup_before_ui_and_preserves_result_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            permit = permit_path(PERMIT, folder)
            evidence = Path(folder) / "result.json"
            evidence.write_text("previous immutable result", encoding="utf-8")
            for raw in (b"", b"damaged", b'{"state":"consumed"}'):
                permit.write_bytes(raw)
                with self.subTest(raw=raw), patch("scripts.run_reception_auto_reply_test.PERMIT_DIR", Path(folder)), \
                        patch("scripts.run_reception_auto_reply_test.RESULT_PATH", evidence), \
                        patch("scripts.run_reception_auto_reply_test.configure_environment") as environment, \
                        patch("sys.stdout", new=io.StringIO()):
                    self.assertEqual(main(["--session-id", SID, "--candidate-file", "unread-file.txt",
                                           "--permit-id", PERMIT, "--arm-once"]), 2)
                    environment.assert_not_called()
                    self.assertEqual(permit.read_bytes(), raw)
                    self.assertEqual(evidence.read_text(encoding="utf-8"), "previous immutable result")


class QaEngineTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.delegate = SimpleNamespace(prepare=AsyncMock(return_value={"text": CANDIDATE,
            "jev_available": True, "may_auto_send": True, "reason": "ready", "verdict_summary": "private-gate"}))
        self.engine = OneShotEngine(SID, CANDIDATE, reply_engine=self.delegate,
                                    permit_id=PERMIT, permit_dir=self.folder.name)

    async def test_nonmatching_messages_and_other_sessions_never_call_model_or_jev(self):
        for change in ({"source_text": "自动回复测试"}, {"source_text": EXPECTED_SOURCE + " "},
                       {"session_id": "other-session"}, {"platform": "pinduoduo"},
                       {"identity_verified": False}, {"auto_reply_enabled": False}):
            result = await self.engine(SimpleNamespace(snapshot=snapshot(**change)))
            self.assertFalse(result["may_auto_send"])
            self.assertFalse(self.engine.attempted)
        self.delegate.prepare.assert_not_awaited()
        self.assertFalse(self.engine.permit_path.exists())

    async def test_exact_message_evaluates_direct_reply_with_real_job_context_only_once(self):
        current = snapshot()
        job = SimpleNamespace(snapshot=current)
        result = await self.engine(job)
        self.assertEqual(result["text"], CANDIDATE)
        self.assertTrue(self.engine.attempted)
        self.assertEqual(self.engine.permit_state, "consumed")
        self.assertTrue(self.engine.permit_path.exists())
        self.assertIs(self.engine.snapshot, current)
        kwargs = self.delegate.prepare.await_args.kwargs
        self.assertEqual(kwargs["direct_reply"], CANDIDATE)
        self.assertEqual(kwargs["shop_id"], current.shop_id)
        self.assertEqual(kwargs["customer_uid"], current.customer_uid)
        self.assertEqual(kwargs["history"], current.history)
        self.assertTrue(kwargs["identity_verified"])
        self.assertFalse(kwargs["ai_enabled"])  # A fixed approved candidate still needs JVE.
        duplicate = await self.engine(job)
        self.assertEqual(duplicate["text"], "")
        self.delegate.prepare.assert_awaited_once()

    async def test_overlapping_attempts_cannot_evaluate_twice(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def blocked(**kwargs):
            entered.set()
            await release.wait()
            return {"text": CANDIDATE, "jev_available": True, "may_auto_send": True, "reason": "ready"}

        self.delegate.prepare.side_effect = blocked
        job = SimpleNamespace(snapshot=snapshot())
        first = asyncio.create_task(self.engine(job))
        await entered.wait()
        second = await self.engine(job)
        self.assertFalse(second["may_auto_send"])
        release.set()
        await first
        self.delegate.prepare.assert_awaited_once()

    async def test_changed_candidate_or_gate_failure_cannot_open_another_attempt(self):
        self.delegate.prepare.return_value = {"text": "unreviewed replacement", "jev_available": True,
                                              "may_auto_send": True, "reason": "ready"}
        job = SimpleNamespace(snapshot=snapshot())
        changed = await self.engine(job)
        self.assertEqual(changed["text"], "")
        self.assertFalse(changed["may_auto_send"])
        self.assertFalse(self.engine.candidate_unchanged)
        self.assertTrue(self.engine.attempted)
        await self.engine(job)
        self.delegate.prepare.assert_awaited_once()

    async def test_failed_jev_is_fail_closed_and_still_consumes_one_attempt(self):
        self.delegate.prepare.side_effect = RuntimeError("private provider details")
        result = await self.engine(SimpleNamespace(snapshot=snapshot()))
        self.assertEqual(result["reason"], "jev_error")
        self.assertFalse(result["may_auto_send"])
        self.assertTrue(self.engine.attempted)
        self.assertNotIn("private", json.dumps(result))

    async def test_same_permit_after_restart_and_new_message_cannot_call_jev_again(self):
        await self.engine(SimpleNamespace(snapshot=snapshot()))
        before = self.engine.permit_path.read_bytes()
        other_delegate = SimpleNamespace(prepare=AsyncMock())
        restarted = OneShotEngine(SID, CANDIDATE, permit_id=PERMIT, permit_dir=self.folder.name,
                                  reply_engine=other_delegate)
        result = await restarted(SimpleNamespace(snapshot=snapshot(message_id="new-platform-message-after-restart")))
        self.assertFalse(result["may_auto_send"])
        self.assertEqual(restarted.permit_state, "blocked")
        other_delegate.prepare.assert_not_awaited()
        self.assertEqual(self.engine.permit_path.read_bytes(), before)
        for private in (SID, PERMIT, EXPECTED_SOURCE, CANDIDATE, "private-official"):
            self.assertNotIn(private, before.decode("utf-8"))

    async def test_fsync_failure_preserves_consumption_record_and_never_calls_jev(self):
        with patch("scripts.run_reception_auto_reply_test.os.fsync", side_effect=OSError("synthetic fsync failure")):
            result = await self.engine(SimpleNamespace(snapshot=snapshot()))
        self.assertFalse(result["may_auto_send"])
        self.assertEqual(self.engine.permit_state, "blocked")
        self.assertTrue(self.engine.permit_path.exists())
        self.assertFalse(permit_available(self.engine.permit_path))
        self.delegate.prepare.assert_not_awaited()

    async def test_permit_creation_failure_never_calls_jev_and_has_no_retry(self):
        with patch("scripts.run_reception_auto_reply_test.os.open", side_effect=OSError("synthetic creation failure")):
            result = await self.engine(SimpleNamespace(snapshot=snapshot()))
        self.assertFalse(result["may_auto_send"])
        self.assertEqual(self.engine.permit_state, "blocked")
        await self.engine(SimpleNamespace(snapshot=snapshot(message_id="second-new-message")))
        self.delegate.prepare.assert_not_awaited()

    async def test_consumption_is_flushed_before_jev_evaluation(self):
        order = []
        original_fsync = os.fsync

        def flushed(fd):
            original_fsync(fd)
            order.append("fsync_completed")

        async def evaluated(**kwargs):
            self.assertTrue(self.engine.permit_path.exists())
            order.append("jev_called")
            return {"text": CANDIDATE, "jev_available": True, "may_auto_send": True, "reason": "ready"}

        self.delegate.prepare.side_effect = evaluated
        with patch("scripts.run_reception_auto_reply_test.os.fsync", side_effect=flushed):
            await self.engine(SimpleNamespace(snapshot=snapshot()))
        self.assertEqual(order, ["fsync_completed", "jev_called"])


class QaArmOnceTests(unittest.TestCase):
    def setUp(self):
        self.engine = SimpleNamespace(session_id=SID, attempted=False)
        self.controller = SimpleNamespace(set_enabled=Mock(), _qa_runtime_retired=False)
        self.ui = SimpleNamespace(_disposed=False, browsers={}, page_states={},
                                  auto_controller=self.controller, _restore_auto_controls=Mock())

    def ready(self):
        self.ui.browsers[SID] = SimpleNamespace(session={"platform": "douyin", "session_id": SID})
        self.ui.page_states[SID] = ("ready", "not serialized")

    def test_default_never_arms_and_explicit_flag_waits_ready_then_arms_exactly_once(self):
        default = ArmOnceWhenReady(self.ui, self.engine)
        default.poll()
        self.controller.set_enabled.assert_not_called()
        explicit = ArmOnceWhenReady(self.ui, self.engine, enabled=True)
        explicit.poll()
        self.controller.set_enabled.assert_not_called()
        self.ready()
        explicit.poll()
        explicit.poll()
        self.controller.set_enabled.assert_called_once_with(SID, True)
        self.ui._restore_auto_controls.assert_called_once()

    def test_pause_or_close_before_ready_prevents_later_automatic_arm(self):
        for closing in (True, False):
            with self.subTest(closing=closing):
                self.controller.set_enabled.reset_mock()
                explicit = ArmOnceWhenReady(self.ui, self.engine, enabled=True)
                self.ui._disposed = closing
                self.controller._qa_runtime_retired = not closing
                explicit.poll()
                self.ui._disposed = False
                self.controller._qa_runtime_retired = False
                self.ready()
                explicit.poll()
                self.controller.set_enabled.assert_not_called()


class QaAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "acceptance.json"
        self.engine = SimpleNamespace(session_id=SID, attempted=False, snapshot=snapshot(),
            candidate=CANDIDATE, candidate_unchanged=True, jev_available=True, may_auto_send=True)
        self.controller = SimpleNamespace(core=SimpleNamespace(status_for=Mock(return_value="GENERATING")),
            _sends={}, set_enabled=Mock())
        self.ui = SimpleNamespace(auto_controller=self.controller, _restore_auto_controls=Mock())
        self.output = io.StringIO()
        self.monitor = OneShotAcceptance(self.ui, self.engine, self.path, output=self.output)

    def test_waiting_never_arms_and_initial_submission_keeps_confirmation_polling(self):
        self.monitor.poll()
        self.controller.set_enabled.assert_not_called()
        self.engine.attempted = True
        self.controller.core.status_for.return_value = "SENT_UNVERIFIED"
        self.controller._sends[SID] = {"submitted": True}
        self.monitor.poll()
        self.assertFalse(self.monitor.done)
        self.controller.set_enabled.assert_not_called()
        self.assertEqual(self.monitor.result["state"], "running")
        self.assertEqual(self.monitor.result["attempts"], 1)
        self.assertTrue(self.monitor.result["send_submitted_or_unknown"])
        self.controller.core.status_for.return_value = "SENT"
        self.monitor.poll()
        self.assertTrue(self.monitor.done)
        self.controller.set_enabled.assert_called_once_with(SID, False)
        self.assertTrue(self.monitor.result["platform_message_confirmed"])

    def test_only_final_unverified_after_send_state_clears_stops_without_retry(self):
        self.engine.attempted = True
        self.controller.core.status_for.return_value = "SENT_UNVERIFIED"
        self.controller._sends[SID] = {"submitted": False, "committed": True}
        self.monitor.poll()
        self.assertFalse(self.monitor.done)
        self.controller._sends.clear()
        self.monitor.poll()
        self.assertEqual(self.monitor.result["state"], "unverified")
        self.assertFalse(self.monitor.result["platform_message_confirmed"])
        self.controller.set_enabled.assert_called_once_with(SID, False)

    def test_cancelled_failed_and_review_only_attempts_stop_once(self):
        self.engine.attempted = True
        for status in ("DRAFT_REVIEW", "CANCELLED", "ERROR", "SKIPPED"):
            with self.subTest(status=status):
                self.controller.set_enabled.reset_mock()
                monitor = OneShotAcceptance(self.ui, self.engine, self.path, output=self.output)
                self.controller.core.status_for.return_value = status
                monitor.poll()
                monitor.poll()
                self.assertEqual(monitor.result["state"], "stopped")
                self.controller.set_enabled.assert_called_once_with(SID, False)

    def test_acceptance_json_and_console_contain_no_identity_customer_or_reply_text(self):
        self.engine.attempted = True
        self.controller.core.status_for.return_value = "SENT"
        self.monitor.poll()
        evidence = self.path.read_text(encoding="utf-8") + self.output.getvalue()
        for secret in (SID, "private-official", "private-local", "private-earlier", EXPECTED_SOURCE, CANDIDATE):
            self.assertNotIn(secret, evidence)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["attempts"], 1)

    def test_waiting_telemetry_updates_arming_and_baseline_without_consuming_attempt_or_duplicate_writes(self):
        self.assertFalse(self.monitor.result["target"]["armed"])
        self.assertFalse(self.monitor.result["target"]["baseline_ready"])
        self.assertEqual(self.monitor.result["target"]["exact_marker_observed"], "unknown")
        previous_output = self.output.getvalue()
        self.monitor.poll()
        self.assertEqual(self.output.getvalue(), previous_output)
        self.controller.is_enabled = Mock(return_value=True)
        self.controller.qa_last_status = "BASELINE"
        self.controller.qa_observation_epoch = 3
        self.controller._epochs = {SID: 3}
        self.controller.qa_observation = {"identity_verified": True, "at_latest": True, "is_unreplied": True,
            "composer_empty": True, "exact_marker_observed": "yes", "diagnostic_codes": []}
        self.controller.core._states = {SID: SimpleNamespace(context=("private-id",), baseline_needed=False)}
        self.ui.page_states = {SID: ("ready", "private-page-message")}
        self.monitor.poll()
        target = self.monitor.result["target"]
        self.assertTrue(target["armed"])
        self.assertTrue(target["baseline_ready"])
        self.assertEqual(target["last_status"], "BASELINE")
        self.assertEqual(target["exact_marker_observed"], "yes")
        self.assertEqual(self.monitor.result["attempts"], 0)
        self.controller.set_enabled.assert_not_called()
        self.controller.core.status_for.assert_not_called()
        stable_output = self.output.getvalue()
        self.monitor.poll()
        self.assertEqual(self.output.getvalue(), stable_output)
        self.controller._epochs[SID] += 1
        self.monitor.poll()
        self.assertFalse(self.monitor.result["target"]["baseline_ready"])
        self.assertIsNone(self.monitor.result["target"]["identity_verified"])
        self.assertEqual(self.monitor.result["target"]["exact_marker_observed"], "unknown")
        self.assertNotIn("private", self.path.read_text(encoding="utf-8") + self.output.getvalue())

    def test_telemetry_serializes_only_fixed_status_and_diagnostic_categories(self):
        self.controller.qa_last_status = "private-status-text"
        self.controller.qa_observation = {"identity_verified": False, "at_latest": False,
            "is_unreplied": False, "composer_empty": False, "exact_marker_observed": "no",
            "diagnostic_codes": ["IDENTITY_UNVERIFIED", "INPUT_NOT_EMPTY", "private-provider-error"]}
        self.ui.page_states = {SID: ("private-page-url", "private-customer-text")}
        self.monitor.poll()
        target = self.monitor.result["target"]
        self.assertEqual(target["page_state"], "unknown")
        self.assertEqual(target["last_status"], "OTHER")
        self.assertEqual(target["diagnostic_codes"], ["IDENTITY_UNVERIFIED", "INPUT_NOT_EMPTY", "OTHER_GUARD"])
        self.assertFalse(target["baseline_ready"])
        self.assertNotIn("private", self.path.read_text(encoding="utf-8") + self.output.getvalue())


class QaCoreBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_baseline_and_nonmatching_source_never_consume_attempt_then_confirmed_reply_stops(self):
        with tempfile.TemporaryDirectory() as folder:
            delegate = SimpleNamespace(prepare=AsyncMock(return_value={"text": CANDIDATE, "jev_available": True,
                "may_auto_send": True, "reason": "ready"}))
            engine = OneShotEngine(SID, CANDIDATE, reply_engine=delegate, permit_id=PERMIT, permit_dir=folder)
            core = ReceptionAutoReply(ledger_path=Path(folder) / "ledger.db", reply_engine=engine, clock=lambda: 1000.0)
            core.set_enabled(SID, True)
            self.assertIsNone(core.observe(snapshot()))  # Even exact test text in history is baseline only.
            ignored = core.observe(snapshot(message_id="unrelated-new", source_text="unrelated customer message"))
            self.assertEqual((await core.prepare(ignored)).status, "SKIPPED")
            delegate.prepare.assert_not_awaited()
            self.assertFalse(engine.attempted)
            current = snapshot(message_id="new-test-after-baseline")
            job = core.observe(current)
            prepared = await core.prepare(job)
            reserved = core.reserve_send(prepared, current)
            self.assertIsInstance(reserved, SendReservation)
            controller = SimpleNamespace(core=core, _sends={SID: {"submitted": True}},
                                         set_enabled=Mock(side_effect=core.set_enabled))
            ui = SimpleNamespace(auto_controller=controller, _restore_auto_controls=Mock())
            monitor = OneShotAcceptance(ui, engine, Path(folder) / "qa.json", output=io.StringIO())
            monitor.poll()
            controller.set_enabled.assert_not_called()  # Write-ahead UNVERIFIED still needs confirmation.
            core.complete_send(reserved, SendAdapterResult(status="SENT", reservation_id=reserved.reservation_id,
                platform_confirmed=True, outgoing_message_id="synthetic-platform-outbound"))
            controller._sends.clear()
            monitor.poll()
            self.assertEqual(monitor.result["state"], "passed")
            controller.set_enabled.assert_called_once_with(SID, False)
            delegate.prepare.assert_awaited_once()

    async def test_manual_pause_while_jev_is_inflight_cancels_the_only_attempt(self):
        with tempfile.TemporaryDirectory() as folder:
            entered, release = asyncio.Event(), asyncio.Event()

            async def gate(**kwargs):
                entered.set()
                await release.wait()
                return {"text": CANDIDATE, "jev_available": True, "may_auto_send": True, "reason": "ready"}

            delegate = SimpleNamespace(prepare=AsyncMock(side_effect=gate))
            engine = OneShotEngine(SID, CANDIDATE, reply_engine=delegate, permit_id=PERMIT, permit_dir=folder)
            core = ReceptionAutoReply(ledger_path=Path(folder) / "ledger.db", reply_engine=engine, clock=lambda: 1000.0)
            core.set_enabled(SID, True)
            core.observe(snapshot())
            job = core.observe(snapshot(message_id="new-exact-test"))
            task = asyncio.create_task(core.prepare(job))
            await entered.wait()
            core.mark_manual(SID)
            core.pause(SID)
            release.set()
            self.assertEqual((await task).status, "CANCELLED")
            controller = SimpleNamespace(core=core, _sends={}, set_enabled=Mock())
            monitor = OneShotAcceptance(SimpleNamespace(auto_controller=controller, _restore_auto_controls=Mock()),
                engine, Path(folder) / "qa.json", output=io.StringIO())
            monitor.poll()
            self.assertEqual(monitor.result["state"], "stopped")
            self.assertFalse(monitor.result["send_submitted_or_unknown"])
            await engine(job)
            delegate.prepare.assert_awaited_once()


class QaControllerScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication(["qa-scope-tests"])

    def setUp(self):
        from tests.test_native_auto_reply import configure_immediate_replies
        configure_immediate_replies(self)

    @staticmethod
    def _registry(folder):
        """A registry whose created stores already carry a verified identity.

        create() deliberately yields an unverified session and the arm guard
        refuses those, so a fixture standing for a real store must bind one.
        """
        registry = EmbeddedSessionRegistry(Path(folder) / "sessions.json")
        create = registry.create

        def verified_create(platform, **kwargs):
            record = create(platform, **kwargs)
            registry.bind_verified_identity(record["session_id"], {
                "success": True, "platform": platform,
                "shop_id": "official-" + record["session_id"],
                "user_id": "official-operator"})
            return registry.get(record["session_id"])

        registry.create = verified_create
        return registry

    def test_no_startup_arm_and_only_target_session_gets_send_profile(self):
        from PyQt6.QtWidgets import QWidget
        from core.reception_dom import DEFAULT_PROFILES
        with tempfile.TemporaryDirectory() as folder:
            registry = self._registry(folder)
            a, b, pdd = registry.create("douyin"), registry.create("douyin"), registry.create("pinduoduo")
            host = QWidget()
            host.registry, host.workers, host.browsers = registry, [], {}
            baseline = copy.deepcopy(DEFAULT_PROFILES)
            engine = OneShotEngine(a["session_id"], CANDIDATE, permit_id=PERMIT, permit_dir=folder)
            controller = make_controller_factory(engine)(host)
            try:
                self.assertFalse(controller.is_enabled(a["session_id"]))
                self.assertEqual(controller.confirmation_timeout, 5.0)
                target = controller._profile(a)
                self.assertFalse(target["read_only"])
                self.assertTrue(target["allow_send"])
                self.assertTrue(controller._profile(b)["read_only"])
                self.assertIsNone(controller._profile(pdd))
                self.assertEqual(DEFAULT_PROFILES, baseline)
                controller.set_enabled(b["session_id"], True)
                self.assertFalse(controller.is_enabled(b["session_id"]))
                controller.set_enabled(a["session_id"], True)
                self.assertTrue(controller.is_enabled(a["session_id"]))
                engine._attempted.set()
                controller.set_enabled(a["session_id"], True)
                self.assertFalse(controller.is_enabled(a["session_id"]))
            finally:
                controller.dispose()
                host.deleteLater()
                self.app.processEvents()

    def test_sdk_profile_only_applies_to_exact_target_and_preserves_production_defaults(self):
        from PyQt6.QtWidgets import QWidget
        from core.reception_dom import DEFAULT_PROFILES
        with tempfile.TemporaryDirectory() as folder:
            registry = self._registry(folder)
            a, b = registry.create("douyin"), registry.create("douyin")
            host = QWidget()
            host.registry, host.workers, host.browsers = registry, [], {}
            baseline = copy.deepcopy(DEFAULT_PROFILES)
            engine = OneShotEngine(a["session_id"], CANDIDATE, permit_id=PERMIT, permit_dir=folder)
            controller = make_controller_factory(engine, send_protocol="native_sdk_v1")(host)
            try:
                self.assertEqual(controller._profile(a)["send_protocol"], "native_sdk_v1")
                self.assertEqual(controller.confirmation_timeout, 12.0)
                self.assertTrue(controller._profile(b)["read_only"])
                self.assertFalse(controller.is_enabled(a["session_id"]))
                self.assertFalse(engine.permit_path.exists())
                self.assertEqual(DEFAULT_PROFILES, baseline)
                with self.assertRaises(ValueError):
                    make_controller_factory(engine, send_protocol="unreviewed")
            finally:
                controller.dispose()
                host.deleteLater()
                self.app.processEvents()

    def test_sdk_diagnostic_records_only_fixed_codes(self):
        from scripts.run_reception_auto_reply_test import sanitized_transport_result
        self.assertEqual(sanitized_transport_result({"status": "SENT_UNVERIFIED", "submitted": True,
            "confirmed": False, "diagnostics": ["SDK_SEND_DISPATCHED", "private-service-content"]}),
            {"status": "SENT_UNVERIFIED", "submitted": True, "confirmed": False,
             "diagnostic_codes": ["OTHER", "SDK_SEND_DISPATCHED"]})

    def test_not_latest_old_marker_baselines_then_only_truly_new_eligible_id_reaches_one_shot_jev(self):
        from PyQt6.QtWidgets import QWidget
        from tests.test_native_auto_reply import FakeBrowser, FakeTransport, snapshot as raw_snapshot
        with tempfile.TemporaryDirectory() as folder:
            registry = self._registry(folder)
            session = registry.create("douyin")
            sid = session["session_id"]
            host = QWidget()
            host.registry, host.workers = registry, []
            host.browsers, host.page_states = {sid: FakeBrowser(session)}, {sid: ("ready", "")}
            delegate = SimpleNamespace(prepare=AsyncMock(return_value={"text": CANDIDATE,
                "jev_available": True, "may_auto_send": True, "reason": "ready"}))
            engine = OneShotEngine(sid, CANDIDATE, permit_id=PERMIT, permit_dir=folder, reply_engine=delegate)
            controller = make_controller_factory(engine, arm_once=True)(host)
            transport = FakeTransport()
            controller.transport = transport
            controller.timer.stop()
            try:
                controller.set_enabled(sid, True)
                old = raw_snapshot(session, "historical-test-marker", EXPECTED_SOURCE)
                old.update(account_identity_verified=True,
                    account_state={"login_expired": False, "network_error": False},
                    diagnostics=[], eligibility_diagnostics=["LATEST_POSITION_UNVERIFIED"],
                    at_latest=False, replyable=False)
                controller.tick()
                transport.respond(sid, old)
                first = controller.core._latest[sid]
                self.assertTrue(first.identity_verified)
                self.assertTrue(first.observation_complete)
                self.assertFalse(first.is_latest)
                self.assertFalse(first.is_unreplied)
                self.assertEqual(controller.core.status_for(first), "BASELINE")
                self.assertFalse(controller.core._states[sid].baseline_needed)
                delegate.prepare.assert_not_awaited()
                self.assertFalse(engine.attempted)
                self.assertFalse(engine.permit_path.exists())

                # Eligibility changing cannot turn the same historical ID into
                # a new message, even when its text is the exact test marker.
                same_old = copy.deepcopy(old)
                same_old.update(at_latest=True, replyable=True, eligibility_diagnostics=[])
                controller.tick()
                transport.respond(sid, same_old)
                self.assertEqual(controller.core.last_outcomes[sid].reason, "duplicate_message")
                delegate.prepare.assert_not_awaited()
                self.assertFalse(engine.attempted)

                fresh = raw_snapshot(session, "truly-new-eligible-marker", EXPECTED_SOURCE)
                fresh.update(account_identity_verified=True,
                             account_state={"login_expired": False, "network_error": False},
                             eligibility_diagnostics=[])
                controller.tick()
                transport.respond(sid, fresh)
                deadline = time.monotonic() + 3
                while sid not in controller._prepared and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(0.005)
                self.assertIn(sid, controller._prepared)
                self.assertEqual(controller._pending[sid]["kind"], "before_send")
                delegate.prepare.assert_awaited_once()
                self.assertEqual(delegate.prepare.await_args.kwargs["source_text"], EXPECTED_SOURCE)
                self.assertTrue(engine.attempted)
                self.assertEqual(engine.snapshot.message_id, "truly-new-eligible-marker")
                self.assertTrue(engine.permit_path.exists())
                controller.set_enabled(sid, False)
                transport.respond(sid, fresh)  # The late read cannot dispatch.
                controller.set_enabled(sid, True)
                controller.tick()
                self.assertFalse(controller.is_enabled(sid))
                delegate.prepare.assert_awaited_once()
                self.assertFalse(transport.sends)
            finally:
                controller.dispose()
                self.assertTrue(controller.wait_for_workers(1000))
                self.app.processEvents()
                host.deleteLater()
                self.app.processEvents()

    def test_explicit_runtime_policy_preserves_registry_identity_ai_and_first_history_baseline(self):
        from PyQt6.QtWidgets import QWidget
        from tests.test_native_auto_reply import snapshot as raw_snapshot
        with tempfile.TemporaryDirectory() as folder:
            registry = self._registry(folder)
            session = registry.create("douyin")
            sid = session["session_id"]
            original = registry.path.read_bytes()
            host = QWidget()
            host.registry, host.workers, host.browsers = registry, [], {}
            host.page_states = {sid: ("ready", "")}
            engine = OneShotEngine(sid, CANDIDATE, permit_id=PERMIT, permit_dir=folder)
            controller = make_controller_factory(engine, arm_once=True)(host)
            controller.timer.stop()
            try:
                # 运行时策略不改写注册表偏好（create() 现默认在线）。
                self.assertTrue(controller._session(sid)["auto_reply_enabled"])
                controller.set_enabled(sid, True)
                runtime = controller._session(sid)
                self.assertTrue(runtime["auto_reply_enabled"])
                self.assertEqual(runtime["ai_enabled"], session["ai_enabled"])
                self.assertEqual((runtime["shop_id"], runtime["user_id"]), (session["shop_id"], session["user_id"]))
                _, current = controller._snapshot(sid, raw_snapshot(session, source=EXPECTED_SOURCE))
                self.assertTrue(current.auto_reply_enabled)
                self.assertIsNone(controller.core.observe(current))
                self.assertFalse(engine.attempted)
                self.assertFalse(engine.permit_path.exists())
                controller.set_enabled(sid, False)
                controller.set_enabled(sid, True)
                self.assertFalse(controller.is_enabled(sid))
                # 运行时策略不改写注册表偏好（create() 现默认在线）。
                self.assertTrue(controller._session(sid)["auto_reply_enabled"])
                self.assertEqual(registry.path.read_bytes(), original)
                controller.dispose()
                controller.set_enabled(sid, True)
                self.assertFalse(controller.is_enabled(sid))
            finally:
                controller.dispose()
                host.deleteLater()
                self.app.processEvents()

    def test_official_account_mismatch_revokes_runtime_policy_and_cannot_rearm(self):
        from PyQt6.QtWidgets import QWidget
        from tests.test_native_auto_reply import snapshot as raw_snapshot
        with tempfile.TemporaryDirectory() as folder:
            # This fixture binds the expected official account itself to prove a
            # mismatching page identity revokes the policy, so it must not start
            # from the auto-verified registry the other scope tests use.
            registry = EmbeddedSessionRegistry(Path(folder) / "sessions.json")
            session = registry.create("douyin")
            sid = session["session_id"]
            registry.bind_verified_identity(sid, {"success": True, "platform": "douyin",
                "shop_id": "expected-official-shop", "user_id": "expected-official-operator"})
            original = registry.path.read_bytes()
            host = QWidget()
            host.registry, host.workers, host.browsers = registry, [], {}
            host.page_states = {sid: ("ready", "")}
            engine = OneShotEngine(sid, CANDIDATE, permit_id=PERMIT, permit_dir=folder)
            controller = make_controller_factory(engine, arm_once=True)(host)
            controller.timer.stop()
            try:
                controller.set_enabled(sid, True)
                _, current = controller._snapshot(sid, raw_snapshot(session, source=EXPECTED_SOURCE))
                self.assertFalse(current.identity_verified)
                self.assertFalse(controller.is_enabled(sid))
                # 运行时策略不改写注册表偏好（create() 现默认在线）。
                self.assertTrue(controller._session(sid)["auto_reply_enabled"])
                controller.set_enabled(sid, True)
                self.assertFalse(controller.is_enabled(sid))
                self.assertFalse(engine.permit_path.exists())
                self.assertEqual(registry.path.read_bytes(), original)
            finally:
                controller.dispose()
                host.deleteLater()
                self.app.processEvents()

    def test_review_panel_shows_exact_test_and_candidate_read_only_without_arming(self):
        from PyQt6.QtWidgets import QLabel, QPlainTextEdit, QVBoxLayout, QWidget
        host = QWidget()
        QVBoxLayout(host)
        try:
            add_qa_review(host, CANDIDATE)
            self.assertIn(EXPECTED_SOURCE, host.findChild(QLabel).text())
            self.assertIn("基线", host.findChild(QLabel).text())
            reply = host.findChild(QPlainTextEdit)
            self.assertEqual(reply.toPlainText(), CANDIDATE)
            self.assertTrue(reply.isReadOnly())
        finally:
            host.deleteLater()
            self.app.processEvents()

    def test_qa_snapshot_cache_reports_marker_and_diagnostics_without_observing_or_sending_again(self):
        from PyQt6.QtWidgets import QWidget
        from tests.test_native_auto_reply import snapshot as raw_snapshot
        with tempfile.TemporaryDirectory() as folder:
            registry = self._registry(folder)
            session = registry.create("douyin")
            sid = session["session_id"]
            registry.set_reply_policy(sid, auto_reply_enabled=True)
            host = QWidget()
            host.registry, host.workers, host.browsers = registry, [], {}
            host.page_states = {sid: ("ready", "private-status")}
            host._restore_auto_controls = Mock()
            engine = OneShotEngine(sid, CANDIDATE, permit_id=PERMIT, permit_dir=folder)
            controller = make_controller_factory(engine)(host)
            host.auto_controller = controller
            controller.timer.stop()
            try:
                controller.set_enabled(sid, True)
                raw = raw_snapshot(session, source=EXPECTED_SOURCE)
                raw.update(account_identity_verified=True,
                           account_state={"login_expired": False, "network_error": False})
                _, current = controller._snapshot(sid, raw)
                controller.core.observe(current)
                monitor = OneShotAcceptance(host, engine, Path(folder) / "qa.json", output=io.StringIO())
                self.assertTrue(monitor.result["target"]["baseline_ready"])
                self.assertEqual(monitor.result["target"]["exact_marker_observed"], "yes")
                self.assertFalse(engine.attempted)
                raw["diagnostics"] = ["IDENTITY_UNVERIFIED:private-field", "private-provider-detail"]
                _, blocked = controller._snapshot(sid, raw)
                controller.core.observe(blocked)
                monitor.poll()
                target = monitor.result["target"]
                self.assertFalse(target["baseline_ready"])
                self.assertFalse(target["identity_verified"])
                self.assertEqual(target["diagnostic_codes"], ["IDENTITY_UNVERIFIED", "OTHER_GUARD"])
                evidence = (Path(folder) / "qa.json").read_text(encoding="utf-8")
                self.assertNotIn(sid, evidence)
                self.assertNotIn(EXPECTED_SOURCE, evidence)
                self.assertNotIn("private", evidence)
                self.assertFalse(controller._pending)
                self.assertFalse(controller._sends)
            finally:
                controller.dispose()
                host.deleteLater()
                self.app.processEvents()

    def test_position_proof_cache_and_output_keep_only_finite_bounded_metadata_without_relaxing_latest(self):
        from PyQt6.QtWidgets import QWidget
        from tests.test_native_auto_reply import snapshot as raw_snapshot
        with tempfile.TemporaryDirectory() as folder:
            registry = self._registry(folder)
            session = registry.create("douyin")
            sid = session["session_id"]
            host = QWidget()
            host.registry, host.workers, host.browsers = registry, [], {}
            host.page_states, host._restore_auto_controls = {sid: ("ready", "")}, Mock()
            engine = OneShotEngine(sid, CANDIDATE, permit_id=PERMIT, permit_dir=folder)
            controller = make_controller_factory(engine)(host)
            host.auto_controller = controller
            controller.timer.stop()
            try:
                raw = raw_snapshot(session)
                raw.update(at_latest=False, diagnostics=["NOT_AT_LATEST"])
                valid = {"scroller_count": 1, "scroll_height": 1200, "client_height": 800,
                    "scroll_top": 399.5, "gap_to_bottom": 0.5, "rendered_tail_matches_model": False,
                    "rendered_message_count": 8, "model_count": 9, "last_model_server_id_present": True,
                    "rendered_tail_kind": "unverified"}
                raw["position_proof"] = {**valid, "server_id": "private-message-id", "body": "private-customer-text"}
                _, current = controller._snapshot(sid, raw)
                self.assertFalse(current.is_latest)
                self.assertFalse(current.is_unreplied)
                monitor = OneShotAcceptance(host, engine, Path(folder) / "qa.json", output=io.StringIO())
                self.assertEqual(monitor.result["target"]["position_proof"], valid)
                self.assertIn("NOT_AT_LATEST", monitor.result["target"]["diagnostic_codes"])
                raw["position_proof"] = {"scroller_count": True, "scroll_height": float("nan"),
                    "client_height": float("inf"), "scroll_top": 10 ** 1000, "gap_to_bottom": -5,
                    "rendered_tail_matches_model": "false", "rendered_message_count": -1,
                    "model_count": 1_000_001, "last_model_server_id_present": 1,
                    "rendered_tail_kind": "private-tail-text", "id": "private-message-id"}
                controller._snapshot(sid, raw)
                monitor.poll()
                self.assertEqual(monitor.result["target"]["position_proof"], {"gap_to_bottom": -5})
                evidence = (Path(folder) / "qa.json").read_text(encoding="utf-8")
                self.assertNotIn("private", evidence)
                self.assertNotIn(sid, evidence)
                self.assertFalse(controller._pending)
                self.assertFalse(controller._sends)
                self.assertFalse(engine.attempted)
            finally:
                controller.dispose()
                host.deleteLater()
                self.app.processEvents()

    def test_transport_metadata_keeps_exact_codes_after_final_pause_and_rejects_stale_tokens_and_private_fields(self):
        from PyQt6.QtWidgets import QWidget
        from tests.test_native_auto_reply import FakeBrowser, FakeTransport, snapshot as raw_snapshot
        with tempfile.TemporaryDirectory() as folder:
            registry = self._registry(folder)
            session = registry.create("douyin")
            sid = session["session_id"]
            host = QWidget()
            host.registry, host.workers = registry, []
            host.browsers, host.page_states = {sid: FakeBrowser(session)}, {sid: ("ready", "")}
            host._restore_auto_controls = Mock()
            delegate = SimpleNamespace(prepare=AsyncMock(return_value={"text": CANDIDATE,
                "jev_available": True, "may_auto_send": True, "reason": "ready"}))
            engine = OneShotEngine(sid, CANDIDATE, permit_id=PERMIT, permit_dir=folder, reply_engine=delegate)
            controller = make_controller_factory(engine, arm_once=True)(host)
            host.auto_controller, transport = controller, FakeTransport()
            controller.transport = transport
            controller.timer.stop()
            output, path = io.StringIO(), Path(folder) / "qa.json"
            try:
                controller.set_enabled(sid, True)
                for message_id, source in (("private-history-id", "private-history-text"),
                                           ("private-new-marker-id", EXPECTED_SOURCE)):
                    raw = raw_snapshot(session, message_id, source)
                    raw.update(account_identity_verified=True,
                               account_state={"login_expired": False, "network_error": False})
                    controller.tick()
                    transport.respond(sid, raw)
                deadline = time.monotonic() + 3
                while sid not in controller._prepared and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(0.005)
                self.assertIn(sid, controller._prepared)
                transport.respond(sid, raw)
                self.assertEqual(len(transport.sends), 1)
                token = controller._pending[sid]["token"]
                controller._receive(sid, "expired-token", {"status": "BLOCKED", "submitted": False,
                    "diagnostics": ["SEND_COMMIT_CONTEXT_CHANGED"]})
                self.assertIsNone(controller.qa_last_transport_result)

                exact_codes = ["react_state_timeout", "operation_timeout", "commit_result_unknown",
                    "authorization_revoked", "SEND_PREPARE_CONTEXT_CHANGED", "SEND_PREPARE_INPUT_FAILED",
                    "SEND_COMMIT_CONTEXT_CHANGED", "SEND_COMMIT_GUARD_FAILED", "SEND_COMMIT_LEASE_EXPIRED"]
                transport.respond(sid, {"status": "SENT_UNVERIFIED", "submitted": True, "confirmed": False,
                    "diagnostics": exact_codes + ["SEND_PREPARE_INPUT_FAILED:private-detail", {"private-id": sid}],
                    "before": raw, "after": raw, "operation_id": "private-operation-id", "text": CANDIDATE,
                    "customer_id": "private-customer-id", "url": "private-secret-url"}, "send")
                expected = {"status": "SENT_UNVERIFIED", "submitted": True, "confirmed": False,
                            "diagnostic_codes": sorted(exact_codes + ["OTHER"])}
                self.assertEqual(controller.qa_last_transport_result, expected)
                monitor = OneShotAcceptance(host, engine, path, output=output)
                monitor.poll()
                self.assertFalse(monitor.done)
                self.assertEqual(monitor.result["last_transport_result"], expected)

                controller.set_enabled(sid, False)
                monitor.poll()
                self.assertTrue(monitor.done)
                self.assertEqual(monitor.result["state"], "unverified")
                controller._receive(sid, token, {"status": "BLOCKED", "submitted": False,
                    "diagnostics": ["SEND_PREPARE_INPUT_FAILED"]})
                self.assertEqual(controller.qa_last_transport_result, expected)
                self.assertEqual(monitor.result["last_transport_result"], expected)
                evidence = path.read_text(encoding="utf-8") + output.getvalue()
                for secret in (sid, "private", EXPECTED_SOURCE, CANDIDATE, "operation_id", "before", "after"):
                    self.assertNotIn(secret, evidence)
                delegate.prepare.assert_awaited_once()
            finally:
                controller.dispose()
                self.assertTrue(controller.wait_for_workers(1000))
                self.app.processEvents()
                host.deleteLater()
                self.app.processEvents()


class QaSdkPinnedConversationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication(["sdk-pin-tests"])

    def setUp(self):
        from PyQt6.QtWidgets import QPushButton, QVBoxLayout, QWidget
        from tests.test_native_auto_reply import FakeBrowser, FakeTransport, configure_immediate_replies
        configure_immediate_replies(self)
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.session = self.registry.create("douyin")
        self.sid = self.session["session_id"]
        self.registry.bind_verified_identity(self.sid, {"success": True, "platform": "douyin",
            "shop_id": "official-" + self.sid, "user_id": "official-operator"})
        # registry.create() 默认 auto_reply_enabled=True（新登录店铺默认在线，
        # 产品语义）；本用例验证「显式锁只武装私有运行时、不动全局开关」，
        # 需要先显式置 False 再断言 lock 后保持 False。
        self.registry.set_reply_policy(self.sid, auto_reply_enabled=False)
        self.session = self.registry.get(self.sid)
        self.registry_before = self.registry.path.read_bytes()
        self.host = QWidget()
        QVBoxLayout(self.host)
        self.host.registry, self.host.workers, self.host.current_session_id = self.registry, [], self.sid
        self.browser = FakeBrowser(self.session)
        self.host.browsers, self.host.page_states = {self.sid: self.browser}, {self.sid: ("ready", "")}
        self.host.auto_reply_button = QPushButton("native auto", self.host)
        self.host.auto_reply_button.setCheckable(True)
        self.host._auto_reply_toggled = Mock(side_effect=lambda enabled:
            self.registry.set_reply_policy(self.sid, auto_reply_enabled=enabled))
        self.host.auto_reply_button.toggled.connect(self.host._auto_reply_toggled)
        self.host._restore_auto_controls = Mock(side_effect=lambda: self.host.auto_reply_button.setEnabled(True))
        self.delegate = SimpleNamespace(prepare=AsyncMock(return_value={"text": CANDIDATE,
            "jev_available": True, "may_auto_send": True, "reason": "ready"}))
        self.engine = OneShotEngine(self.sid, CANDIDATE, permit_id=PERMIT, permit_dir=self.folder.name,
                                    reply_engine=self.delegate)
        self.controller = make_controller_factory(self.engine, send_protocol="native_sdk_v1")(self.host)
        self.host.auto_controller = self.controller
        self.transport = FakeTransport()
        self.controller.transport = self.transport
        self.controller.timer.stop()

    def tearDown(self):
        self.controller.dispose()
        self.assertTrue(self.controller.wait_for_workers(1000))
        self.app.processEvents()
        self.host.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def raw(self, message_id="old-history", source=EXPECTED_SOURCE):
        from tests.test_native_auto_reply import snapshot as raw_snapshot
        raw = raw_snapshot(self.session, message_id, source)
        raw.update(account_identity_verified=True, account_state={"login_expired": False, "network_error": False},
                   attachments_present=False, render_pending=False)
        return raw

    def lock(self):
        self.assertTrue(self.controller.lock_current_test_conversation())
        self.transport.respond(self.sid, self.raw())
        self.assertTrue(self.controller.is_enabled(self.sid))

    def assert_no_attempt(self):
        self.assertFalse(self.engine.attempted)
        self.assertFalse(self.engine.permit_path.exists())
        self.delegate.prepare.assert_not_awaited()
        self.assertFalse(self.transport.sends)
        self.assertEqual(self.registry.path.read_bytes(), self.registry_before)

    def prepare_new_marker(self):
        fresh = self.raw("fresh-marker-after-pinned-baseline")
        self.controller.tick()
        self.transport.respond(self.sid, fresh)
        deadline = time.monotonic() + 3
        while self.sid not in self.controller._prepared and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertIn(self.sid, self.controller._prepared)
        self.assertEqual(self.controller._pending[self.sid]["kind"], "before_send")
        return fresh

    def test_only_explicit_lock_arms_private_runtime_then_new_marker_may_evaluate_once(self):
        self.controller.set_enabled(self.sid, True)
        self.assertFalse(self.controller.is_enabled(self.sid))
        asyncio.run(self.engine(SimpleNamespace(snapshot=snapshot(session_id=self.sid))))
        self.assert_no_attempt()
        with self.assertRaisesRegex(ValueError, "requires_current_conversation_lock"):
            make_controller_factory(self.engine, arm_once=True, send_protocol="native_sdk_v1")
        self.lock()
        self.assertTrue(self.controller._session(self.sid)["auto_reply_enabled"])
        self.assertFalse(self.registry.get(self.sid)["auto_reply_enabled"])
        self.assertFalse(self.controller.core._states[self.sid].baseline_needed)
        self.assert_no_attempt()  # The old exact marker read by the lock is only baseline.
        self.controller.tick()
        self.transport.respond(self.sid, self.raw())
        self.assert_no_attempt()
        self.prepare_new_marker()
        self.delegate.prepare.assert_awaited_once()
        self.assertTrue(self.engine.attempted)
        self.assertEqual(self.engine.permit_state, "consumed")
        self.assertEqual(self.registry.path.read_bytes(), self.registry_before)
        monitor = OneShotAcceptance(self.host, self.engine, Path(self.folder.name) / "qa.json", output=io.StringIO())
        self.assertTrue(monitor.result["target"]["test_conversation_locked"])
        output = (Path(self.folder.name) / "qa.json").read_text(encoding="utf-8")
        for private in (self.sid, "official-", "synthetic-document", CANDIDATE, EXPECTED_SOURCE):
            self.assertNotIn(private, output)

    def test_invalid_pin_snapshot_never_arms_or_consumes_and_can_be_explicitly_checked_again(self):
        cases = [{"at_latest": False}, {"composer_empty": False}, {"attachments_present": True},
                 {"attachments_present": None}, {"render_pending": True}, {"account_identity_verified": False},
                 {"diagnostics": ["IDENTITY_UNVERIFIED"]}]
        mismatch = self.raw()["identity"]
        cases += [{"identity": {**mismatch, "shop_id": "another-official-shop"}},
                  {"identity": {**mismatch, "operator_id": "another-official-operator"}}]
        for change in cases:
            with self.subTest(change=change):
                self.assertTrue(self.controller.lock_current_test_conversation())
                raw = self.raw()
                raw.update(change)
                self.transport.respond(self.sid, raw)
                self.assertFalse(self.controller.is_enabled(self.sid))
                self.assertIsNone(self.engine._context_pin)
                self.assert_no_attempt()
        self.lock()
        self.assert_no_attempt()

    def test_changing_customer_retires_the_pin_returning_to_old_customer_cannot_rearm_or_consume(self):
        self.lock()
        other = self.raw("old-customer-B-history")
        other["identity"]["customer_id"] = "different-customer"
        self.controller._snapshot(self.sid, other)
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assertTrue(self.controller._qa_runtime_retired)
        self.controller._snapshot(self.sid, self.raw("new-A-marker"))
        self.controller.set_enabled(self.sid, True)
        self.assertFalse(self.controller.lock_current_test_conversation())
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assert_no_attempt()

    def test_timeout_late_result_page_change_and_pause_cannot_finish_old_lock(self):
        self.assertTrue(self.controller.lock_current_test_conversation())
        self.controller._qa_pin_pending["deadline"] = self.controller.clock() - 1
        self.transport.respond(self.sid, self.raw())
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assertTrue(self.controller.lock_current_test_conversation())
        token = self.controller._qa_pin_pending["token"]
        self.controller._pin_expired(token)
        self.transport.respond(self.sid, self.raw())
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assert_no_attempt()
        self.assertTrue(self.controller.lock_current_test_conversation())
        self.browser.view.loadStarted.emit()
        self.transport.respond(self.sid, self.raw())
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.controller.set_enabled(self.sid, False)
        self.assertFalse(self.controller.lock_current_test_conversation())
        self.assert_no_attempt()

    def test_baseline_storage_failure_cannot_leave_a_successful_pin_armed(self):
        import sqlite3
        self.assertTrue(self.controller.lock_current_test_conversation())
        with patch.object(self.controller.core._ledger, "claim", side_effect=sqlite3.OperationalError("synthetic")):
            self.transport.respond(self.sid, self.raw())
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assertTrue(self.controller._qa_runtime_retired)
        self.assertFalse(self.controller.lock_current_test_conversation())
        self.assert_no_attempt()

    def test_selected_shop_or_bound_identity_change_during_read_blocks_activation(self):
        self.host.current_session_id = "different-local-session"
        self.assertFalse(self.controller.lock_current_test_conversation())
        self.host.current_session_id = self.sid
        self.assertTrue(self.controller.lock_current_test_conversation())
        self.host.current_session_id = "different-local-session"
        self.transport.respond(self.sid, self.raw())
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.host.current_session_id = self.sid
        self.assertTrue(self.controller.lock_current_test_conversation())
        changed = {**self.session, "user_id": "new-bound-operator"}
        with patch.object(self.registry, "get", return_value=changed):
            self.transport.respond(self.sid, self.raw())
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assert_no_attempt()

    def test_inflight_candidate_cannot_send_after_customer_switch_and_pin_never_recovers(self):
        self.lock()
        fresh = self.prepare_new_marker()
        changed = copy.deepcopy(fresh)
        changed["identity"]["customer_id"] = "different-customer"
        self.transport.respond(self.sid, changed)
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assertFalse(self.transport.sends)
        self.controller.set_enabled(self.sid, True)
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.delegate.prepare.assert_awaited_once()
        self.assertEqual(self.engine.permit_state, "consumed")  # A started JVE attempt cannot release its permit.

    def assert_registry_revoked_before_observation(self, revoked):
        self.lock()
        self.controller.tick()  # A read may already have been queued under the earlier verified binding.
        with patch.object(self.registry, "get", return_value=revoked):
            self.transport.respond(self.sid, self.raw("new-marker-after-binding-revoked"))
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assertTrue(self.controller._qa_runtime_retired)
        self.controller.set_enabled(self.sid, True)
        self.assertFalse(self.controller.lock_current_test_conversation())
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assert_no_attempt()

    def test_sdk_cleared_registry_identity_is_not_replaced_by_page_identity(self):
        self.assert_registry_revoked_before_observation({**self.session, "identity_verified": False,
            "shop_id": "", "user_id": "", "verified_at": 0})

    def test_sdk_unverified_registry_flag_retires_even_if_old_official_ids_remain(self):
        self.assert_registry_revoked_before_observation({**self.session, "identity_verified": False})

    def test_sdk_removed_registry_record_permanently_retires_pending_observation(self):
        self.assert_registry_revoked_before_observation(None)

    def test_sdk_registry_account_changed_after_jev_blocks_before_send_and_cannot_repin(self):
        self.lock()
        fresh = self.prepare_new_marker()
        with patch.object(self.registry, "get", return_value={**self.session, "user_id": "different-bound-operator"}):
            self.transport.respond(self.sid, fresh)
        self.assertFalse(self.transport.sends)
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assertFalse(self.controller.lock_current_test_conversation())
        self.delegate.prepare.assert_awaited_once()
        self.assertEqual(self.engine.permit_state, "consumed")

    def test_sdk_last_transport_authorization_reads_raw_registry_and_denies_revoked_binding(self):
        from ui.reception_auto_reply import OwnedPageTransport
        self.lock()
        controller, registry, session, fake = self.controller, self.registry, self.session, self.transport
        checked = []

        class RevokeAtTransportBoundary(OwnedPageTransport):
            def snapshot(self, page, snap_session, snap_profile, snap_callback):
                # 保持 fake 的异步请求协议：tick 的快照请求仍登记到 fake 的
                # pending、由 prepare_new_marker 的 respond 驱动——否则
                # OwnedPageTransport 的同步快照会让 respond 找不到匹配请求。
                fake.snapshot(page, snap_session, snap_profile, snap_callback)

            def send(self, page, current_session, profile, expected, text, callback, *, authorized=None,
                     dispatch_nonce=None):
                # dispatch_nonce 必须接受：_request 的 OwnedPageTransport 分支以
                # authorized=+dispatch_nonce= 调用，缺参 TypeError 会被 dispatch
                # 的 except 吞掉 → send 请求静默失败（checked 永空）。
                revoked = {**session, "identity_verified": False, "shop_id": "", "user_id": "", "verified_at": 0}
                with patch.object(registry, "get", return_value=revoked):
                    allowed = authorized()
                checked.append(allowed)
                if allowed:
                    fake.send(page, current_session, profile, expected, text, callback)
                else:
                    callback({"status": "BLOCKED", "submitted": False, "confirmed": False,
                              "diagnostics": ["authorization_revoked"]})

        # transport 替换必须先于 prepare_new_marker：send 的授权边界只在
        # controller.transport 是 OwnedPageTransport 时挂接（_dispatch_send
        # 按 isinstance 分流，FakeTransport 分支不传 authorized）——旧顺序
        # （先 prepare 后替换）会让 send 请求以无授权边界的 FakeTransport
        # 分支发出，RevokeAtTransportBoundary 永不触达。
        controller.transport = RevokeAtTransportBoundary()
        fresh = self.prepare_new_marker()
        # prepare 产出 job → _PrepareWorker 线程 PREPARED → _pump 先发
        # before_send 新鲜度快照请求（kind=before_send，走 else 分支的
        # transport.snapshot）——respond 后新鲜度通过才发起 send，send 请求
        # 才会以 authorized= 边界进入 RevokeAtTransportBoundary。
        import time as _time
        responded = False
        for _ in range(80):
            self.app.processEvents()
            _time.sleep(0.02)
            if not responded and not checked and fake.pending:
                kind = fake.pending[0][0]
                fake.respond(self.sid, fresh, kind)
                responded = True
            if checked:
                break
        self.assertTrue(checked, "authorization boundary never reached")
        self.assertFalse(fake.sends)
        self.assertFalse(controller.is_enabled(self.sid))
        self.assertFalse(controller.lock_current_test_conversation())
        self.delegate.prepare.assert_awaited_once()
        self.assertEqual(self.engine.permit_state, "consumed")

    def test_sdk_revocation_after_submission_keeps_unknown_and_never_reuses_permit(self):
        self.lock()
        fresh = self.prepare_new_marker()
        self.transport.respond(self.sid, fresh)
        self.assertEqual(len(self.transport.sends), 1)
        self.transport.respond(self.sid, {"status": "SENT_UNVERIFIED", "submitted": True,
            "confirmed": False, "diagnostics": ["SDK_SEND_DISPATCHED"]}, "send")
        revoked = {**self.session, "identity_verified": False, "shop_id": "", "user_id": "", "verified_at": 0}
        with patch.object(self.registry, "get", return_value=revoked):
            self.controller._snapshot(self.sid, fresh)
        self.assertEqual(self.controller.core.status_for(self.engine.snapshot), "SENT_UNVERIFIED")
        self.assertFalse(self.controller.is_enabled(self.sid))
        monitor = OneShotAcceptance(self.host, self.engine, Path(self.folder.name) / "qa.json", output=io.StringIO())
        monitor.poll()
        self.assertEqual(monitor.result["state"], "unverified")
        self.assertTrue(monitor.result["send_submitted_or_unknown"])
        self.controller.set_enabled(self.sid, True)
        self.assertFalse(self.controller.lock_current_test_conversation())
        self.delegate.prepare.assert_awaited_once()
        self.assertEqual(len(self.transport.sends), 1)
        self.assertEqual(self.engine.permit_state, "consumed")

    def test_sdk_panel_disables_native_persistent_toggle_and_exposes_only_explicit_pin_and_stop(self):
        from PyQt6.QtWidgets import QPushButton
        add_qa_review(self.host, CANDIDATE, send_protocol="native_sdk_v1")
        start = self.host.findChild(QPushButton, "qa-lock-current-test-conversation")
        stop = self.host.findChild(QPushButton, "qa-stop-current-test-conversation")
        self.assertFalse(self.host.auto_reply_button.isEnabled())
        self.host._restore_auto_controls()
        self.assertFalse(self.host.auto_reply_button.isEnabled())
        self.host.auto_reply_button.setChecked(True)
        self.host._auto_reply_toggled.assert_not_called()
        self.assert_no_attempt()
        start.click()
        self.assertFalse(start.isEnabled())
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.transport.respond(self.sid, self.raw())
        self.assertTrue(self.controller.is_enabled(self.sid))
        self.assertFalse(start.isEnabled())
        stop.click()
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assertFalse(start.isEnabled())
        self.assertFalse(self.controller.lock_current_test_conversation())
        self.assert_no_attempt()


if __name__ == "__main__":
    unittest.main()
