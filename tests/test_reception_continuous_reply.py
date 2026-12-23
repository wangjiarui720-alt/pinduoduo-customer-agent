"""Continuous production path using only synthetic providers and owned-page I/O.

No QA main/permit, WebEngine profile, production knowledge DB or real API is
loaded. The real engine, JEV gate, coordinator, production arm guards, worker,
normalizer and official-ID confirmation path run over temporary local stores.
"""
import copy
import os
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QWidget
from Agent.CustomerAgent.custom.jev_gate import JevGate
from core.embedded_sessions import EmbeddedSessionRegistry
from core.reception_auto_reply import ReceptionAutoReply
from core.reception_reply_engine import ReceptionReplyEngine
from ui.reception_auto_reply import OwnedPageTransport
from ui.reception_production import ProductionNativeAutoReplyController
from tests.test_native_auto_reply import FakeBrowser, FakeTransport, configure_immediate_replies, snapshot, with_messages


QUESTIONS = ("这款是长袖还是短袖？", "这款的材质是什么？", "这一款还有其他颜色吗？")
CANDIDATES = ("这款是短袖。", "这款的材质是棉。", "颜色请以商品详情页展示为准。")
KNOWLEDGE = "本店已核实的商品事实：这款为短袖，材质为棉。"


class FakeDeepSeekClient:
    def __init__(self, config, stages, requests, closed):
        self.config, self.stages, self.requests = config, stages, requests
        self._client = SimpleNamespace(close=self.close)
        self._fallback_client = None
        self.closed = closed

    async def initialize(self):
        if self.config.model_name != "deepseek-chat":
            raise AssertionError("Expected synthetic DeepSeek configuration")

    async def chat(self, messages, *, tool_choice, tools):
        if tool_choice != "none" or tools != []:
            raise AssertionError("Platform/action tools must remain disabled")
        question = messages[-1]["content"]
        self.stages.append(("deepseek_request", question))
        self.requests.append(copy.deepcopy(messages))
        candidate = CANDIDATES[QUESTIONS.index(question)]
        self.stages.append(("deepseek_final", candidate))
        return SimpleNamespace(content=candidate, reasoning_content="synthetic_private_reasoning_not_for_gate")

    async def close(self):
        self.closed.append(True)


class FakeJevDecisionClient:
    enabled = True
    api_key = "synthetic-local-only-no-network"

    def __init__(self, stages, requests):
        self.stages, self.requests = stages, requests

    async def decide(self, *, state, questions):
        if not isinstance(state, str):
            raise AssertionError("Expected the TypeSafe text state")
        lines = state.split("\n", 2)
        if len(lines) < 2 or not lines[0].startswith("客户消息：") or not lines[1].startswith("候选回复："):
            raise AssertionError("Expected a customer question and candidate reply in the text state")
        if set(questions) != {"intent", "can_auto_reply", "anger", "refund_risk"}:
            raise AssertionError("Expected the real structured JEV question set")
        message = lines[0].removeprefix("客户消息：")
        candidate = lines[1].removeprefix("候选回复：")
        self.stages.append(("jev", message, candidate))
        self.requests.append(state)
        auto = .30 if message == QUESTIONS[2] else .95
        return {"intent": SimpleNamespace(choice="inventory", confidence=.95),
                "can_auto_reply": SimpleNamespace(noul=auto),
                "anger": SimpleNamespace(score=0.), "refund_risk": SimpleNamespace(noul=0.)}


class ContinuousOwnedTransport(OwnedPageTransport):
    """Fake I/O retaining the real production last-authorization callback."""
    def __init__(self, stages):
        super().__init__()
        self.fake, self.stages = FakeTransport(), stages
        self.profiles, self.expected, self.candidates = [], [], []
        self.owner = threading.get_ident()

    def snapshot(self, page, session, profile, callback):
        self.profiles.append(copy.deepcopy(profile))
        return self.fake.snapshot(page, session, profile, callback)

    def send(self, page, session, profile, expected, text, callback, *, authorized=None, dispatch_nonce=None):
        if threading.get_ident() != self.owner or authorized is None or authorized() is not True:
            raise AssertionError("Production last-boundary authorization required")
        if not (profile.get("read_only") is False and profile.get("allow_send") is True
                and profile.get("send_protocol") == "native_sdk_v1"):
            raise AssertionError("Expected explicitly armed native SDK profile")
        self.expected.append(copy.deepcopy(expected))
        self.candidates.append(text)
        self.stages.append(("sdk_dispatch", expected["latest_inbound"]["message_id"], text))
        return self.fake.send(page, session, profile, expected, text, callback)

    def respond(self, sid, raw, kind="snapshot"):
        return self.fake.respond(sid, raw, kind)

    @property
    def calls(self):
        return self.fake.calls

    @property
    def sends(self):
        return self.fake.sends


class ReceptionContinuousReplyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["continuous-native-reply-offline-tests"])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.folder = Path(self.temporary.name)
        self.now, self.stages, self.model_requests, self.gate_requests, self.closed = 1000., [], [], [], []
        self.registry = EmbeddedSessionRegistry(self.folder / "sessions.json")
        self.session = self.registry.create("douyin", "Synthetic continuous shop")
        self.sid = self.session["session_id"]
        self.registry.bind_verified_identity(self.sid, {"success": True, "platform": "douyin",
            "shop_id": "official-" + self.sid, "user_id": "official-operator"})
        self.registry.set_reply_policy(self.sid, auto_reply_enabled=True, ai_enabled=True)
        self.session = self.registry.get(self.sid)
        self.host = QWidget()
        self.host.registry, self.host.workers = self.registry, []
        self.host.current_session_id = self.sid
        self.host.browsers = {self.sid: FakeBrowser(self.session)}
        self.host.page_states = {self.sid: ("ready", "")}
        self.config = SimpleNamespace(model_name="deepseek-chat", validate=Mock(return_value=True))
        self.client_factory = Mock(side_effect=lambda config: FakeDeepSeekClient(
            config, self.stages, self.model_requests, self.closed))
        self.knowledge = Mock(return_value=KNOWLEDGE)
        self.gate_client = FakeJevDecisionClient(self.stages, self.gate_requests)
        self.engine = ReceptionReplyEngine(
            client_factory=self.client_factory, config_loader=lambda: self.config,
            gate_factory=lambda: JevGate(client=self.gate_client), knowledge_loader=self.knowledge,
            instruction_loader=lambda: "回复自然简短，只使用本店已核实事实。",
            strategy_resolver=lambda job: None, scope_checker=lambda source: SimpleNamespace(allowed=True),
            shop_settings_loader=lambda platform, shop_id: {})
        self.core = ReceptionAutoReply(ledger_path=self.folder / "test-ledger.sqlite3",
                                      reply_engine=self.engine, clock=lambda: self.now)
        self.transport = ContinuousOwnedTransport(self.stages)
        self.controller = ProductionNativeAutoReplyController(self.host, core=self.core,
            transport=self.transport, clock=lambda: self.now, autostart=False)
        # Configuration scope is synthetic; the actual authorization methods
        # still execute and reread production session/profile/AI/page guards.
        self.controller._scope_permits = Mock(return_value=True)
        self.statuses, self.drafts = [], []
        self.controller.status_changed.connect(lambda *args: self.statuses.append(args))
        self.controller.draft_ready.connect(lambda *args: self.drafts.append(args))
        self.messages = [self.incoming("official-history", "既有历史问题")]
        configure_immediate_replies(self)

    def tearDown(self):
        try:
            self.controller.dispose()
            self.assertTrue(self.controller.wait_for_workers(2000))
            self.spin(lambda: not self.host.workers)
            self.host.close()
            self.host.deleteLater()
            self.app.processEvents()
            self.temporary.cleanup()
        finally:
            self.doCleanups()

    def spin(self, predicate, seconds=5):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(.005)
        self.fail("Synthetic production controller did not reach expected state")

    @staticmethod
    def incoming(message_id, text):
        return {"message_id": message_id, "id_kind": "platform", "direction": "inbound", "kind": "text",
                "text": text, "conversation_id": "official-conversation",
                "is_automated_sender": False, "suppress_auto_reply": False}

    def raw(self):
        incoming = next(row for row in reversed(self.messages) if row["direction"] == "inbound")
        raw = with_messages(snapshot(self.registry.get(self.sid), incoming["message_id"], incoming["text"]), self.messages)
        raw.update(account_identity_verified=True, account_state={"login_expired": False, "network_error": False},
                   attachments_present=False, render_pending=False, replyable=self.messages[-1]["direction"] == "inbound")
        return raw

    def arm_baseline(self):
        self.assertIs(type(self.controller), ProductionNativeAutoReplyController)
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assertFalse(self.controller._armed)
        self.controller.set_enabled(self.sid, True)
        self.controller.tick()
        self.transport.respond(self.sid, self.raw())
        self.assertTrue(self.controller.is_enabled(self.sid))
        self.assertFalse(self.core._states[self.sid].baseline_needed)
        self.client_factory.assert_not_called()

    def generate(self, index):
        self.messages.append(self.incoming(f"official-inbound-{index+1}", QUESTIONS[index]))
        raw = self.raw()
        self.controller.tick()
        self.transport.respond(self.sid, raw)
        self.spin(lambda: self.sid in self.controller._prepared
            and self.controller._pending.get(self.sid, {}).get("kind") == "before_send")
        self.assertTrue(self.controller.is_enabled(self.sid))
        return raw

    def dispatch_confirm(self, index, raw):
        before = len(self.transport.sends)
        self.transport.respond(self.sid, raw)
        self.assertEqual(len(self.transport.sends), before + 1)
        current = self.core._latest[self.sid]
        self.assertEqual(current.session_id, self.sid)
        self.assertEqual(self.core.status_for(current), "SENT_UNVERIFIED")
        self.assertEqual(self.transport.candidates[-1], CANDIDATES[index])
        self.transport.respond(self.sid, {"status": "SENT_UNVERIFIED", "submitted": True,
            "diagnostics": ["SDK_SEND_DISPATCHED"]}, "send")
        self.assertEqual(self.core.status_for(current), "SENT_UNVERIFIED")
        self.assertTrue(self.controller.is_enabled(self.sid))
        self.messages.append({"message_id": f"official-outbound-{index+1}", "id_kind": "platform",
            "direction": "outbound", "kind": "text", "text": CANDIDATES[index],
            "conversation_id": "official-conversation"})
        self.controller.tick()
        self.assertEqual(self.controller._pending[self.sid]["kind"], "confirm")
        self.transport.respond(self.sid, self.raw())
        self.assertEqual(self.core.status_for(current), "SENT")
        self.stages.append(("official_confirm", current.message_id))
        self.assertTrue(self.controller.is_enabled(self.sid))
        self.assertFalse(self.controller.has_unverified_dispatch(self.sid))
        self.assertNotIn(self.sid, self.controller._sends)
        self.spin(lambda: not self.host.workers)
        return current

    def test_production_replies_dedupes_honors_jev_advice_and_pause_without_qa_permit(self):
        self.arm_baseline()
        first = self.generate(0)
        first_snapshot = self.dispatch_confirm(0, first)
        # A delayed/recycled frame carrying the same official inbound ID must
        # not become another generation merely because it looks unreplied.
        self.controller.tick()
        self.transport.respond(self.sid, first)
        self.assertEqual(self.core.last_outcomes[self.sid].reason, "duplicate_message")
        self.assertEqual(self.client_factory.call_count, 1)
        self.assertEqual(len(self.transport.sends), 1)
        second = self.generate(1)
        second_snapshot = self.dispatch_confirm(1, second)
        self.assertEqual(self.core.status_for(first_snapshot), "SENT")
        self.assertEqual(self.core.status_for(second_snapshot), "SENT")
        self.assertEqual(self.stages, [
            ("deepseek_request", QUESTIONS[0]), ("deepseek_final", CANDIDATES[0]),
            ("jev", QUESTIONS[0], CANDIDATES[0]), ("sdk_dispatch", "official-inbound-1", CANDIDATES[0]),
            ("official_confirm", "official-inbound-1"),
            ("deepseek_request", QUESTIONS[1]), ("deepseek_final", CANDIDATES[1]),
            ("jev", QUESTIONS[1], CANDIDATES[1]), ("sdk_dispatch", "official-inbound-2", CANDIDATES[1]),
            ("official_confirm", "official-inbound-2")])
        self.assertIn(CANDIDATES[0], str(self.model_requests[1][1:-1]))
        third = self.generate(2)
        # This synthetic JVE result has auto=0.30. It is advice only; the
        # independent send/identity guards and official receipt still apply.
        third_snapshot = self.dispatch_confirm(2, third)
        self.assertEqual(self.core.status_for(third_snapshot), "SENT")
        self.assertEqual(len(self.transport.sends), 3)
        self.assertEqual(len(self.gate_requests), 3)
        self.assertEqual(self.client_factory.call_count, 3)
        self.assertEqual(len(self.closed), 3)
        self.assertTrue(self.controller.is_enabled(self.sid))
        for request in self.model_requests:
            self.assertIn(KNOWLEDGE, request[0]["content"])
        for request in self.gate_requests:
            self.assertIn(KNOWLEDGE, request.partition("\n策略：")[2])
            self.assertNotIn("synthetic_private_reasoning", request)
        for call in self.knowledge.call_args_list:
            self.assertEqual(call.args[:2], ("douyin", self.session["shop_id"]))
        self.controller.set_enabled(self.sid, False)
        calls_before = len(self.transport.calls)
        self.messages.append(self.incoming("official-after-pause", "暂停后的新问题"))
        self.controller.tick()
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assertEqual(len(self.transport.calls), calls_before)
        self.assertEqual(self.client_factory.call_count, 3)
        self.assertEqual(len(self.transport.sends), 3)
        self.assertTrue(self.registry.get(self.sid)["auto_reply_enabled"])
        self.assertFalse(any("permit" in path.name.casefold() or path.suffix == ".used"
                             for path in self.folder.rglob("*")))

    def test_transport_diagnostic_is_logged_without_customer_content(self):
        self.arm_baseline()
        raw = self.generate(0)
        self.controller._trace = Mock()
        self.transport.respond(self.sid, raw)
        self.transport.respond(self.sid, {'status': 'SENT_UNVERIFIED', 'submitted': True,
            'diagnostics': ['SDK_SEND_DISPATCHED'], 'customer_text': 'private'}, 'send')
        self.controller._trace.assert_any_call('send_transport_result', sid=self.sid[:8],
                                             status='SENT_UNVERIFIED', code='SDK_SEND_DISPATCHED')
        self.assertNotIn('private', repr(self.controller._trace.call_args_list))
        self.assertEqual(len(self.transport.sends), 1)

    def test_sdk_dispatched_starts_read_only_confirmation_without_waiting_for_tick(self):
        self.arm_baseline()
        raw = self.generate(0)
        self.transport.respond(self.sid, raw)
        self.assertEqual(len(self.transport.sends), 1)

        self.transport.respond(self.sid, {'status': 'SENT_UNVERIFIED', 'submitted': True,
            'diagnostics': ['SDK_SEND_DISPATCHED']}, 'send')
        self.assertEqual(self.controller._pending[self.sid]['kind'], 'confirm')
        self.assertEqual(self.core.status_for(self.core._latest[self.sid]), 'SENT_UNVERIFIED')
        self.messages.append({'message_id': 'official-outbound-immediate', 'id_kind': 'platform',
            'direction': 'outbound', 'kind': 'text', 'text': CANDIDATES[0],
            'conversation_id': 'official-conversation'})
        self.transport.respond(self.sid, self.raw())
        self.assertEqual(self.core.status_for(self.core._latest[self.sid]), 'SENT')
        self.assertEqual(len(self.transport.sends), 1)

    def test_sdk_check_uncertain_does_not_claim_delivery_or_send_again(self):
        self.arm_baseline()
        raw = self.generate(0)
        self.transport.respond(self.sid, raw)
        self.transport.respond(self.sid, {'status': 'SENT_UNVERIFIED', 'submitted': True,
            'diagnostics': ['SDK_CHECK_UNVERIFIED']}, 'send')
        self.assertNotIn(self.sid, self.controller._pending)
        self.assertEqual(self.core.status_for(self.core._latest[self.sid]), 'SENT_UNVERIFIED')
        self.assertEqual(len(self.transport.sends), 1)

    def test_douyin_attempt_is_persisted_before_transport_when_store_injected(self):
        import sqlite3
        from contextlib import closing
        from core.reception_douyin_attempts import DouyinAttemptStore
        self.controller._douyin_attempt_store = DouyinAttemptStore(self.core._ledger.path)
        self.arm_baseline()
        raw = self.generate(0)
        original_send = self.transport.send
        def checked_send(*args, **kwargs):
            with closing(sqlite3.connect(self.core._ledger.path)) as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM douyin_attempt_evidence_v1').fetchone()[0], 1)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM reception_messages WHERE status='SENT_UNVERIFIED'").fetchone()[0], 1)
                context = db.execute('SELECT context_json FROM douyin_attempt_evidence_v1').fetchone()[0]
                self.assertNotIn(CANDIDATES[0], context)
                self.assertNotIn(QUESTIONS[0], context)
            return original_send(*args, **kwargs)
        self.transport.send = checked_send
        self.transport.respond(self.sid, raw)
        self.assertEqual(len(self.transport.sends), 1)

    def test_douyin_attempt_store_failure_prevents_transport_when_injected(self):
        self.controller._douyin_attempt_store = Mock()
        self.controller._douyin_attempt_store.capture.side_effect = OSError('private exception')
        self.arm_baseline()
        raw = self.generate(0)
        self.transport.respond(self.sid, raw)
        self.assertEqual(len(self.transport.sends), 0)
        self.controller._douyin_attempt_store.capture.assert_called_once()
        self.assertEqual(self.core.status_for(self.core._latest[self.sid]), 'CANCELLED')
        self.assertFalse(self.controller.has_unverified_dispatch(self.sid))

    def test_proven_unsent_transport_retires_only_original_attempt_evidence(self):
        import sqlite3
        from contextlib import closing
        from core.reception_douyin_attempts import DouyinAttemptStore
        self.controller._douyin_attempt_store = DouyinAttemptStore(self.core._ledger.path)
        self.arm_baseline()
        raw = self.generate(0)
        self.transport.respond(self.sid, raw)
        self.transport.respond(self.sid, {'status': 'BLOCKED', 'submitted': False,
            'verified_not_sent': True}, 'send')
        self.assertEqual(self.core.status_for(self.core._latest[self.sid]), 'CANCELLED')
        with closing(sqlite3.connect(self.core._ledger.path)) as db:
            self.assertEqual(db.execute('SELECT state FROM douyin_attempt_evidence_v1').fetchone()[0], 'NOT_SENT')

    def test_manual_draft_before_dispatch_cancels_candidate_and_manual_takeover_pauses(self):
        self.arm_baseline()
        raw = self.generate(0)
        current = self.core._latest[self.sid]
        raw["composer_empty"] = False
        self.transport.respond(self.sid, raw)
        self.spin(lambda: not self.host.workers)
        self.assertEqual(self.core.status_for(current), "CANCELLED")
        self.assertEqual(self.transport.sends, [])
        self.assertEqual(len(self.gate_requests), 1)
        self.controller.manual_intervention(self.sid)
        self.assertFalse(self.controller.is_enabled(self.sid))
        calls_before = len(self.transport.calls)
        self.controller.tick()
        self.assertEqual(len(self.transport.calls), calls_before)
        self.assertEqual(self.client_factory.call_count, 1)


if __name__ == "__main__":
    unittest.main()
