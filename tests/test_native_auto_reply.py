import asyncio
import copy
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QApplication, QWidget, QDialog, QPlainTextEdit

from core.embedded_sessions import EmbeddedSessionRegistry
from core.reception_auto_reply import ReceptionAutoReply
from ui.reception_auto_reply import NativeAutoReplyController, OwnedPageTransport, _PrepareWorker


def configure_immediate_replies(test):
    """Keep fixture timing explicit for transport tests with a fixed clock."""
    test.enterContext(patch("core.reception_settings._default_config", {
        "reply_time": {"first": 0, "normal": 0},
        "human_coop": {"enabled": False, "wait": 30},
    }))
    test.enterContext(patch("core.reception_reply_timing.cached_timing", return_value={"enabled": False}))


def snapshot(session, message_id="baseline", source="customer question", *, outgoing=None):
    identity = {"shop_id": "official-" + session["session_id"], "operator_id": "official-operator",
                "customer_id": "official-customer", "conversation_id": "official-conversation"}
    incoming = {"message_id": message_id, "id_kind": "platform", "direction": "inbound", "kind": "text",
                "text": source, "conversation_id": identity["conversation_id"]}
    messages = [incoming]
    if outgoing is not None:
        messages.append({"message_id": "new-platform-outgoing-id", "id_kind": "platform", "direction": "outbound",
                         "kind": "text", "text": outgoing, "conversation_id": identity["conversation_id"]})
    result = {"schema_version": 1, "platform": session["platform"], "adapter_verified": True,
        "diagnostics": [], "identity": identity,
        "identity_sources": {key: {"kind": "dom_attribute", "selector": "#official-identity",
            "attribute": "data-official-id", "evidence": "synthetic test fixture"} for key in identity},
        "messages": messages, "latest_inbound": incoming, "at_latest": True, "composer_empty": True,
        "send_enabled": True, "replyable": outgoing is None,
        # Native-account readers downgrade identity_verified unless the page
        # reports an independently verified account. Supply it so the synthetic
        # frame stands for a verified observation.
        "account_identity_verified": True,
        "account_state": {"login_expired": False, "network_error": False},
        "baseline": {"document_epoch": "synthetic-document", "message_ids": [m["message_id"] for m in messages],
            "latest_message_id": messages[-1]["message_id"], "latest_inbound_id": incoming["message_id"],
            "latest_inbound_text": incoming["text"], "latest_inbound_kind": "text"}}
    if outgoing is not None and session["platform"] == "pinduoduo":
        # A fake transport's successful receipt stands for an independently
        # verified history read, not merely the editor's optimistic echo.
        result["observation_source"] = "official_pdd_history"
        result["delivery_evidence"] = {"source": "same_origin_fresh_history", "account_verified": True,
            "request_correlated": True, "submitted_attempt_matched": True,
            "outbound_id": messages[-1]["message_id"], "inbound_id": message_id}
    return result


def with_messages(raw, messages):
    result = copy.deepcopy(raw)
    incoming = next((message for message in reversed(messages) if message["direction"] == "inbound"), {})
    result.update(messages=copy.deepcopy(messages), latest_inbound=copy.deepcopy(incoming))
    result["baseline"].update(message_ids=[message["message_id"] for message in messages],
        latest_message_id=messages[-1]["message_id"], latest_inbound_id=incoming.get("message_id", ""),
        latest_inbound_text=incoming.get("text", ""), latest_inbound_kind=incoming.get("kind", ""))
    return result


class FakeView(QObject):
    loadStarted = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.owned_page = object()

    def page(self):
        return self.owned_page


class FakeBrowser:
    def __init__(self, session):
        self.session, self.view = session, FakeView()


class FakeTransport:
    def __init__(self):
        self.owner = threading.get_ident()
        self.pending = []
        self.calls = []

    def snapshot(self, page, session, profile, callback):
        assert threading.get_ident() == self.owner
        self.pending.append(("snapshot", session["session_id"], callback))
        self.calls.append(("snapshot", session["session_id"], page))

    def send(self, page, session, profile, expected, text, callback):
        assert threading.get_ident() == self.owner
        self.pending.append(("send", session["session_id"], callback))
        self.calls.append(("send", session["session_id"], page))

    def respond(self, sid, raw, kind="snapshot"):
        for index, (request_kind, request_sid, callback) in enumerate(self.pending):
            if request_sid == sid and request_kind == kind:
                self.pending.pop(index)
                callback(raw)
                return
        raise AssertionError("No matching fake asynchronous request")

    @property
    def sends(self):
        return [call for call in self.calls if call[0] == "send"]


class QueuedTransport(FakeTransport):
    def __init__(self, *, raise_after_queue=False):
        super().__init__()
        self.raise_after_queue = raise_after_queue
        self.completed_side_effects = 0

    def send(self, page, session, profile, expected, text, callback):
        super().send(page, session, profile, expected, text, callback)
        if self.raise_after_queue:
            raise RuntimeError("synthetic transport error after dispatch")

    def execute_queued(self, sid):
        self.completed_side_effects += 1
        self.respond(sid, {"status": "SENT_UNVERIFIED", "submitted": True}, "send")


class QueuedCommitPage:
    """Synthetic asynchronous Qt-JS boundary, with no platform/browser access."""

    def __init__(self):
        self.calls, self.pending = [], []
        self.automatic_commit_result = None
        self.raise_after_commit_queue = False

    def runJavaScript(self, script, callback):
        self.calls.append(script)
        if script == "commit-script" and self.automatic_commit_result is not None:
            callback(copy.deepcopy(self.automatic_commit_result))
        else:
            self.pending.append((script, callback))
        if script == "commit-script" and self.raise_after_commit_queue:
            raise RuntimeError("synthetic queue accepted before callback failure")

    def respond(self, script, result):
        for index, (pending_script, callback) in enumerate(self.pending):
            if pending_script == script:
                self.pending.pop(index)
                callback(result)
                return
        raise AssertionError("No matching queued synthetic script")


class RecordingOwnedPageTransport(OwnedPageTransport):
    def __init__(self, **options):
        super().__init__(**options)
        self.results = []

    def send(self, page, session, profile, expected, text, callback, **options):
        def record(raw):
            self.results.append(copy.deepcopy(raw))
            callback(raw)

        super().send(page, session, profile, expected, text, record, **options)


class NativeAutoReplyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["native-auto-reply-tests"])

    def setUp(self):
        configure_immediate_replies(self)
        # 会员额度守卫读取真实凭据文件；服务端不可达时无快照会 fail-closed，
        # 令 prepare 在生成前被 CANCELLED。守卫语义不在本套件被测范围内。
        _quota_patcher = patch.object(ReceptionAutoReply, "_quota_block_reason",
                                      staticmethod(lambda: None))
        _quota_patcher.start()
        self.addCleanup(_quota_patcher.stop)
        self.temporary = tempfile.TemporaryDirectory()
        self.path = Path(self.temporary.name)
        self.now = 1000.0
        self.registry = EmbeddedSessionRegistry(self.path / "sessions.json")
        self.a = self.registry.create("pinduoduo", "local shop A")
        self.b = self.registry.create("douyin", "local shop B")
        for session in (self.a, self.b):
            self.registry.set_reply_policy(session["session_id"], auto_reply_enabled=True, ai_enabled=True)
            # Arming requires a store whose platform identity has been verified.
            # create() deliberately yields an unverified session, so bind one
            # here; tests of the unverified guard bind nothing and assert it.
            self.registry.bind_verified_identity(session["session_id"], {
                "success": True, "platform": session["platform"],
                "shop_id": "official-" + session["session_id"], "user_id": "official-operator"})
        self.a = self.registry.get(self.a["session_id"])
        self.b = self.registry.get(self.b["session_id"])
        self.host = QWidget()
        self.host.registry = self.registry
        self.host.workers = []
        self.host.current_session_id = self.a["session_id"]
        self.host.browsers = {session["session_id"]: FakeBrowser(session) for session in (self.a, self.b)}
        self.host.page_states = {session["session_id"]: ("ready", "") for session in (self.a, self.b)}
        self.engine = AsyncMock(return_value={"text": "safe candidate", "jev_available": True,
                                              "may_auto_send": True, "reason": "ready", "verdict_summary": "review result"})
        self.core = ReceptionAutoReply(ledger_path=self.path / "dedupe.db", reply_engine=self.engine, clock=lambda: self.now)
        self.transport = FakeTransport()
        self.controller = NativeAutoReplyController(self.host, core=self.core, transport=self.transport,
            clock=lambda: self.now, autostart=False)
        self.statuses, self.drafts = [], []
        self.controller.status_changed.connect(lambda *values: self.statuses.append(values))
        self.controller.draft_ready.connect(lambda *values: self.drafts.append(values))

    def tearDown(self):
        try:
            self.controller.dispose()
            self.spin(lambda: not self.host.workers)
            self.host.close()
            self.host.deleteLater()
            self.app.processEvents()
            self.temporary.cleanup()
        finally:
            self.doCleanups()

    def spin(self, predicate, seconds=3):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.005)
        self.fail("Asynchronous Qt test did not reach expected state")

    def arm_and_baseline(self, session=None):
        session = session or self.a
        sid = session["session_id"]
        self.controller.set_enabled(sid, True)
        self.controller.tick()
        self.transport.respond(sid, snapshot(session))
        self.assertFalse(self.engine.called)

    def generate_to_fresh_check(self, session=None):
        session = session or self.a
        sid = session["session_id"]
        self.arm_and_baseline(session)
        self.controller.tick()
        raw = snapshot(session, "new-inbound")
        self.transport.respond(sid, raw)
        self.spin(lambda: sid in self.controller._prepared and sid in self.controller._pending)
        self.assertEqual(self.controller._pending[sid]["kind"], "before_send")
        return raw

    def submitted(self):
        raw = self.generate_to_fresh_check()
        sid = self.a["session_id"]
        self.transport.respond(sid, raw)
        self.assertEqual(len(self.transport.sends), 1)
        self.transport.respond(sid, {"status": "SENT_UNVERIFIED", "submitted": True}, "send")
        return raw

    def begin_two_phase(self, **transport_options):
        for name, value in (("send_protocol", "two_phase_react"),
                            ("build_send_prepare_script", "prepare-script"),
                            ("build_send_commit_script", "commit-script"),
                            ("build_send_abort_script", "abort-script")):
            patcher = patch("ui.reception_auto_reply.reception_dom." + name, return_value=value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.script_page = QueuedCommitPage()
        sid = self.a["session_id"]
        self.host.browsers[sid].view.owned_page = self.script_page
        raw = self.generate_to_fresh_check()
        self.owned_transport = RecordingOwnedPageTransport(**transport_options)
        self.controller.transport = self.owned_transport
        self.transport.respond(sid, raw)
        self.assertEqual(self.script_page.calls, ["prepare-script"])
        return raw

    @staticmethod
    def prepared_result():
        return {"status": "PREPARED", "operation_id": "synthetic-operation", "submitted": False,
                "confirmed": False, "diagnostics": []}

    @staticmethod
    def waiting_result():
        return {"status": "WAITING_FOR_REACT", "operation_id": "synthetic-operation", "submitted": False}

    def test_first_pending_controller_frame_waits_then_baselines_completed_history(self):
        sid = self.a["session_id"]
        self.controller.set_enabled(sid, True)
        pending = snapshot(self.a, "old-backed-tail")
        pending.update(render_pending=True, at_latest=False, replyable=False,
                       eligibility_diagnostics=["RENDER_PENDING"])
        self.controller.tick()
        self.transport.respond(sid, pending)
        self.assertTrue(self.core._states[sid].baseline_needed)
        self.assertIsNone(self.core.status_for(self.core._latest[sid]))
        self.assertFalse(self.core._latest[sid].baseline_complete)
        self.assertTrue(self.core._latest[sid].identity_verified)
        self.assertTrue(self.core._latest[sid].observation_complete)
        self.assertIn("完整消息帧", self.statuses[-1][2])
        self.engine.assert_not_called()

        # A new DOM node that gains model backing is still startup history.
        complete = snapshot(self.a, "previously-visible-now-backed-tail")
        self.controller.tick()
        self.transport.respond(sid, complete)
        self.assertFalse(self.core._states[sid].baseline_needed)
        self.assertTrue(self.core._latest[sid].baseline_complete)
        self.assertEqual(self.core.status_for(self.core._latest[sid]), "BASELINE")
        self.controller.tick()
        self.transport.respond(sid, complete)
        self.engine.assert_not_called()
        self.assertFalse(self.transport.sends)

    def test_real_builder_default_douyin_read_only_blocks_before_any_input_mutation(self):
        class ConstantResultPage:
            def __init__(self):
                self.calls = []

            def runJavaScript(self, script, callback):
                self.calls.append(script)
                # Read-only rejection must be a constant result, with no DOM or
                # React code at all. No browser or JavaScript execution occurs.
                callback(json.loads(script[1:-1]))

        raw = snapshot(self.b, "synthetic-new")
        raw.update(account_identity_verified=True,
                   account_state={"login_expired": False, "network_error": False})
        page, results = ConstantResultPage(), []
        OwnedPageTransport().send(page, self.b, None, raw, "candidate", results.append, authorized=lambda: True)
        # 只读 profile 在本地即拒：连"常量结果"脚本都不再提交给页面，渲染器里
        # 因此不存在任何可执行命令（verified_not_sent），收尾不会被记成
        # SENT_UNVERIFIED 保护行。
        self.assertEqual(page.calls, [])
        self.assertEqual(results[0]["status"], "BLOCKED")
        self.assertFalse(results[0]["submitted"])
        self.assertIs(results[0]["verified_not_sent"], True)
        self.assertIs(results[0]["side_effect_started"], False)
        self.assertEqual(results[0]["diagnostics"], ["READ_ONLY_PROFILE_CANNOT_SEND"])

    def test_sdk_transport_requires_current_authorization_and_never_falls_back(self):
        page = QueuedCommitPage()
        results = []
        nonce = "0123456789abcdef0123456789abcdef"
        with patch("ui.reception_auto_reply.reception_dom.send_protocol", return_value="native_sdk_v1"), \
             patch("ui.reception_auto_reply.build_send_script", return_value="native-sdk-script"), \
             patch("ui.reception_auto_reply.reception_dom.build_sdk_send_preflight_script",
                   return_value="native-sdk-preflight"):
            transport = OwnedPageTransport()
            transport.send(page, self.b, {}, {}, "candidate", results.append)
            self.assertEqual(page.calls, [])
            self.assertFalse(results[-1]["submitted"])
            transport.send(page, self.b, {}, {}, "candidate", results.append, authorized=lambda: False)
            self.assertEqual(page.calls, [])
            transport.send(page, self.b, {}, {}, "candidate", results.append,
                           authorized=lambda: True, dispatch_nonce=nonce)
            self.assertEqual(page.calls, ["native-sdk-preflight"])
            page.respond("native-sdk-preflight", {"status": "READY", "submitted": False, "confirmed": False,
                         "diagnostics": ["SDK_SEND_PREFLIGHT_READY"], "dispatch_nonce": nonce})
            self.assertEqual(page.calls, ["native-sdk-preflight", "native-sdk-script"])
            page.respond("native-sdk-script", {"status": "SENT_UNVERIFIED", "submitted": True, "confirmed": False})
            self.assertTrue(results[-1]["submitted"])
            self.assertEqual(page.calls, ["native-sdk-preflight", "native-sdk-script"])

    def test_two_phase_waits_for_next_qt_turn_and_react_before_submission(self):
        raw = self.begin_two_phase()
        page, sid = self.script_page, self.a["session_id"]
        page.respond("prepare-script", self.prepared_result())
        self.assertEqual(page.calls, ["prepare-script"])
        self.spin(lambda: "commit-script" in page.calls)
        page.respond("commit-script", self.waiting_result())
        self.assertEqual(page.calls.count("commit-script"), 1)
        self.spin(lambda: page.calls.count("commit-script") == 2)
        page.respond("commit-script", {"status": "SENT_UNVERIFIED", "submitted": True, "confirmed": False})
        self.assertTrue(self.controller._sends[sid]["submitted"])
        self.assertFalse(any(values[1] == "SENT" for values in self.statuses))
        self.controller.transport = self.transport
        self.controller.tick()
        self.transport.respond(sid, snapshot(self.a, "new-inbound", outgoing="safe candidate"))
        self.assertEqual(self.statuses[-1][1], "SENT")
        self.assertNotIn("abort-script", page.calls)

    def test_pause_after_prepare_prevents_delayed_commit_and_only_aborts_own_draft(self):
        self.begin_two_phase()
        page, sid = self.script_page, self.a["session_id"]
        page.respond("prepare-script", self.prepared_result())
        self.controller.set_enabled(sid, False)
        self.spin(lambda: "abort-script" in page.calls)
        self.assertNotIn("commit-script", page.calls)
        self.assertTrue(self.controller.has_unverified_dispatch(sid))
        self.assertIn("结果待核验", self.statuses[-1][2])

    def test_registry_auto_switch_revocation_blocks_delayed_commit(self):
        self.begin_two_phase()
        page, sid = self.script_page, self.a["session_id"]
        page.respond("prepare-script", self.prepared_result())
        self.registry.set_reply_policy(sid, auto_reply_enabled=False)
        self.spin(lambda: "abort-script" in page.calls)
        self.assertNotIn("commit-script", page.calls)
        self.assertTrue(self.controller.has_unverified_dispatch(sid))

    def test_registry_ai_change_blocks_delayed_commit_even_without_ui_notification(self):
        self.begin_two_phase()
        page, sid = self.script_page, self.a["session_id"]
        page.respond("prepare-script", self.prepared_result())
        self.registry.set_reply_policy(sid, ai_enabled=False)
        self.spin(lambda: "abort-script" in page.calls)
        self.assertNotIn("commit-script", page.calls)

    def test_scope_change_after_preparation_blocks_delayed_commit(self):
        self.begin_two_phase()
        page = self.script_page
        page.respond("prepare-script", self.prepared_result())
        with patch.object(self.controller, "_scope_permits", return_value=False):
            self.spin(lambda: "abort-script" in page.calls)
        self.assertNotIn("commit-script", page.calls)
        self.assertEqual(page.calls.count("prepare-script"), 1)

    def test_old_two_phase_timer_cannot_commit_under_rearmed_successor_token(self):
        self.begin_two_phase()
        page, sid = self.script_page, self.a["session_id"]
        page.respond("prepare-script", self.prepared_result())
        self.spin(lambda: "commit-script" in page.calls)
        page.respond("commit-script", self.waiting_result())
        self.controller.set_enabled(sid, False)
        self.controller.set_enabled(sid, True)
        self.controller.transport = self.transport
        self.controller.tick()
        # The old commit left the dispatch unconfirmed, which keeps the store
        # guarded. Re-arming is therefore refused outright (fail-closed), so no
        # successor token exists for the stale timer to ride on.
        self.assertNotIn(sid, self.controller._armed)
        self.assertIsNone(self.controller._pending.get(sid))
        self.spin(lambda: "abort-script" in page.calls)
        self.assertEqual(page.calls.count("commit-script"), 1)

    def test_page_epoch_change_between_prepare_and_commit_revokes_pipeline(self):
        self.begin_two_phase()
        page = self.script_page
        page.respond("prepare-script", self.prepared_result())
        self.host.browsers[self.a["session_id"]].view.loadStarted.emit()
        self.spin(lambda: "abort-script" in page.calls)
        self.assertNotIn("commit-script", page.calls)

    def test_two_phase_react_timeout_aborts_without_reprepare_or_retry(self):
        self.begin_two_phase(react_timeout=0.2)
        page, sid = self.script_page, self.a["session_id"]
        page.automatic_commit_result = self.waiting_result()
        page.respond("prepare-script", self.prepared_result())
        self.spin(lambda: "abort-script" in page.calls)
        self.assertEqual(page.calls.count("prepare-script"), 1)
        self.assertLessEqual(page.calls.count("commit-script"), 8)
        self.assertEqual(self.statuses[-1][1], "SENT_UNVERIFIED")
        self.assertTrue(self.controller.has_unverified_dispatch(sid))
        self.assertNotIn(sid, self.controller._sends)

    def test_two_phase_timeout_and_late_prepare_only_clean_up_the_owned_draft(self):
        self.begin_two_phase(operation_timeout=0.05)
        page = self.script_page
        self.spin(lambda: self.a["session_id"] not in self.controller._sends)
        page.respond("prepare-script", self.prepared_result())
        self.assertIn("abort-script", page.calls)
        self.assertNotIn("commit-script", page.calls)

    def test_two_phase_missing_commit_callback_still_has_react_wait_deadline(self):
        self.begin_two_phase(react_timeout=0.2)
        page = self.script_page
        page.respond("prepare-script", self.prepared_result())
        self.spin(lambda: bool(self.owned_transport.results), seconds=1)
        self.assertEqual(page.calls.count("commit-script"), 1)
        self.assertNotIn("abort-script", page.calls)
        self.assertTrue(self.owned_transport.results[-1]["submitted"])
        page.respond("commit-script", self.waiting_result())
        self.assertEqual(page.calls.count("commit-script"), 1)
        self.assertEqual(self.statuses[-1][1], "SENT_UNVERIFIED")

    def test_queued_commit_then_pause_preserves_late_submitted_result(self):
        self.begin_two_phase()
        page, sid = self.script_page, self.a["session_id"]
        page.respond("prepare-script", self.prepared_result())
        self.spin(lambda: "commit-script" in page.calls)
        self.controller.set_enabled(sid, False)
        page.respond("commit-script", {"status": "SENT_UNVERIFIED", "submitted": True, "confirmed": False})
        self.assertTrue(self.owned_transport.results[-1]["submitted"])
        self.assertEqual(self.owned_transport.results[-1]["status"], "SENT_UNVERIFIED")
        self.assertNotIn("abort-script", page.calls)
        self.assertTrue(self.controller.has_unverified_dispatch(sid))
        self.assertIn("结果待核验", self.statuses[-1][2])

    def test_queued_commit_then_registry_revocation_preserves_submitted_result(self):
        self.begin_two_phase()
        page, sid = self.script_page, self.a["session_id"]
        page.respond("prepare-script", self.prepared_result())
        self.spin(lambda: "commit-script" in page.calls)
        self.registry.set_reply_policy(sid, auto_reply_enabled=False)
        page.respond("commit-script", {"status": "SENT_UNVERIFIED", "submitted": True, "confirmed": False})
        self.assertTrue(self.owned_transport.results[-1]["submitted"])
        self.assertTrue(self.controller._sends[sid]["submitted"])
        self.assertNotIn("abort-script", page.calls)

    def test_operation_timeout_while_commit_callback_pending_is_unknown(self):
        self.begin_two_phase(operation_timeout=0.5)
        page = self.script_page
        page.respond("prepare-script", self.prepared_result())
        self.spin(lambda: bool(self.owned_transport.results), seconds=1)
        self.assertEqual(page.calls.count("commit-script"), 1)
        self.assertTrue(self.owned_transport.results[-1]["submitted"])
        self.assertEqual(self.owned_transport.results[-1]["status"], "SENT_UNVERIFIED")
        self.assertNotIn("abort-script", page.calls)
        page.respond("commit-script", {"status": "SENT_UNVERIFIED", "submitted": True})
        self.assertEqual(len(self.owned_transport.results), 1)

    def test_two_phase_commit_queue_exception_preserves_unknown_and_never_retries(self):
        self.begin_two_phase()
        page, sid = self.script_page, self.a["session_id"]
        page.raise_after_commit_queue = True
        page.respond("prepare-script", self.prepared_result())
        self.spin(lambda: sid in self.controller._sends and self.controller._sends[sid]["submitted"])
        self.assertEqual(page.calls.count("commit-script"), 1)
        self.assertEqual(self.statuses[-1][1], "SENT_UNVERIFIED")
        self.assertNotIn("abort-script", page.calls)

    def test_persisted_preferences_never_arm_runtime_automatically(self):
        self.controller.tick()
        self.assertFalse(self.controller.is_enabled(self.a["session_id"]))
        self.assertEqual(self.transport.calls, [])
        self.engine.assert_not_called()

    def test_one_pending_js_per_shop_and_baseline_does_not_generate(self):
        sid = self.a["session_id"]
        self.controller.set_enabled(sid, True)
        for _ in range(5):
            self.controller.tick()
        self.assertEqual(len(self.transport.calls), 1)
        self.transport.respond(sid, snapshot(self.a))
        self.assertTrue(any(status[1] == "BASELINE" for status in self.statuses))
        self.engine.assert_not_called()

    def test_unverified_adapter_is_diagnostic_only(self):
        sid = self.a["session_id"]
        self.controller.set_enabled(sid, True)
        self.controller.tick()
        raw = snapshot(self.a)
        raw["adapter_verified"] = False
        self.transport.respond(sid, raw)
        self.assertEqual(self.statuses[-1][1], "DIAGNOSTIC")
        self.engine.assert_not_called()
        self.assertEqual(self.transport.sends, [])

    def test_duplicate_message_reports_platform_check_without_sending(self):
        sid = self.a["session_id"]
        self.arm_and_baseline()
        self.controller.tick()
        with patch.object(self.core._ledger, "claim_owned", return_value=False) as claim:
            self.transport.respond(sid, snapshot(self.a, "duplicate-inbound"))
        claim.assert_called_once()
        self.assertEqual(self.statuses[-1][1], "SKIPPED")
        self.assertIn("本轮未取得此消息的处理权，未发起发送", self.statuses[-1][2])
        self.assertIn("请在平台会话中核对是否已有回复", self.statuses[-1][2])
        self.engine.assert_not_called()
        self.assertEqual(self.drafts, [])
        self.assertEqual(self.transport.sends, [])

    def test_non_text_or_disabled_send_control_never_generates(self):
        sid = self.a["session_id"]
        self.arm_and_baseline()
        for index, mode in enumerate(("nontext", "disabled")):
            self.controller.tick()
            raw = snapshot(self.a, f"unsupported-{index}")
            if mode == "nontext":
                raw["messages"][0]["kind"] = "image"
                raw["latest_inbound"]["kind"] = "image"
                raw["baseline"]["latest_inbound_kind"] = "image"
            else:
                raw["send_enabled"] = False
            self.transport.respond(sid, raw)
        self.engine.assert_not_called()
        self.assertEqual(self.transport.sends, [])

    def test_fake_browser_without_view_is_unavailable_without_crashing(self):
        sid = self.a["session_id"]
        self.host.browsers[sid] = object()
        self.controller.set_enabled(sid, True)
        self.controller.tick()
        self.assertTrue(any(values[1] == "UNAVAILABLE" for values in self.statuses))
        self.engine.assert_not_called()

    def test_unavailable_jev_does_not_block_engine_approved_candidate(self):
        self.engine.return_value = {
            "text": "engine approved candidate",
            "jev_available": False,
            "may_auto_send": True,
            "reason": "ready",
        }
        raw = self.generate_to_fresh_check()
        self.transport.respond(self.a["session_id"], raw)
        self.assertEqual(len(self.transport.sends), 1)
        self.assertEqual(self.drafts[0][2], "engine approved candidate")

    def test_timeout_fallback_draft_discloses_its_source_before_send(self):
        sentence = "演示超时兜底文案"
        self.engine.return_value = {
            "text": sentence, "jev_available": False, "may_auto_send": True,
            "reason": "ready",
        }
        with patch.object(self.core, "_consume_fallback", return_value=sentence):
            self.generate_to_fresh_check()
        self.assertEqual(self.drafts[0][2], sentence)
        self.assertIn("未答超时兜底候选", self.drafts[0][3])
        self.assertNotIn("通用兜底候选", self.drafts[0][3])
        self.assertEqual(self.transport.sends, [])

    def test_configured_fallback_keeps_action_checks_when_reply_engine_cannot_load(self):
        shop = Mock(session_id=self.a["session_id"], platform="pinduoduo", shop_id=self.a["shop_id"])
        valid_text = "请说一下您需要的尺码，我帮您核对。"
        with patch.dict("sys.modules", {"core.reception_reply_engine": None}), \
                patch.object(self.core, "timing_loader", return_value={}):
            for wording in (valid_text, "已经帮您转接人工客服。", "已退款。"):
                with self.subTest(wording=wording), \
                        patch("core.shop_fallback_config.clarification_text", return_value=wording):
                    candidate = self.core._fallback_reply(shop)
                    self.assertTrue(candidate)
                    if wording == valid_text:
                        self.assertEqual(candidate, wording)
                    else:
                        self.assertNotEqual(candidate, wording)

    def test_fallback_draft_discloses_its_source_before_send(self):
        self.engine.return_value = {
            "text": "", "jev_available": False, "may_auto_send": False, "reason": "llm_unavailable",
            "verdict_summary": "模型服务暂不可用",
        }
        self.generate_to_fresh_check()
        self.assertIn("通用兜底候选", self.drafts[0][3])
        self.assertIn("兜底前的评估记录：\n模型服务暂不可用", self.drafts[0][3])
        self.assertEqual(self.transport.sends, [])

    def _assert_empty_candidate_skipped(self, reason, description):
        self.arm_and_baseline()
        sid = self.a["session_id"]
        self.statuses.clear()
        self.engine.return_value = {
            "text": "", "jev_available": False, "may_auto_send": False, "reason": reason,
        }
        self.controller.tick()
        self.transport.respond(sid, snapshot(self.a, "blocked-inbound"))
        self.spin(lambda: not self.host.workers)
        self.assertTrue(any(status == "SKIPPED" and description in text
                            for _, status, text in self.statuses),
                        f"{reason}: statuses={[row[1] for row in self.statuses]}, "
                        f"prepared={getattr(self.controller._prepared.get(sid), 'reason', None)}")
        self.assertEqual(self.drafts, [])
        self.assertEqual(self.controller._prepared, {})
        self.assertEqual(self.transport.sends, [])

    def test_empty_candidate_with_auto_reply_disabled_is_skipped(self):
        self._assert_empty_candidate_skipped("auto_reply_disabled", "本店自动回复已关闭")

    def test_empty_candidate_with_ai_disabled_is_skipped(self):
        self._assert_empty_candidate_skipped("ai_disabled", "AI 生成未开启")

    def test_empty_candidate_with_no_fixed_reply_is_skipped(self):
        self._assert_empty_candidate_skipped("strategy_unavailable", "没有可用的固定回复规则")

    def test_live_disabled_auto_preference_is_explained_without_generating(self):
        self.arm_and_baseline()
        sid = self.a["session_id"]
        self.registry.set_reply_policy(sid, auto_reply_enabled=False)
        self.controller.tick()
        self.transport.respond(sid, snapshot(self.a, "after-auto-disabled"))
        self.assertEqual(self.statuses[-1][1], "SKIPPED")
        self.assertIn("本店自动回复已关闭", self.statuses[-1][2])
        self.engine.assert_not_called()
        self.assertEqual(self.drafts, [])

    def test_engine_receives_only_last_twelve_same_conversation_text_messages_without_current_source(self):
        for session in (self.a, self.b):
            with self.subTest(platform=session["platform"]):
                self.engine.reset_mock()
                self.arm_and_baseline(session)
                sid = session["session_id"]
                raw = snapshot(session, "current-new-inbound", "current source included only once")
                conversation = raw["identity"]["conversation_id"]
                text_history = [{"message_id": f"history-{index}", "id_kind": "platform",
                                 "conversation_id": conversation, "direction": "inbound" if index % 2 == 0 else "outbound",
                                 "kind": "text", "text": f"history text {index}"} for index in range(16)]
                excluded = [dict(text_history[0], message_id="system", direction="system", text="system instruction"),
                            dict(text_history[0], message_id="card", direction="outbound", kind="card", text="product card")]
                # Only Douyin currently has an attested image reference contract.
                # An invalid PDD image must fail closed, tested separately below.
                if session["platform"] == "douyin":
                    excluded.append(dict(text_history[0], message_id="image", kind="image", text="[图片]",
                        image_url="https://p3-pigeon-sign.ecombdimg.com/synthetic.png"))
                raw = with_messages(raw, text_history[:8] + excluded + text_history[8:] + raw["messages"])
                self.controller.tick()
                self.transport.respond(sid, raw)
                self.spin(lambda: self.engine.await_args is not None)
                job = self.engine.await_args.args[0]
                expected = tuple({"role": "user" if index % 2 == 0 else "assistant", "content": f"history text {index}"}
                                 for index in range(4, 16))
                self.assertEqual(job.snapshot.history, expected)
                self.assertEqual(job.snapshot.source_text, "current source included only once")
                self.assertNotIn(job.snapshot.source_text, [item["content"] for item in job.snapshot.history])
                self.controller.set_enabled(sid, False)
                self.spin(lambda: not self.host.workers)

    def test_unverified_pdd_image_in_history_is_not_silently_accepted(self):
        self.arm_and_baseline()
        sid = self.a["session_id"]
        raw = snapshot(self.a, "current-new-inbound")
        image = dict(raw["latest_inbound"], message_id="older-image", kind="image", text="image caption")
        raw = with_messages(raw, [image, *raw["messages"]])
        self.controller.tick()
        self.transport.respond(sid, raw)
        data, _ = self.controller._snapshot(sid, raw)
        self.assertIn("MESSAGE_IMAGE_REFERENCE_UNVERIFIED", data["diagnostics"])
        self.engine.assert_not_called()
        self.assertEqual(self.transport.sends, [])

    def test_unverified_identity_or_cross_conversation_messages_never_supply_history(self):
        sid = self.a["session_id"]
        raw = snapshot(self.a, "latest")
        old = dict(raw["messages"][0], message_id="earlier", direction="outbound", text="earlier answer")
        base = with_messages(raw, [old, *raw["messages"]])
        for mode in ("adapter", "identity", "cross-conversation"):
            data = copy.deepcopy(base)
            if mode == "adapter":
                data["adapter_verified"] = False
            elif mode == "identity":
                data["identity_sources"].pop("operator_id")
            else:
                data["messages"][0]["conversation_id"] = "another-conversation"
            with self.subTest(mode=mode):
                _, observed = self.controller._snapshot(sid, data)
                self.assertFalse(observed.identity_verified)
                self.assertEqual(observed.history, ())
        self.engine.assert_not_called()

    def test_dedicated_history_passes_only_same_conversation_unambiguous_turns_to_engine(self):
        self.arm_and_baseline()
        sid = self.a["session_id"]
        raw = snapshot(self.a, "latest-inbound", "这个有大一号吗？")
        inbound = raw["latest_inbound"]
        earlier = dict(inbound, message_id="earlier", text="这件有蓝色吗？")
        raw["history"] = [
            dict(earlier, message_id="wrong-conversation", conversation_id="another-conversation"),
            {key: value for key, value in earlier.items() if key != "id_kind"},
            dict(earlier, message_id="ambiguous", text="one weak entry"),
            dict(earlier, message_id="ambiguous", text="another weak entry"),
            dict(earlier, message_id="not-platform", id_kind="local"),
            dict(earlier, message_id="seller", direction="outbound", text="蓝色有货。"),
            inbound,
        ]
        self.controller.tick()
        self.transport.respond(sid, raw)
        self.spin(lambda: self.engine.await_args is not None)
        request = self.engine.await_args.args[0].snapshot
        self.assertEqual(request.source_text, "这个有大一号吗？")
        self.assertEqual(request.history, ({"role": "user", "content": "这件有蓝色吗？"},
                                           {"role": "assistant", "content": "蓝色有货。"}))
        self.assertEqual(self.transport.sends, [])

    def test_changed_source_before_send_prevents_adapter_dispatch(self):
        self.generate_to_fresh_check()
        sid = self.a["session_id"]
        self.transport.respond(sid, snapshot(self.a, "newer-inbound", "changed customer message"))
        self.assertEqual(self.transport.sends, [])
        self.assertEqual(self.statuses[-1][1], "CANCELLED")

    def test_pause_invalidates_inflight_read_and_late_callback_cannot_send(self):
        raw = self.generate_to_fresh_check()
        sid = self.a["session_id"]
        self.controller.set_enabled(sid, False)
        self.transport.respond(sid, raw)
        self.assertFalse(self.controller.is_enabled(sid))
        self.assertEqual(self.transport.sends, [])
        self.assertFalse(self.controller.has_unverified_dispatch(sid))

    def test_pause_after_transport_queue_retains_unverified_result_and_honest_warning(self):
        queued = QueuedTransport()
        self.controller.transport = self.transport = queued
        raw = self.generate_to_fresh_check()
        sid = self.a["session_id"]
        self.transport.respond(sid, raw)
        self.assertTrue(self.controller._sends[sid]["committed"])
        self.controller.set_enabled(sid, False)
        self.assertTrue(self.controller.has_unverified_dispatch(sid))
        self.assertIn("先前已提交的操作仍可能完成", self.statuses[-1][2])
        self.assertNotIn("已撤销", self.statuses[-1][2])
        queued.execute_queued(sid)
        self.assertEqual(queued.completed_side_effects, 1)
        job = self.engine.await_args.args[0]
        self.assertEqual(self.core.status_for(job.snapshot), "SENT_UNVERIFIED")
        self.controller.manual_intervention(sid)
        self.assertIn("结果待核验", self.statuses[-1][2])
        self.assertIn("核对平台，避免重复发送", self.statuses[-1][2])

    def test_transport_exception_after_possible_queue_stays_unverified(self):
        queued = QueuedTransport(raise_after_queue=True)
        self.controller.transport = self.transport = queued
        raw = self.generate_to_fresh_check()
        sid = self.a["session_id"]
        self.transport.respond(sid, raw)
        job = self.engine.await_args.args[0]
        self.assertEqual(self.core.status_for(job.snapshot), "SENT_UNVERIFIED")
        self.assertTrue(self.controller.has_unverified_dispatch(sid))
        self.assertEqual(self.statuses[-1][1], "SENT_UNVERIFIED")
        self.assertIn("结果待核验", self.statuses[-1][2])
        self.assertIn("核对平台，避免重复发送", self.statuses[-1][2])
        self.assertEqual(len(queued.sends), 1)

    def test_verified_owned_renderer_preclick_rejection_is_not_unknown_delivery(self):
        raw=self.generate_to_fresh_check()
        sid=self.a["session_id"]
        self.transport.respond(sid,raw)
        job=self.engine.await_args.args[0]
        # The owned transport separately verifies the nonce/pre-click receipt.
        self.controller.transport=OwnedPageTransport()
        self.transport.respond(sid,{"status":"BLOCKED","submitted":False,"verified_not_sent":True,
                                    "diagnostics":["SDK_INITIALIZATION_PENDING"]},"send")
        self.assertEqual(self.core.status_for(job.snapshot),"CANCELLED")
        self.assertIn("仍在初始化，本轮未发送", self.statuses[-1][2])
        self.assertFalse(self.controller.has_unverified_dispatch(sid))
        self.assertNotIn(sid,self.controller._sends)

    def test_verified_presend_context_change_describes_why_reply_was_not_sent(self):
        raw = self.generate_to_fresh_check()
        sid = self.a["session_id"]
        self.transport.respond(sid, raw)
        job = self.engine.await_args.args[0]
        self.controller.transport = OwnedPageTransport()
        self.transport.respond(sid, {"status": "BLOCKED", "submitted": False, "verified_not_sent": True,
                                     "diagnostics": ["SDK_SEND_CONTEXT_CHANGED"]}, "send")
        self.assertEqual(self.core.status_for(job.snapshot), "CANCELLED")
        self.assertIn("发送前会话状态已变化，本轮未发送", self.statuses[-1][2])
        self.assertFalse(self.controller.has_unverified_dispatch(sid))

    def test_page_reload_invalidates_candidate_and_late_callback(self):
        raw = self.generate_to_fresh_check()
        sid = self.a["session_id"]
        self.host.browsers[sid].view.loadStarted.emit()
        self.transport.respond(sid, raw)
        self.assertEqual(self.transport.sends, [])

    def test_fresh_ai_preference_is_reread_before_send(self):
        raw = self.generate_to_fresh_check()
        sid = self.a["session_id"]
        self.registry.set_reply_policy(sid, ai_enabled=False)
        self.transport.respond(sid, raw)
        self.assertEqual(self.transport.sends, [])
        self.assertEqual(self.statuses[-1][1], "CANCELLED")

    def test_submitted_is_unverified_until_new_platform_outgoing_id_matches(self):
        self.submitted()
        sid = self.a["session_id"]
        self.assertEqual(self.statuses[-1][1], "SENT_UNVERIFIED")
        self.assertIn("等待新增平台消息 ID 核验", self.statuses[-1][2])
        self.assertIn("核对平台，避免重复发送", self.statuses[-1][2])
        self.assertNotIn("不会重发", self.statuses[-1][2])
        self.controller.tick()
        self.transport.respond(sid, snapshot(self.a, "new-inbound", outgoing="safe candidate"))
        self.assertEqual(self.statuses[-1][1], "SENT")
        self.assertEqual(len(self.transport.sends), 1)

    def test_changed_page_after_send_submission_cannot_be_reported_as_not_sent(self):
        raw = self.generate_to_fresh_check()
        sid = self.a["session_id"]
        self.transport.respond(sid, raw)
        self.host.browsers[sid].view.owned_page = object()
        self.transport.respond(sid, {"status": "SENT_UNVERIFIED", "submitted": True}, "send")
        self.assertEqual(self.statuses[-1][1], "SENT_UNVERIFIED")
        self.assertEqual(len(self.transport.sends), 1)

    def test_snapshot_timeout_reports_reception_state_without_claiming_a_send(self):
        self.arm_and_baseline()
        self.controller.tick()
        self.now += self.controller.js_timeout
        self.controller.tick()
        timeout = [entry for entry in self.statuses if entry[1] == "ERROR" and "页面响应超时" in entry[2]][-1]
        self.assertIn("接待状态待核验", timeout[2])
        self.assertNotIn("发送结果待核验", timeout[2])
        self.assertEqual(len(self.transport.sends), 0)

    def test_send_callback_timeout_advises_checking_platform_without_retry_promise(self):
        raw = self.generate_to_fresh_check()
        sid = self.a["session_id"]
        self.transport.respond(sid, raw)
        self.assertEqual(len(self.transport.sends), 1)
        self.now += self.controller.js_timeout
        self.controller.tick()
        timeout = [entry for entry in self.statuses if entry[1] == "ERROR" and "页面响应超时" in entry[2]][-1]
        self.assertIn("如发送结果尚未确认", timeout[2])
        self.assertIn("核对平台，避免重复发送", timeout[2])
        self.assertNotIn("不重发", timeout[2])
        unverified = [entry for entry in self.statuses if entry[1] == "SENT_UNVERIFIED"][-1]
        self.assertIn("发送状态未核验，请核对平台", unverified[2])
        self.assertNotIn("不自动重试", unverified[2])
        self.assertEqual(len(self.transport.sends), 1)

    def test_confirmation_timeout_is_terminal_unverified_without_retry(self):
        raw = self.submitted()
        sid = self.a["session_id"]
        self.now += 6
        self.controller.tick()
        self.assertTrue(any(values[1] == "SENT_UNVERIFIED" for values in self.statuses))
        self.transport.respond(sid, raw)
        self.controller.tick()
        self.transport.respond(sid, raw)
        self.assertEqual(len(self.transport.sends), 1)

    def test_pdd_late_receipt_after_old_window_confirms_without_second_send(self):
        self.controller.pdd_confirmation_timeout = 20.0
        self.submitted()
        sid = self.a["session_id"]
        self.now += 9
        self.controller.tick()
        self.assertIn(sid, self.controller._sends)
        self.transport.respond(sid, snapshot(self.a, "new-inbound", outgoing="safe candidate"))
        self.assertEqual(self.statuses[-1][1], "SENT")
        self.assertEqual(len(self.transport.sends), 1)

    def test_pdd_extended_confirmation_still_expires_without_retry(self):
        self.controller.pdd_confirmation_timeout = 20.0
        raw = self.submitted()
        sid = self.a["session_id"]
        self.now += 21
        self.controller.tick()
        self.assertNotIn(sid, self.controller._sends)
        self.transport.respond(sid, raw)
        self.controller.tick()
        self.transport.respond(sid, raw)
        self.assertEqual(len(self.transport.sends), 1)

    def test_pdd_dispatch_pending_uses_twenty_second_limit_with_and_without_pending_read(self):
        self.controller.pdd_confirmation_timeout = 20.0
        raw = self.submitted()
        sid = self.a["session_id"]
        # Finish the original read before starting another late read. An
        # expired individual JS callback is still not a live dispatch.
        self.controller.tick()
        self.transport.respond(sid, raw)
        self.now += 13
        self.assertTrue(self.controller.dispatch_pending(sid))
        self.controller.tick()
        self.assertEqual(self.controller._pending[sid]["kind"], "confirm")
        self.assertTrue(self.controller.dispatch_pending(sid))
        self.now += 7
        self.assertFalse(self.controller.dispatch_pending(sid))
        self.assertEqual(len(self.transport.sends), 1)

    def test_pdd_receipt_context_failure_prevents_transport_submission(self):
        raw = self.generate_to_fresh_check()
        sid = self.a["session_id"]
        snapshot_before_send = self.controller._prepared[sid].job.snapshot
        recovery = Mock()
        recovery.capture_before_send.side_effect = ValueError("synthetic durable-store failure")
        self.controller._receipt_recovery = recovery
        self.controller._receipt_recovery_required = True
        self.transport.respond(sid, raw)
        recovery.capture_before_send.assert_called_once()
        self.assertEqual(self.transport.sends, [])
        self.assertEqual(self.core.status_for(snapshot_before_send), "CANCELLED")
        self.assertFalse(self.controller.has_unverified_dispatch(sid))

    def test_pdd_receipt_context_precedes_effect_and_submission_and_terminal_are_recorded(self):
        recovery = Mock()
        states = []
        def before_send(sid, state):
            self.assertFalse(state.get("committed"))
            self.assertEqual(self.transport.sends, [])
            state["receipt_id"] = "synthetic-receipt"
            states.append(state)
        recovery.capture_before_send.side_effect = before_send
        self.controller._receipt_recovery = recovery
        self.controller._receipt_recovery_required = True
        self.submitted()
        recovery.mark_submitted.assert_called_once_with(states[0])
        self.controller.tick()
        self.transport.respond(self.a["session_id"], snapshot(self.a, "new-inbound", outgoing="safe candidate"))
        recovery.finish_attempt.assert_called_once_with(states[0])
        self.assertEqual(self.core.status_for(states[0]["reservation"].job.snapshot), "SENT")
        self.assertEqual(len(self.transport.sends), 1)

    def test_two_explicitly_armed_pages_keep_polling_after_ui_shop_switch(self):
        a, b = self.a["session_id"], self.b["session_id"]
        self.controller.set_enabled(a, True)
        self.controller.set_enabled(b, True)
        self.controller.tick()
        self.controller.tick()
        self.assertEqual({call[1] for call in self.transport.calls}, {a, b})
        self.transport.respond(a, snapshot(self.a))
        self.transport.respond(b, snapshot(self.b))
        self.host.current_session_id = b
        self.controller.tick()
        self.controller.tick()
        self.transport.respond(a, snapshot(self.a, "a-new-while-hidden", "A private question"))
        self.transport.respond(b, snapshot(self.b))
        self.spin(lambda: bool(self.drafts))
        self.assertEqual(self.drafts[0][0], a)
        self.assertEqual(self.host.current_session_id, b)
        self.assertEqual(self.drafts[0][1], "A private question")
        self.assertTrue(self.controller.is_enabled(a))
        self.controller.manual_intervention(a)
        self.assertFalse(self.controller.is_enabled(a))
        self.assertTrue(self.controller.is_enabled(b))

    def test_worker_is_registered_with_host_and_only_transport_uses_ui_thread(self):
        raw = self.generate_to_fresh_check()
        self.assertTrue(self.drafts)
        self.assertTrue(all(call[2] is self.host.browsers[call[1]].view.page() for call in self.transport.calls))
        self.transport.respond(self.a["session_id"], raw)
        self.assertEqual(len(self.transport.sends), 1)

    def test_worker_stopped_before_loop_start_never_prepares_or_emits_ready(self):
        with patch.object(self.core, "prepare", new_callable=AsyncMock) as prepare:
            worker = _PrepareWorker(self.core, object(), self.controller)
            results = []
            worker.ready.connect(results.append)
            worker.request_stop()
            worker.start()
            self.assertTrue(worker.wait(1000))
            self.app.processEvents()
            prepare.assert_not_awaited()
            self.assertEqual(results, [])
            worker.deleteLater()

    def test_dispose_cancels_async_worker_and_waits_for_async_cleanup_without_emitting(self):
        entered, cleaned = threading.Event(), threading.Event()

        async def blocked(job):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                await asyncio.sleep(0.02)
                cleaned.set()

        self.core.reply_engine = blocked
        self.arm_and_baseline()
        self.controller.tick()
        self.transport.respond(self.a["session_id"], snapshot(self.a, "cancel-at-shutdown"))
        self.spin(entered.is_set)
        workers = tuple(self.host.workers)
        self.controller.dispose()
        # NativeUI may issue the same stop request; cleanup must not be cancelled
        # a second time while the model SDK is closing in its finally block.
        for worker in workers:
            worker.request_stop()
        self.assertTrue(self.controller.wait_for_workers(1000))
        self.assertTrue(cleaned.is_set())
        self.assertTrue(all(not worker.isRunning() for worker in workers))
        self.app.processEvents()
        self.assertEqual(self.transport.sends, [])
        self.assertEqual(self.drafts, [])

    def test_worker_shutdown_wait_is_bounded_for_noncooperative_dependency(self):
        entered, finish = threading.Event(), threading.Event()

        async def blocked(job):
            entered.set()
            finish.wait(2)
            return {"text": "late", "jev_available": True, "may_auto_send": True, "reason": "ready"}

        self.core.reply_engine = blocked
        self.arm_and_baseline()
        self.controller.tick()
        self.transport.respond(self.a["session_id"], snapshot(self.a, "sync-shutdown-blocker"))
        self.spin(entered.is_set)
        self.controller.dispose()
        try:
            started = time.monotonic()
            self.assertFalse(self.controller.wait_for_workers(20))
            self.assertLess(time.monotonic() - started, 0.3)
            self.assertTrue(any(worker.isRunning() for worker in self.host.workers))
        finally:
            finish.set()
            self.assertTrue(self.controller.wait_for_workers(1000))
        self.app.processEvents()
        self.assertEqual(self.transport.sends, [])
        self.assertEqual(self.drafts, [])

    def test_late_worker_finished_signal_does_not_lose_a_new_incoming_job(self):
        sid = self.a["session_id"]
        self.arm_and_baseline()
        # The previous core task has ended, but Qt has not delivered finished.
        self.controller._workers[sid] = object()
        self.controller.tick()
        raw = snapshot(self.a, "arrived-before-finished-signal")
        self.transport.respond(sid, raw)
        self.engine.assert_not_called()
        self.controller._workers.pop(sid)
        self.controller.tick()
        self.transport.respond(sid, raw)
        self.spin(lambda: bool(self.drafts))
        self.assertEqual(self.drafts[0][0], sid)
        self.controller.set_enabled(sid, False)

    def test_transport_callback_from_worker_is_marshaled_to_ui(self):
        sid = self.a["session_id"]
        self.controller.set_enabled(sid, True)
        self.controller.tick()
        thread = threading.Thread(target=lambda: self.transport.respond(sid, snapshot(self.a)))
        thread.start()
        thread.join()
        self.spin(lambda: any(values[1] == "BASELINE" for values in self.statuses))
        self.engine.assert_not_called()


class IntegrationBrowser(QWidget):
    page_state = pyqtSignal(str, str)
    page_title = pyqtSignal(str)
    # The host connects this when it registers an owned page; without it the
    # browser binding raises and the shop never becomes the current session.
    avatar_ready = pyqtSignal(str, str)

    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session, self.view = session, FakeView()
        self.disposed = False

    def open(self):
        self.page_state.emit("ready", "synthetic ready")

    def reload(self):
        self.view.loadStarted.emit()

    def selected_text(self):
        return "synthetic selected message"

    def dispose(self):
        self.disposed = True


class NativeAutoReplyIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["native-auto-integration-tests"])

    def setUp(self):
        from ui.native_reception import NativeReceptionUI
        configure_immediate_replies(self)
        # 同上：额度守卫 fail-closed 会让集成用例在生成前被取消。
        _quota_patcher = patch.object(ReceptionAutoReply, "_quota_block_reason",
                                      staticmethod(lambda: None))
        _quota_patcher.start()
        self.addCleanup(_quota_patcher.stop)
        self.temporary = tempfile.TemporaryDirectory()
        self.path = Path(self.temporary.name)
        self.now = 1000.0
        self.registry = EmbeddedSessionRegistry(self.path / "sessions.json")
        self.a, self.b = self.registry.create("pinduoduo"), self.registry.create("douyin")
        # Same requirement as the unit fixture: arming needs a verified store.
        for session in (self.a, self.b):
            self.registry.bind_verified_identity(session["session_id"], {
                "success": True, "platform": session["platform"],
                "shop_id": "official-" + session["session_id"], "user_id": "official-operator"})
        self.a = self.registry.get(self.a["session_id"])
        self.b = self.registry.get(self.b["session_id"])
        self.transport = FakeTransport()
        self.engine = AsyncMock(return_value={"text": "safe candidate", "jev_available": True,
                                              "may_auto_send": True, "reason": "ready"})
        self.core = ReceptionAutoReply(ledger_path=self.path / "dedupe.db", reply_engine=self.engine, clock=lambda: self.now)
        self.release_events = []

        def factory(host):
            from tests.test_reception_dom import PROFILE
            return NativeAutoReplyController(host, core=self.core, transport=self.transport,
                profiles={"pinduoduo": copy.deepcopy(PROFILE), "douyin": copy.deepcopy(PROFILE)},
                clock=lambda: self.now, autostart=False)

        self.factory = factory
        self.ui = NativeReceptionUI(registry=self.registry, browser_factory=IntegrationBrowser,
            import_legacy=False, auto_controller_factory=factory)
        self.ui._restored = True
        self.ui.open_session(self.a["session_id"])

    def tearDown(self):
        for event in self.release_events:
            event.set()
        self.ui.pause_native_auto()
        self.spin(lambda: not self.ui.workers)
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    def spin(self, predicate, seconds=3):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.005)
        self.fail("Integration did not reach expected Qt state")

    def test_independent_current_shop_switches_persist_without_startup_rearming(self):
        a, b = self.a["session_id"], self.b["session_id"]
        self.ui.ai_generation_button.setChecked(True)
        # AI 开关不得联动自动回复：偏好保持 create() 的默认在线值，且运行时
        # 未因此被武装。
        self.assertTrue(self.registry.get(a)["auto_reply_enabled"])
        self.assertFalse(self.ui.auto_controller.is_enabled(a))
        self.ui.auto_reply_button.setChecked(True)
        self.assertTrue(self.ui.auto_controller.is_enabled(a))
        # 新会话默认在线（2026-11-10 起），这里显式给 b 存一个相反的 AI 偏好，
        # 让"每店开关互相独立"仍可区分。
        self.registry.set_reply_policy(b, ai_enabled=False)
        self.ui.open_session(b)
        self.assertFalse(self.ui.auto_reply_button.isChecked())
        self.assertFalse(self.ui.ai_generation_button.isChecked())
        self.ui.auto_reply_button.setChecked(True)
        self.assertTrue(self.registry.get(b)["auto_reply_enabled"])
        self.assertFalse(self.registry.get(b)["ai_enabled"])
        self.assertTrue(self.registry.get(a)["ai_enabled"])
        self.ui.open_session(a)
        self.assertTrue(self.ui.auto_reply_button.isChecked())
        self.assertTrue(self.ui.ai_generation_button.isChecked())
        self.ui.close()
        from ui.native_reception import NativeReceptionUI
        fresh = NativeReceptionUI(registry=self.registry, browser_factory=IntegrationBrowser,
            import_legacy=False, auto_controller_factory=self.factory)
        try:
            fresh.open_session(a)
            self.assertFalse(fresh.auto_reply_button.isChecked())
            self.assertFalse(fresh.auto_controller.is_enabled(a))
            self.assertTrue(fresh.ai_generation_button.isChecked())
            self.assertTrue(self.registry.get(a)["auto_reply_enabled"])
        finally:
            fresh.close()
            fresh.deleteLater()

    def test_background_status_and_candidates_stay_with_their_shop_and_separate_from_jve(self):
        a, b = self.a["session_id"], self.b["session_id"]
        self.ui.open_session(b)
        self.ui.source_text.setPlainText("B JVE source")
        self.ui.draft_text.setPlainText("B manual JVE draft")
        self.ui.auto_controller.status_changed.emit(b, "ARMED", "B runtime status")
        self.ui.auto_controller.status_changed.emit(a, "DRAFT_REVIEW", "A runtime status")
        self.ui.auto_controller.draft_ready.emit(a, "A question", "A candidate", "A gate")
        self.assertEqual(self.ui.auto_status_label.text(), "B runtime status")
        self.assertFalse(self.ui.auto_review_button.isEnabled())
        self.assertEqual(self.ui.source_text.toPlainText(), "B JVE source")
        self.assertEqual(self.ui.draft_text.toPlainText(), "B manual JVE draft")
        self.assertEqual(self.ui.auto_candidates[a], ("A question", "A candidate", "A gate"))
        self.ui.open_session(a)
        self.assertEqual(self.ui.auto_status_label.text(), "A runtime status")
        self.assertTrue(self.ui.auto_review_button.isEnabled())
        with patch("ui.native_reception.QDialog.exec", return_value=0):
            self.ui._show_auto_candidate()
        dialog = self.ui.findChildren(QDialog)[-1]
        editors = dialog.findChildren(QPlainTextEdit)
        self.assertEqual({editor.objectName(): editor.toPlainText() for editor in editors}, {
            "autoCandidateSource": "A question", "autoCandidateReply": "A candidate", "autoCandidateSummary": "A gate"})
        self.assertTrue(all(editor.isReadOnly() for editor in editors))

    def test_manual_jve_edit_pauses_and_persists_only_current_shop_auto_switch(self):
        a, b = self.a["session_id"], self.b["session_id"]
        self.ui.auto_reply_button.setChecked(True)
        self.ui.open_session(b)
        self.ui.auto_reply_button.setChecked(True)
        self.ui.ai_generation_button.setChecked(True)
        self.ui.source_text.setPlainText("B manual question edit")
        self.assertFalse(self.ui.auto_reply_button.isChecked())
        self.assertFalse(self.ui.auto_controller.is_enabled(b))
        self.assertFalse(self.registry.get(b)["auto_reply_enabled"])
        self.assertTrue(self.registry.get(b)["ai_enabled"])
        self.assertTrue(self.ui.auto_controller.is_enabled(a))
        self.assertTrue(self.registry.get(a)["auto_reply_enabled"])

    def start_blocked_worker(self):
        entered, finish = threading.Event(), threading.Event()
        self.release_events.append(finish)

        async def blocked_engine(job):
            entered.set()
            finish.wait(3)
            return {"text": "late candidate", "jev_available": True, "may_auto_send": True, "reason": "ready"}

        self.core.reply_engine = blocked_engine
        self.ui.ai_generation_button.setChecked(True)
        self.ui.auto_reply_button.setChecked(True)
        sid = self.a["session_id"]
        self.ui.auto_controller.tick()
        self.transport.respond(sid, snapshot(self.a))
        self.ui.auto_controller.tick()
        self.transport.respond(sid, snapshot(self.a, "new-message"))
        self.spin(entered.is_set)
        self.assertTrue(any(worker.isRunning() for worker in self.ui.workers))
        return finish

    def test_close_attempt_pauses_before_worker_guard_and_late_result_cannot_send(self):
        finish = self.start_blocked_worker()
        self.ui.show()
        self.app.processEvents()
        self.ui.close()
        self.assertFalse(self.ui.auto_controller.is_enabled(self.a["session_id"]))
        self.assertFalse(self.ui._disposed)  # Running worker guarded the close.
        finish.set()
        self.spin(lambda: not self.ui.workers)
        self.assertEqual(self.transport.sends, [])
        self.assertEqual(self.ui.auto_candidates, {})
        self.ui.close()
        self.assertTrue(self.ui._disposed)

    def test_reloaded_page_makes_late_worker_unsendable(self):
        finish = self.start_blocked_worker()
        self.ui.browsers[self.a["session_id"]].view.loadStarted.emit()
        finish.set()
        self.spin(lambda: not self.ui.workers)
        self.assertEqual(self.transport.sends, [])
        self.assertEqual(self.ui.auto_candidates, {})


if __name__ == "__main__":
    unittest.main()
